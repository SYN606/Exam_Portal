from collections import deque
import csv
import io
import logging
import math
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Avg, Count, Max, Q, QuerySet
from django.forms.models import BaseInlineFormSet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from unfold.admin import ModelAdmin, TabularInline
from unfold.decorators import display

from home.utils import get_client_ip
from .models import AdminAuditLog, Category, Exam, Option, Participant, ParticipantAnswer, Question

logger = logging.getLogger(__name__)
MAX_CSV_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if text.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _is_admin(user: Any) -> bool:
    return bool(user.is_superuser or getattr(user, "role", "") == "ADMIN")


def _log_admin_action(
    request: HttpRequest,
    action: str,
    target_model: str = "",
    target_id: str = "",
    details: str = "",
) -> None:
    """Persist an audit trail entry for administrative actions."""
    try:
        AdminAuditLog.objects.create(
            actor=request.user if request.user.is_authenticated else None,
            action=action,
            target_model=target_model,
            target_id=str(target_id),
            details=details,
            ip_address=get_client_ip(request),
        )
    except Exception:
        logger.exception("Failed to write AdminAuditLog entry for action=%s",
                         action)


@admin.register(Category)
class CategoryAdmin(ModelAdmin):
    list_display = ("name", "slug", "exam_count")
    search_fields = ("name", )
    prepopulated_fields = {"slug": ("name", )}

    def get_queryset(self, request: HttpRequest) -> QuerySet[Category]:
        return super().get_queryset(request).annotate(
            e_count=Count("exams", distinct=True))

    @admin.display(description="Exams", ordering="e_count")
    def exam_count(self, obj: Category) -> int:
        return getattr(obj, "e_count", obj.exams.count())


@admin.register(AdminAuditLog)
class AdminAuditLogAdmin(ModelAdmin):
    list_display = ("action", "actor", "target_model", "target_id",
                    "ip_address", "created_at")
    list_filter = ("action", "created_at")
    list_filter_submit = True
    search_fields = ("action", "actor__username", "details", "target_id")
    list_select_related = ("actor", )
    readonly_fields = ("actor", "action", "target_model", "target_id",
                       "details", "ip_address", "created_at")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self,
                              request: HttpRequest,
                              obj: Any = None) -> bool:
        return False

    def has_delete_permission(self,
                              request: HttpRequest,
                              obj: Any = None) -> bool:
        return bool(request.user.is_superuser)

    def get_urls(self) -> list[Any]:
        urls = super().get_urls()
        custom_urls = [
            path(
                "system-logs/",
                self.admin_site.admin_view(self.system_logs_view),
                name="exam_system_logs",
            ),
        ]
        return custom_urls + urls

    def system_logs_view(self, request: HttpRequest) -> HttpResponse:
        if not request.user.is_superuser:
            raise PermissionDenied

        allowed_files = ("examportal.log", "errors.log", "security.log")
        selected_file = request.GET.get("file", "examportal.log")
        if selected_file not in allowed_files:
            selected_file = "examportal.log"

        log_dir = Path(getattr(settings, "LOG_DIR", Path(settings.BASE_DIR) / "logs"))
        target_path = (log_dir / selected_file).resolve()
        if target_path.parent != log_dir.resolve():
            raise PermissionDenied

        if request.method == "POST" and request.POST.get("action") == "clear":
            if target_path.exists():
                target_path.write_text("", encoding="utf-8")
            AdminAuditLog.record(
                action="system.log_cleared",
                actor=request.user,
                target_model="SystemLog",
                target_id=selected_file,
                details=f"Cleared log file '{selected_file}'",
                ip_address=get_client_ip(request),
            )
            messages.success(request, f"Cleared '{selected_file}'.")
            return redirect(f"{request.path}?file={selected_file}")

        if request.GET.get("download") == "1":
            content = target_path.read_text(encoding="utf-8", errors="replace") if target_path.exists() else ""
            resp = HttpResponse(content, content_type="text/plain; charset=utf-8")
            resp["Content-Disposition"] = f'attachment; filename="{selected_file}"'
            return resp

        level_filter = (request.GET.get("level") or "ALL").upper()
        if level_filter not in ("ALL", "INFO", "WARNING", "ERROR", "CRITICAL"):
            level_filter = "ALL"
        search_query = (request.GET.get("q") or "").strip()
        try:
            line_limit = max(50, min(1000, int(request.GET.get("lines") or 200)))
        except ValueError:
            line_limit = 200

        file_meta = []
        for fname in allowed_files:
            fpath = log_dir / fname
            size_kb = round(fpath.stat().st_size / 1024, 1) if fpath.exists() else 0.0
            file_meta.append({
                "name": fname,
                "size_kb": size_kb,
                "active": fname == selected_file,
            })

        entries = []
        if target_path.exists():
            with target_path.open("r", encoding="utf-8", errors="replace") as fh:
                tail_lines = list(deque(fh, maxlen=2000))
            for raw_line in reversed(tail_lines):
                line = raw_line.rstrip("\r\n")
                if not line:
                    continue
                upper_line = line.upper()
                if " ERROR " in upper_line or " CRITICAL " in upper_line:
                    lvl = "ERROR"
                elif " WARNING " in upper_line:
                    lvl = "WARNING"
                elif " INFO " in upper_line:
                    lvl = "INFO"
                else:
                    lvl = "OTHER"

                if level_filter != "ALL" and lvl != level_filter:
                    continue
                if search_query and search_query.lower() not in line.lower():
                    continue
                entries.append({"line": line, "level": lvl})
                if len(entries) >= line_limit:
                    break

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "System Logs",
            "file_meta": file_meta,
            "selected_file": selected_file,
            "level_filter": level_filter,
            "search_query": search_query,
            "line_limit": line_limit,
            "entries": entries,
        }
        return render(request, "admin/system_logs.html", context)


# INLINE OPTION ADMIN & VALIDATION
class OptionInlineFormSet(BaseInlineFormSet):
    """Ensure each question has at least two options and at least one correct answer."""

    def clean(self) -> None:
        super().clean()
        valid_forms = [
            form for form in self.forms if form.cleaned_data
            and not form.cleaned_data.get("DELETE", False)
        ]
        if len(valid_forms) < 2:
            raise ValidationError("A question must have at least 2 options.")
        correct_count = sum(1 for form in valid_forms
                            if form.cleaned_data.get("is_correct"))
        if correct_count == 0:
            raise ValidationError(
                "Please mark at least one option as correct.")


class OptionInline(TabularInline):
    model = Option
    formset = OptionInlineFormSet
    extra = 4
    tab = True


# EXAM ADMIN
@admin.register(Exam)
class ExamAdmin(ModelAdmin):
    list_display = (
        "title",
        "category",
        "created_by",
        "status_badge",
        "total_questions",
        "participant_count",
        "duration_display",
        "marking_scheme",
        "quick_links",
    )
    list_filter = ("is_active", "category", "proctoring_enabled", "created_at")
    list_filter_submit = True
    search_fields = ("title", "description")
    readonly_fields = ("created_by", "created_at")
    filter_horizontal = ("shared_with", )
    list_select_related = ("created_by", "category")
    actions = ["clone_selected_exams", "activate_exams", "deactivate_exams"]

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> tuple[str, ...]:
        ro = list(super().get_readonly_fields(request, obj))
        if obj is not None and not _is_admin(request.user) and obj.created_by != request.user:
            ro.append("shared_with")
        return tuple(dict.fromkeys(ro))

    fieldsets = (
        (
            "Exam Details",
            {
                "fields": ("title", "category", "description", "is_active"),
            },
        ),
        (
            "Timing, Scoring & Access",
            {
                "fields": (
                    "duration",
                    ("marks_per_question", "negative_marks",
                     "pass_percentage"),
                    ("questions_to_serve", "max_attempts"),
                    ("access_code", "show_leaderboard"),
                    ("start_time", "end_time"),
                ),
            },
        ),
        (
            "Proctoring Controls",
            {
                "fields": (("proctoring_enabled", "max_warnings"), ),
            },
        ),
        (
            "Ownership & Sharing",
            {
                "fields": ("shared_with", "created_by", "created_at"),
            },
        ),
    )

    @display(
        description="Status",
        ordering="is_active",
        label={
            True: "success",
            False: "danger"
        },
    )
    def status_badge(self, obj: Exam) -> tuple[bool, str]:
        return obj.is_active, "Active" if obj.is_active else "Inactive"

    @admin.display(description="Duration", ordering="duration")
    def duration_display(self, obj: Exam) -> str:
        return f"{obj.duration} mins"

    @admin.display(description="Marking")
    def marking_scheme(self, obj: Exam) -> str:
        return f"+{obj.marks_per_question} / -{obj.negative_marks}"

    @admin.display(description="Attempts", ordering="attempt_count")
    def participant_count(self, obj: Exam) -> int:
        return getattr(obj, "attempt_count", obj.participants.count())

    @admin.display(description="Quick Links")
    def quick_links(self, obj: Exam) -> str:
        q_url = f"{reverse('admin:exam_question_changelist')}?exam__id__exact={obj.pk}"
        p_url = f"{reverse('admin:exam_participant_changelist')}?exam__id__exact={obj.pk}"
        ana_url = reverse("admin:exam_exam_analytics", args=[obj.pk])
        csv_url = reverse("admin:export_exam_csv", args=[obj.pk])
        return format_html(
            '<a href="{}" style="margin-right:8px;">Questions</a>'
            '<a href="{}" style="margin-right:8px;">Submissions</a>'
            '<a href="{}" style="margin-right:8px;">Analytics</a>'
            '<a href="{}">CSV</a>',
            q_url,
            p_url,
            ana_url,
            csv_url,
        )

    def get_urls(self) -> list[Any]:
        urls = super().get_urls()
        custom_urls = [
            path(
                "<int:exam_id>/export-csv/",
                self.admin_site.admin_view(self.export_exam_csv_view),
                name="export_exam_csv",
            ),
            path(
                "<int:exam_id>/analytics/",
                self.admin_site.admin_view(self.exam_analytics_view),
                name="exam_exam_analytics",
            ),
        ]
        return custom_urls + urls

    def exam_analytics_view(self, request: HttpRequest,
                            exam_id: int) -> HttpResponse:
        exam = get_object_or_404(self.get_queryset(request), pk=exam_id)
        if not self.has_view_permission(request, exam):
            raise PermissionDenied
        submitted_count = exam.participants.filter(is_submitted=True).count()
        stats_by_q = {
            row["question_id"]: row
            for row in ParticipantAnswer.objects.filter(
                participant__exam=exam,
                participant__is_submitted=True,
            ).values("question_id").annotate(
                total_seen=Count("id"),
                correct_count=Count(
                    "id",
                    filter=Q(selected_option__is_correct=True)
                    | Q(
                        question__question_type=Question.QuestionType.
                        DESCRIPTIVE,
                        marks_awarded__gt=0,
                    ),
                ),
                skip_count=Count(
                    "id",
                    filter=(Q(question__question_type=Question.QuestionType.
                              DESCRIPTIVE)
                            & Q(text_answer=""))
                    | (~Q(question__question_type=Question.QuestionType.
                          DESCRIPTIVE)
                       & Q(selected_option__isnull=True)),
                ),
                avg_time=Avg("time_spent_seconds"),
            )
        }
        question_stats = []
        for q in exam.questions.order_by("order", "id"):
            row = stats_by_q.get(q.pk, {})
            total_seen = row.get("total_seen", 0) or 0
            correct_count = row.get("correct_count", 0) or 0
            skip_count = row.get("skip_count", 0) or 0
            question_stats.append({
                "text":
                q.text,
                "difficulty":
                q.get_difficulty_display(),
                "total_seen":
                total_seen,
                "correct_count":
                correct_count,
                "correct_rate":
                round((correct_count / total_seen) *
                      100, 1) if total_seen else 0.0,
                "skip_rate":
                round(
                    (skip_count / total_seen) * 100, 1) if total_seen else 0.0,
                "avg_time":
                round(row.get("avg_time") or 0.0, 1),
            })

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": f"Analytics: {exam.title}",
            "exam": exam,
            "submitted_count": submitted_count,
            "question_stats": question_stats,
        }
        return render(request, "admin/exam_analytics.html", context)

    def export_exam_csv_view(self, request: HttpRequest,
                             exam_id: int) -> HttpResponse:
        exam = get_object_or_404(self.get_queryset(request), pk=exam_id)
        if not self.has_view_permission(request, exam):
            raise PermissionDenied
        response = HttpResponse(content_type="text/csv")
        response[
            "Content-Disposition"] = f'attachment; filename="exam_{exam.pk}_results.csv"'
        writer = csv.writer(response)
        writer.writerow([
            "Username", "Email", "Attempt", "Score", "Correct", "Wrong",
            "Unanswered", "Warnings", "Submitted", "Submitted At"
        ])
        for p in exam.participants.select_related("user").order_by(
                "-submitted_at", "-started_at"):
            writer.writerow([
                _sanitize_csv_cell(p.user.username if p.user else ""),
                _sanitize_csv_cell(p.user.email if p.user else ""),
                p.attempt_number,
                p.score,
                p.total_correct,
                p.total_wrong,
                p.total_unanswered,
                p.warning_count,
                p.is_submitted,
                p.submitted_at.isoformat() if p.submitted_at else "",
            ])
        return response

    @admin.action(
        description="Clone selected exams (with questions & options)",
        permissions=["add"],
    )
    def clone_selected_exams(self, request: HttpRequest,
                             queryset: QuerySet[Exam]) -> None:
        cloned_count = 0
        with transaction.atomic():
            for exam in queryset.prefetch_related("questions__options"):
                new_exam = Exam.objects.create(
                    title=f"{exam.title} (Copy)",
                    category=exam.category,
                    description=exam.description,
                    duration=exam.duration,
                    marks_per_question=exam.marks_per_question,
                    negative_marks=exam.negative_marks,
                    pass_percentage=exam.pass_percentage,
                    questions_to_serve=exam.questions_to_serve,
                    max_attempts=exam.max_attempts,
                    proctoring_enabled=exam.proctoring_enabled,
                    max_warnings=exam.max_warnings,
                    show_leaderboard=exam.show_leaderboard,
                    created_by=request.user,  # type: ignore[arg-type]
                    is_active=False,
                    start_time=exam.start_time,
                    end_time=exam.end_time,
                )
                for q in exam.questions.all():
                    new_q = Question.objects.create(
                        exam=new_exam,
                        question_type=q.question_type,
                        text=q.text,
                        image=q.image,
                        difficulty=q.difficulty,
                        explanation=q.explanation,
                        order=q.order,
                    )
                    Option.objects.bulk_create([
                        Option(question=new_q,
                               text=opt.text,
                               is_correct=opt.is_correct)
                        for opt in q.options.all()
                    ])
                cloned_count += 1
        _log_admin_action(
            request,
            "exam.cloned",
            target_model="Exam",
            details=f"Cloned {cloned_count} exam(s)",
        )
        self.message_user(
            request,
            f"Cloned {cloned_count} exam(s) as inactive drafts.",
            messages.SUCCESS,
        )

    @admin.action(description="Activate selected exams", permissions=["change"])
    def activate_exams(self, request: HttpRequest,
                       queryset: QuerySet[Exam]) -> None:
        updated = queryset.update(is_active=True)
        _log_admin_action(
            request,
            "exam.activated",
            target_model="Exam",
            details=f"Activated {updated} exam(s)",
        )
        self.message_user(request, f"Activated {updated} exam(s).",
                          messages.SUCCESS)

    @admin.action(description="Deactivate selected exams", permissions=["change"])
    def deactivate_exams(self, request: HttpRequest,
                         queryset: QuerySet[Exam]) -> None:
        updated = queryset.update(is_active=False)
        _log_admin_action(
            request,
            "exam.deactivated",
            target_model="Exam",
            details=f"Deactivated {updated} exam(s)",
        )
        self.message_user(request, f"Deactivated {updated} exam(s).",
                          messages.SUCCESS)

    def save_model(self, request: HttpRequest, obj: Exam, form: Any,
                   change: bool) -> None:
        if not obj.pk and not obj.created_by:
            obj.created_by = request.user  # type: ignore
        super().save_model(request, obj, form, change)

    def get_queryset(self, request: HttpRequest) -> QuerySet[Exam]:
        qs = super().get_queryset(request).annotate(
            question_count=Count("questions", distinct=True),
            attempt_count=Count("participants", distinct=True),
        )
        if _is_admin(request.user):
            return qs
        return qs.filter(Q(created_by=request.user) | Q(shared_with__user=request.user)).distinct()


# QUESTION ADMIN
@admin.register(Question)
class QuestionAdmin(ModelAdmin):
    list_display = ("short_text", "exam", "question_type", "difficulty",
                    "order", "option_count")
    list_filter = ("exam", "question_type", "difficulty")
    list_filter_submit = True
    list_select_related = ("exam", )
    search_fields = ("text", "exam__title")
    inlines = [OptionInline]
    change_list_template = "admin/question_changelist.html"

    def save_related(self, request: HttpRequest, form: Any, formsets: Any,
                     change: bool) -> None:
        super().save_related(request, form, formsets, change)
        obj: Question = form.instance
        if obj.question_type == Question.QuestionType.TRUE_FALSE and not obj.options.exists(
        ):
            Option.objects.bulk_create([
                Option(question=obj, text="True", is_correct=True),
                Option(question=obj, text="False", is_correct=False),
            ])

    @admin.display(description="Question")
    def short_text(self, obj: Question) -> str:
        return f"{obj.text[:70]}..." if len(obj.text) > 70 else obj.text

    @admin.display(description="Options", ordering="opt_count")
    def option_count(self, obj: Question) -> int:
        return getattr(obj, "opt_count", obj.options.count())

    def get_queryset(self, request: HttpRequest) -> QuerySet[Question]:
        qs = super().get_queryset(request).annotate(
            opt_count=Count("options", distinct=True))
        if _is_admin(request.user):
            return qs
        return qs.filter(Q(exam__created_by=request.user) | Q(exam__shared_with__user=request.user)).distinct()

    def formfield_for_foreignkey(self, db_field: Any, request: HttpRequest,
                                 **kwargs: Any) -> Any:
        if db_field.name == "exam" and not _is_admin(request.user):
            kwargs["queryset"] = Exam.objects.filter(
                Q(created_by=request.user) | Q(shared_with__user=request.user)
            ).distinct()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def get_urls(self) -> list[Any]:
        urls = super().get_urls()
        custom_urls = [
            path(
                "import-csv/",
                self.admin_site.admin_view(self.import_csv),
                name="import_questions_csv",
            ),
            path(
                "import-csv/sample/",
                self.admin_site.admin_view(self.download_sample_csv),
                name="import_questions_csv_sample",
            ),
        ]
        return custom_urls + urls

    def download_sample_csv(self, request: HttpRequest) -> HttpResponse:
        if not self.has_add_permission(request):
            raise PermissionDenied
        sample_type = (request.GET.get("type")
                       or "all").upper().replace("-", "_")
        response = HttpResponse(content_type="text/csv")

        if sample_type == "MCQ":
            response[
                "Content-Disposition"] = 'attachment; filename="questions_mcq_sample.csv"'
            writer = csv.writer(response)
            writer.writerow([
                "question_type",
                "question",
                "option_a",
                "option_b",
                "option_c",
                "option_d",
                "correct_option",
                "explanation",
                "order",
            ])
            writer.writerow([
                "MCQ",
                "What is 2 + 2?",
                "1",
                "2",
                "3",
                "4",
                "D",
                "Adding 2 and 2 equals 4.",
                "1",
            ])
            writer.writerow([
                "MCQ",
                "What is the output?\n```python\nfor i in range(2):\n    print(i)\n```",
                "`0 1`",
                "`0\n1`",
                "`1 2`",
                "`Error`",
                "B",
                "`range(2)` prints `0` and `1` on separate lines.",
                "2",
            ])
            return response

        if sample_type in ("TRUE_FALSE", "TF"):
            response[
                "Content-Disposition"] = 'attachment; filename="questions_true_false_sample.csv"'
            writer = csv.writer(response)
            writer.writerow([
                "question_type",
                "question",
                "correct_option",
                "explanation",
                "order",
            ])
            writer.writerow([
                "TRUE_FALSE",
                "Python lists are mutable.",
                "True",
                "Lists in Python can be modified in place.",
                "1",
            ])
            writer.writerow([
                "TRUE_FALSE",
                "The following Python code prints `True`:\n```python\nx = [1, 2]\nprint(len(x) == 2)\n```",
                "True",
                "`len([1, 2])` returns `2`, so `len(x) == 2` is `True`.",
                "2",
            ])
            return response

        if sample_type == "DESCRIPTIVE":
            response[
                "Content-Disposition"] = 'attachment; filename="questions_descriptive_sample.csv"'
            writer = csv.writer(response)
            writer.writerow([
                "question_type",
                "question",
                "explanation",
                "order",
            ])
            writer.writerow([
                "DESCRIPTIVE",
                "Explain the difference between a list and a tuple in Python.",
                "Lists are mutable whereas tuples are immutable.",
                "1",
            ])
            writer.writerow([
                "DESCRIPTIVE",
                "What does this function return and why?\n```python\ndef add_item(val, items=[]):\n    items.append(val)\n    return items\n```",
                "Mutable default arguments persist across function calls; use `None` instead.",
                "2",
            ])
            return response

        response[
            "Content-Disposition"] = 'attachment; filename="questions_sample.csv"'
        writer = csv.writer(response)
        writer.writerow([
            "question_type",
            "question",
            "option_a",
            "option_b",
            "option_c",
            "option_d",
            "correct_option",
            "explanation",
            "order",
        ])
        writer.writerow([
            "MCQ",
            "What is the output?\n```python\nfor i in range(2):\n    print(i)\n```",
            "`0 1`",
            "`0\n1`",
            "`1 2`",
            "`Error`",
            "B",
            "`range(2)` prints `0` and `1` on separate lines.",
            "1",
        ])
        writer.writerow([
            "TRUE_FALSE",
            "The following Python code prints `True`:\n```python\nx = [1, 2]\nprint(len(x) == 2)\n```",
            "True",
            "False",
            "",
            "",
            "True",
            "`len([1, 2])` returns `2`, so `len(x) == 2` is `True`.",
            "2",
        ])
        writer.writerow([
            "DESCRIPTIVE",
            "What does this function return and why?\n```python\ndef add_item(val, items=[]):\n    items.append(val)\n    return items\n```",
            "",
            "",
            "",
            "",
            "",
            "Mutable default arguments persist across function calls; use `None` instead.",
            "3",
        ])
        return response

    def import_csv(
            self, request: HttpRequest) -> HttpResponse | HttpResponseRedirect:
        if not self.has_add_permission(request):
            raise PermissionDenied
        if request.method == "POST":
            csv_file = request.FILES.get("csv_file")
            exam_id = request.POST.get("exam_id")
            default_q_type = (request.POST.get("default_question_type")
                              or Question.QuestionType.MCQ).upper()
            if default_q_type not in (
                    Question.QuestionType.MCQ,
                    Question.QuestionType.TRUE_FALSE,
                    Question.QuestionType.DESCRIPTIVE,
            ):
                default_q_type = Question.QuestionType.MCQ

            if not csv_file or not exam_id:
                messages.error(
                    request,
                    "Please provide both an exam selection and a CSV file.")
                return redirect(request.path)

            if not csv_file.name.endswith(".csv"):
                messages.error(
                    request, "Invalid file format. Please upload a .csv file.")
                return redirect(request.path)

            if csv_file.size and csv_file.size > MAX_CSV_UPLOAD_BYTES:
                messages.error(
                    request,
                    "CSV file is too large. Maximum allowed size is 5 MB.")
                return redirect(request.path)

            exam = Exam.objects.filter(id=exam_id).first()
            is_owner_or_shared = bool(
                exam and (
                    exam.created_by == request.user
                    or exam.shared_with.filter(user=request.user).exists()
                )
            )
            if not exam or (not _is_admin(request.user) and not is_owner_or_shared):
                messages.error(request,
                               "Permission denied or exam does not exist.")
                return redirect(request.path)

            try:
                decoded_file = csv_file.read().decode("utf-8-sig")
                io_string = io.StringIO(decoded_file)
                raw_reader = csv.DictReader(io_string)

                if not raw_reader.fieldnames:
                    messages.error(
                        request,
                        "The uploaded CSV file is empty or missing headers.")
                    return redirect(request.path)

                normalized_fieldnames = {(name or "").strip().lower()
                                         for name in raw_reader.fieldnames}
                if "question_type" in normalized_fieldnames or default_q_type == Question.QuestionType.DESCRIPTIVE:
                    required_fields = {"question"}
                elif default_q_type == Question.QuestionType.TRUE_FALSE:
                    required_fields = {"question", "correct_option"}
                else:
                    required_fields = {
                        "question", "option_a", "option_b", "correct_option"
                    }
                if not required_fields.issubset(normalized_fieldnames):
                    messages.error(
                        request,
                        f"Invalid CSV headers. Required for this format: {', '.join(sorted(required_fields))}",
                    )
                    return redirect(request.path)

                imported_count = 0
                errors: list[str] = []
                next_order = (Question.objects.filter(exam=exam).aggregate(
                    Max("order"))["order__max"] or 0) + 1

                with transaction.atomic():
                    for row_num, raw_row in enumerate(raw_reader, start=2):
                        row = {
                            (k or "").strip().lower(): (v or "").strip()
                            for k, v in raw_row.items()
                        }

                        question_text = row.get("question", "")
                        raw_type = (row.get("question_type", "")
                                    or default_q_type).upper().replace(
                                        "-", "_").replace(" ", "_")
                        if raw_type in ("TF", "TRUEFALSE", "TRUE/FALSE"):
                            raw_type = Question.QuestionType.TRUE_FALSE
                        elif raw_type in ("DESC", "TEXT", "WRITTEN"):
                            raw_type = Question.QuestionType.DESCRIPTIVE
                        if raw_type not in (
                                Question.QuestionType.MCQ,
                                Question.QuestionType.TRUE_FALSE,
                                Question.QuestionType.DESCRIPTIVE,
                        ):
                            errors.append(
                                f"Row {row_num}: Invalid 'question_type' ({raw_type}). Use MCQ, TRUE_FALSE, or DESCRIPTIVE."
                            )
                            continue

                        correct_option = row.get("correct_option", "").upper()
                        explanation_text = row.get("explanation", "")
                        raw_order = row.get("order", "")

                        if not question_text:
                            errors.append(
                                f"Row {row_num}: Missing question text.")
                            continue

                        valid_options: list[tuple[str, str]] = []
                        if raw_type == Question.QuestionType.MCQ:
                            if correct_option not in ["A", "B", "C", "D"]:
                                errors.append(
                                    f"Row {row_num}: Invalid 'correct_option' (must be A, B, C, or D)."
                                )
                                continue

                            options_map = [
                                ("A", row.get("option_a", "")),
                                ("B", row.get("option_b", "")),
                                ("C", row.get("option_c", "")),
                                ("D", row.get("option_d", "")),
                            ]

                            valid_options = [(key, txt)
                                             for key, txt in options_map
                                             if txt]
                            if len(valid_options) < 2:
                                errors.append(
                                    f"Row {row_num}: Question must have at least 2 non-empty options."
                                )
                                continue

                            if not dict(valid_options).get(correct_option):
                                errors.append(
                                    f"Row {row_num}: 'correct_option' ({correct_option}) points to an empty option."
                                )
                                continue
                        elif raw_type == Question.QuestionType.TRUE_FALSE:
                            opt_a = row.get("option_a", "") or "True"
                            opt_b = row.get("option_b", "") or "False"
                            valid_options = [("A", opt_a), ("B", opt_b)]
                            if correct_option in ("TRUE", "T", "1"):
                                correct_option = "A"
                            elif correct_option in ("FALSE", "F", "0"):
                                correct_option = "B"
                            if correct_option not in ("A", "B"):
                                errors.append(
                                    f"Row {row_num}: Invalid 'correct_option' for TRUE_FALSE (use True/False or A/B)."
                                )
                                continue

                        if raw_order:
                            try:
                                q_order = max(0, int(raw_order))
                            except ValueError:
                                errors.append(
                                    f"Row {row_num}: Invalid 'order' value '{raw_order}'."
                                )
                                continue
                        else:
                            q_order = next_order
                            next_order += 1

                        question = Question.objects.create(
                            exam=exam,
                            question_type=raw_type,
                            text=question_text,
                            explanation=explanation_text,
                            order=q_order,
                        )

                        if valid_options:
                            options_to_create = [
                                Option(
                                    question=question,
                                    text=text,
                                    is_correct=(key == correct_option),
                                ) for key, text in valid_options
                            ]
                            Option.objects.bulk_create(options_to_create)
                        imported_count += 1

                    if imported_count == 0:
                        transaction.set_rollback(True)
                        if not errors:
                            messages.error(
                                request,
                                "No question rows found in the CSV file.")
                        else:
                            for err in errors[:5]:
                                messages.error(request, err)
                        return redirect(request.path)

                if errors:
                    messages.warning(
                        request,
                        f"Imported {imported_count} questions with warnings. Skipped {len(errors)} invalid rows.",
                    )
                    for err in errors[:5]:
                        messages.warning(request, err)
                else:
                    messages.success(
                        request,
                        f"Successfully imported {imported_count} questions into '{exam.title}'.",
                    )

                return redirect("admin:exam_question_changelist")

            except UnicodeDecodeError:
                messages.error(
                    request,
                    "Encoding error: Please ensure the CSV file is UTF-8 encoded.",
                )
                return redirect(request.path)
            except Exception:
                logger.exception("Unexpected error during CSV question import")
                messages.error(
                    request,
                    "An unexpected error occurred during import. Please check the file and try again."
                )
                return redirect(request.path)

        if _is_admin(request.user):
            exams = Exam.objects.all()
        else:
            exams = Exam.objects.filter(created_by=request.user)

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Import Questions from CSV",
            "exams": exams,
        }
        return render(request, "admin/import_questions.html", context)


# PARTICIPANT ADMIN
@admin.register(Participant)
class ParticipantAdmin(ModelAdmin):
    list_display = (
        "user",
        "exam",
        "attempt_number",
        "score",
        "breakdown_display",
        "warning_badge",
        "status_badge",
        "exam_date",
        "full_report_link",
    )
    list_filter = ("exam", "is_submitted")
    list_filter_submit = True
    search_fields = ("user__username", "user__email", "exam__title")
    list_select_related = ("user", "exam")
    readonly_fields = (
        "user",
        "exam",
        "attempt_number",
        "score",
        "total_correct",
        "total_wrong",
        "total_unanswered",
        "warning_count",
        "inspection_summary",
        "started_at",
        "submitted_at",
    )
    exclude = ("proctoring_log", )
    actions = ["export_as_csv", "force_submit_sessions", "regrade_submissions"]

    @admin.display(description="C / W / S")
    def breakdown_display(self, obj: Participant) -> str:
        return f"{obj.total_correct} / {obj.total_wrong} / {obj.total_unanswered}"

    @display(
        description="Warnings",
        ordering="warning_count",
        label={
            "0": "success",
            "1": "warning",
            "2": "warning",
            "3+": "danger"
        },
    )
    def warning_badge(self, obj: Participant) -> tuple[str, str]:
        count = obj.warning_count or 0
        if count == 0:
            return "0", "Clean (0)"
        if count < 3:
            return str(count), f"{count} Warning{'s' if count > 1 else ''}"
        return "3+", f"Flagged ({count})"

    def get_urls(self) -> list[Any]:
        urls = super().get_urls()
        custom_urls = [
            path(
                "<int:participant_id>/inspect/",
                self.admin_site.admin_view(self.inspect_participant_view),
                name="exam_participant_inspect",
            ),
        ]
        return custom_urls + urls

    def inspect_participant_view(self, request: HttpRequest,
                                 participant_id: int) -> HttpResponse:
        participant = get_object_or_404(
            self.get_queryset(request).select_related("user", "exam"),
            pk=participant_id,
        )
        if not self.has_view_permission(request, participant):
            raise PermissionDenied

        if request.method == "POST":
            if not self.has_change_permission(request, participant):
                raise PermissionDenied
            ans_id = request.POST.get("answer_id")
            raw_marks = request.POST.get("marks_awarded", "").strip()
            feedback = request.POST.get("grader_feedback", "").strip()
            ans_obj = get_object_or_404(
                ParticipantAnswer,
                pk=ans_id,
                participant=participant,
                question__question_type=Question.QuestionType.DESCRIPTIVE,
            )
            if raw_marks == "":
                ans_obj.marks_awarded = None
            else:
                try:
                    parsed_marks = float(raw_marks)
                    if not math.isfinite(parsed_marks):
                        raise ValueError("Non-finite marks")
                    max_m = float(participant.exam.marks_per_question)
                    ans_obj.marks_awarded = max(
                        0.0, min(max_m, round(parsed_marks, 2)))
                except ValueError:
                    messages.error(request, "Invalid marks value.")
                    return redirect(request.path)
            ans_obj.grader_feedback = feedback
            ans_obj.save(update_fields=["marks_awarded", "grader_feedback"])
            participant.calculate_score()
            messages.success(
                request, "Descriptive answer grade saved and score updated.")
            return redirect(request.path)

        answers = list(
            participant.answers.select_related(
                "question", "selected_option").prefetch_related(
                    "question__options").order_by("question__order",
                                                  "question_id"))
        answer_rows = []
        for idx, ans in enumerate(answers, start=1):
            q_type = ans.question.question_type
            if q_type == Question.QuestionType.DESCRIPTIVE:
                has_text = bool((ans.text_answer or "").strip())
                if not has_text:
                    selected_text = "— (Skipped)"
                    status_key = "skipped"
                elif ans.marks_awarded is None:
                    selected_text = ans.text_answer
                    status_key = "pending"
                elif ans.marks_awarded > 0:
                    selected_text = ans.text_answer
                    status_key = "correct"
                else:
                    selected_text = ans.text_answer
                    status_key = "wrong"
                answer_rows.append({
                    "id":
                    ans.pk,
                    "index":
                    idx,
                    "question_type":
                    q_type,
                    "is_descriptive":
                    True,
                    "question_text":
                    ans.question.text,
                    "selected_text":
                    selected_text,
                    "correct_text":
                    ans.question.explanation or "Manual grading",
                    "status_key":
                    status_key,
                    "marks_awarded":
                    ans.marks_awarded,
                    "grader_feedback":
                    ans.grader_feedback,
                    "max_marks":
                    participant.exam.marks_per_question,
                })
                continue

            correct_opt = next(
                (o.text for o in ans.question.options.all() if o.is_correct),
                "—")
            if ans.selected_option is None:
                selected_text = "— (Skipped)"
                status_key = "skipped"
            elif ans.selected_option.is_correct:
                selected_text = ans.selected_option.text
                status_key = "correct"
            else:
                selected_text = ans.selected_option.text
                status_key = "wrong"
            answer_rows.append({
                "id":
                ans.pk,
                "index":
                idx,
                "question_type":
                q_type,
                "is_descriptive":
                False,
                "question_text":
                ans.question.text,
                "selected_text":
                selected_text,
                "correct_text":
                correct_opt,
                "status_key":
                status_key,
                "marks_awarded":
                None,
                "grader_feedback":
                "",
                "max_marks":
                participant.exam.marks_per_question,
            })

        raw_log = participant.proctoring_log or []
        proctoring_entries = [{
            "timestamp":
            entry.get("timestamp", "—") if isinstance(entry, dict) else "—",
            "reason":
            entry.get("reason", str(entry))
            if isinstance(entry, dict) else str(entry),
        } for entry in raw_log]

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": f"Inspect Attempt: {participant.user.username}",
            "participant": participant,
            "answer_rows": answer_rows,
            "proctoring_entries": proctoring_entries,
        }
        return render(request, "admin/participant_inspect.html", context)

    @admin.display(description="Report")
    def full_report_link(self, obj: Participant) -> str:
        inspect_url = reverse("admin:exam_participant_inspect", args=[obj.pk])
        dash_url = f"{reverse('home:student-dashboard')}?student_id={obj.user_id}"
        return format_html(
            '<a href="{}" style="margin-right:8px;font-weight:600;">Inspect</a>'
            '<a href="{}">Dashboard</a>',
            inspect_url,
            dash_url,
        )

    @admin.display(description="Proctoring & Answer Inspection")
    def inspection_summary(self, obj: Participant) -> str:
        inspect_url = reverse("admin:exam_participant_inspect", args=[obj.pk])
        events_count = len(obj.proctoring_log or [])
        return format_html(
            '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:12px;">'
            '<span><strong>{}</strong> proctoring event(s) &bull; '
            '<strong>{}</strong> Correct / <strong>{}</strong> Wrong / <strong>{}</strong> Skipped</span>'
            '<a href="{}" style="padding:6px 12px;border-radius:6px;background:#4f46e5;color:#fff;font-weight:600;text-decoration:none;">'
            'Open Full Inspection Page</a>'
            '</div>',
            events_count,
            obj.total_correct,
            obj.total_wrong,
            obj.total_unanswered,
            inspect_url,
        )

    @display(
        description="Status",
        ordering="is_submitted",
        label={
            True: "success",
            False: "warning"
        },
    )
    def status_badge(self, obj: Participant) -> tuple[bool, str]:
        return obj.is_submitted, "Submitted" if obj.is_submitted else "In Progress"

    @admin.display(description="Date", ordering="started_at")
    def exam_date(self, obj: Participant) -> Any:
        return obj.started_at.date() if obj.started_at else None

    def get_queryset(self, request: HttpRequest) -> QuerySet[Participant]:
        qs = super().get_queryset(request)
        if _is_admin(request.user):
            return qs
        return qs.filter(Q(exam__created_by=request.user) | Q(exam__shared_with__user=request.user)).distinct()

    @admin.action(description="Force-submit selected in-progress sessions", permissions=["change"])
    def force_submit_sessions(self, request: HttpRequest,
                              queryset: QuerySet[Participant]) -> None:
        updated = 0
        now = timezone.now()
        with transaction.atomic():
            for participant in queryset.filter(
                    is_submitted=False).select_related("exam"):
                participant.calculate_score()
                participant.is_submitted = True
                participant.submitted_at = now
                participant.save(update_fields=[
                    "score",
                    "total_correct",
                    "total_wrong",
                    "total_unanswered",
                    "is_submitted",
                    "submitted_at",
                ])
                updated += 1
        self.message_user(request, f"Force-submitted {updated} session(s).",
                          messages.SUCCESS)

    @admin.action(description="Re-grade selected submitted attempts", permissions=["change"])
    def regrade_submissions(self, request: HttpRequest,
                            queryset: QuerySet[Participant]) -> None:
        updated = 0
        with transaction.atomic():
            for participant in queryset.filter(
                    is_submitted=True).select_related("exam"):
                participant.calculate_score()
                participant.save(update_fields=[
                    "score", "total_correct", "total_wrong", "total_unanswered"
                ])
                updated += 1
        self.message_user(request, f"Re-graded {updated} submission(s).",
                          messages.SUCCESS)

    @admin.action(description="Export selected participants as CSV")
    def export_as_csv(self, request: HttpRequest,
                      queryset: QuerySet[Participant]) -> HttpResponse:
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = (
            'attachment; filename="participants.csv"')

        writer = csv.writer(response)
        writer.writerow(["Username", "Exam", "Score", "Date", "Submitted"])

        for participant in queryset.select_related("user", "exam"):
            date_val = (participant.started_at.date()
                        if participant.started_at else "")
            writer.writerow([
                _sanitize_csv_cell(
                    participant.user.username if participant.user else ""),
                _sanitize_csv_cell(
                    participant.exam.title if participant.exam else ""),
                participant.score,
                date_val,
                participant.is_submitted,
            ])

        return response
