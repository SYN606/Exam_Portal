import csv
import io
import logging
from typing import Any

from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Max, QuerySet
from django.forms.models import BaseInlineFormSet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from unfold.admin import ModelAdmin, TabularInline
from unfold.decorators import display

from .models import Exam, Option, Participant, Question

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
        "created_by",
        "status_badge",
        "total_questions",
        "participant_count",
        "duration_display",
        "marking_scheme",
        "quick_links",
    )
    list_filter = ("is_active", "created_at")
    list_filter_submit = True
    search_fields = ("title", "description")
    readonly_fields = ("created_by", "created_at")
    list_select_related = ("created_by", )
    actions = ["clone_selected_exams", "activate_exams", "deactivate_exams"]

    fieldsets = (
        (
            "Exam Details",
            {
                "fields": ("title", "description", "is_active"),
            },
        ),
        (
            "Timing & Scoring",
            {
                "fields": (
                    "duration",
                    ("marks_per_question", "negative_marks"),
                    ("questions_to_serve", "max_attempts"),
                    ("start_time", "end_time"),
                ),
            },
        ),
        (
            "Ownership",
            {
                "classes": ("collapse", ),
                "fields": ("created_by", "created_at"),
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
        csv_url = reverse("admin:export_exam_csv", args=[obj.pk])
        return format_html(
            '<a href="{}" style="margin-right:8px;">Questions</a>'
            '<a href="{}" style="margin-right:8px;">Submissions</a>'
            '<a href="{}">CSV</a>',
            q_url,
            p_url,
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
        ]
        return custom_urls + urls

    def export_exam_csv_view(self, request: HttpRequest,
                             exam_id: int) -> HttpResponse:
        exam = get_object_or_404(self.get_queryset(request), pk=exam_id)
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
        description="Clone selected exams (with questions & options)")
    def clone_selected_exams(self, request: HttpRequest,
                             queryset: QuerySet[Exam]) -> None:
        cloned_count = 0
        with transaction.atomic():
            for exam in queryset.prefetch_related("questions__options"):
                new_exam = Exam.objects.create(
                    title=f"{exam.title} (Copy)",
                    description=exam.description,
                    duration=exam.duration,
                    marks_per_question=exam.marks_per_question,
                    negative_marks=exam.negative_marks,
                    questions_to_serve=exam.questions_to_serve,
                    max_attempts=exam.max_attempts,
                    created_by=request.user,  # type: ignore[arg-type]
                    is_active=False,
                    start_time=exam.start_time,
                    end_time=exam.end_time,
                )
                for q in exam.questions.all():
                    new_q = Question.objects.create(
                        exam=new_exam,
                        text=q.text,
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
        self.message_user(
            request,
            f"Cloned {cloned_count} exam(s) as inactive drafts.",
            messages.SUCCESS,
        )

    @admin.action(description="Activate selected exams")
    def activate_exams(self, request: HttpRequest,
                       queryset: QuerySet[Exam]) -> None:
        updated = queryset.update(is_active=True)
        self.message_user(request, f"Activated {updated} exam(s).",
                          messages.SUCCESS)

    @admin.action(description="Deactivate selected exams")
    def deactivate_exams(self, request: HttpRequest,
                         queryset: QuerySet[Exam]) -> None:
        updated = queryset.update(is_active=False)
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
        return qs.filter(created_by=request.user)


# QUESTION ADMIN
@admin.register(Question)
class QuestionAdmin(ModelAdmin):
    list_display = ("short_text", "exam", "order", "option_count")
    list_filter = ("exam", )
    list_filter_submit = True
    list_select_related = ("exam", )
    search_fields = ("text", "exam__title")
    inlines = [OptionInline]
    change_list_template = "admin/question_changelist.html"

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
        return qs.filter(exam__created_by=request.user)

    def formfield_for_foreignkey(self, db_field: Any, request: HttpRequest,
                                 **kwargs: Any) -> Any:
        if db_field.name == "exam" and not _is_admin(request.user):
            kwargs["queryset"] = Exam.objects.filter(created_by=request.user)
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
        response = HttpResponse(content_type="text/csv")
        response[
            "Content-Disposition"] = 'attachment; filename="questions_sample.csv"'
        writer = csv.writer(response)
        writer.writerow([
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
            "Which keyword defines a function in Python?",
            "func",
            "def",
            "function",
            "lambda",
            "B",
            "Python uses the 'def' keyword to define functions.",
            "2",
        ])
        return response

    def import_csv(
            self, request: HttpRequest) -> HttpResponse | HttpResponseRedirect:
        if request.method == "POST":
            csv_file = request.FILES.get("csv_file")
            exam_id = request.POST.get("exam_id")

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
            if not exam or (not _is_admin(request.user)
                            and exam.created_by != request.user):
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

                normalized_fieldnames = [(name or "").strip().lower()
                                         for name in raw_reader.fieldnames]
                required_fields = {
                    "question",
                    "option_a",
                    "option_b",
                    "option_c",
                    "option_d",
                    "correct_option",
                }
                if not required_fields.issubset(set(normalized_fieldnames)):
                    messages.error(
                        request,
                        "Invalid CSV headers. Required: question, option_a, option_b, option_c, option_d, correct_option (optional: explanation, order)",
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
                        correct_option = row.get("correct_option", "").upper()
                        explanation_text = row.get("explanation", "")
                        raw_order = row.get("order", "")

                        if not question_text:
                            errors.append(
                                f"Row {row_num}: Missing question text.")
                            continue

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

                        valid_options = [(key, txt) for key, txt in options_map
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
                            text=question_text,
                            explanation=explanation_text,
                            order=q_order,
                        )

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

    def inspect_participant_view(self, request: HttpRequest, participant_id: int) -> HttpResponse:
        participant = get_object_or_404(
            self.get_queryset(request).select_related("user", "exam"),
            pk=participant_id,
        )
        answers = list(
            participant.answers.select_related("question", "selected_option")
            .prefetch_related("question__options")
            .order_by("question__order", "question_id")
        )
        answer_rows = []
        for idx, ans in enumerate(answers, start=1):
            correct_opt = next((o.text for o in ans.question.options.all() if o.is_correct), "—")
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
                "index": idx,
                "question_text": ans.question.text,
                "selected_text": selected_text,
                "correct_text": correct_opt,
                "status_key": status_key,
            })

        raw_log = participant.proctoring_log or []
        proctoring_entries = [
            {
                "timestamp": entry.get("timestamp", "—") if isinstance(entry, dict) else "—",
                "reason": entry.get("reason", str(entry)) if isinstance(entry, dict) else str(entry),
            }
            for entry in raw_log
        ]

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
        return qs.filter(exam__created_by=request.user)

    @admin.action(description="Force-submit selected in-progress sessions")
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

    @admin.action(description="Re-grade selected submitted attempts")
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
