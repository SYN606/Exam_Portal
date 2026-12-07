import csv
import io
import logging
from typing import Any

from django.contrib import admin, messages
from django.db import transaction
from django.db.models import Count, QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import path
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


# INLINE OPTION ADMIN
class OptionInline(TabularInline):
    model = Option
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
    )
    list_filter = ("is_active", "created_at")
    list_filter_submit = True
    search_fields = ("title", "description")
    readonly_fields = ("created_by", "created_at")
    list_select_related = ("created_by",)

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
                    ("start_time", "end_time"),
                ),
            },
        ),
        (
            "Ownership",
            {
                "classes": ("collapse",),
                "fields": ("created_by", "created_at"),
            },
        ),
    )

    @display(
        description="Status",
        ordering="is_active",
        label={True: "success", False: "danger"},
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
        if request.user.is_superuser or getattr(request.user, "role",
                                                "") == "ADMIN":
            return qs
        return qs.filter(created_by=request.user)


# QUESTION ADMIN
@admin.register(Question)
class QuestionAdmin(ModelAdmin):
    list_display = ("short_text", "exam", "order", "option_count")
    list_filter = ("exam",)
    list_filter_submit = True
    list_select_related = ("exam",)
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
            opt_count=Count("options", distinct=True)
        )
        if request.user.is_superuser or getattr(request.user, "role",
                                                "") == "ADMIN":
            return qs
        return qs.filter(exam__created_by=request.user)

    def formfield_for_foreignkey(self, db_field: Any, request: HttpRequest,
                                 **kwargs: Any) -> Any:
        if db_field.name == "exam" and not (request.user.is_superuser
                                            or getattr(request.user, "role",
                                                       "") == "ADMIN"):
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
        ]
        return custom_urls + urls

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
                    request, "CSV file is too large. Maximum allowed size is 5 MB.")
                return redirect(request.path)

            exam = Exam.objects.filter(id=exam_id).first()
            is_admin = (request.user.is_superuser
                        or getattr(request.user, "role", "") == "ADMIN")
            if not exam or (not is_admin and exam.created_by != request.user):
                messages.error(request,
                               "Permission denied or exam does not exist.")
                return redirect(request.path)

            try:
                decoded_file = csv_file.read().decode("utf-8-sig")
                io_string = io.StringIO(decoded_file)
                reader = csv.DictReader(io_string)

                required_fields = {
                    "question",
                    "option_a",
                    "option_b",
                    "option_c",
                    "option_d",
                    "correct_option",
                }
                if not reader.fieldnames or not required_fields.issubset(
                        set(reader.fieldnames)):
                    messages.error(
                        request,
                        "Invalid CSV headers. Required: question, option_a, option_b, option_c, option_d, correct_option",
                    )
                    return redirect(request.path)

                imported_count = 0
                errors: list[str] = []

                with transaction.atomic():
                    for row_num, row in enumerate(reader, start=2):
                        question_text = (row.get("question") or "").strip()
                        correct_option = ((row.get("correct_option")
                                           or "").strip().upper())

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
                            ("A", (row.get("option_a") or "").strip()),
                            ("B", (row.get("option_b") or "").strip()),
                            ("C", (row.get("option_c") or "").strip()),
                            ("D", (row.get("option_d") or "").strip()),
                        ]

                        valid_options = [(key, txt) for key, txt in options_map
                                         if txt]
                        if len(valid_options) < 2:
                            errors.append(
                                f"Row {row_num}: Question must have at least 2 non-empty options."
                            )
                            continue

                        question = Question.objects.create(exam=exam,
                                                           text=question_text)

                        options_to_create = [
                            Option(
                                question=question,
                                text=text,
                                is_correct=(key == correct_option),
                            ) for key, text in valid_options
                        ]
                        Option.objects.bulk_create(options_to_create)
                        imported_count += 1

                    if errors and imported_count == 0:
                        transaction.set_rollback(True)
                        for err in errors[:5]:
                            messages.error(request, err)
                        return redirect(request.path)

                if errors:
                    messages.warning(
                        request,
                        f"Imported {imported_count} questions with warnings. Skipped {len(errors)} invalid rows.",
                    )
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
                    "An unexpected error occurred during import. Please check the file and try again.")
                return redirect(request.path)

        if request.user.is_superuser or getattr(request.user, "role",
                                                "") == "ADMIN":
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
        "score",
        "breakdown_display",
        "warning_count",
        "status_badge",
        "exam_date",
    )
    list_filter = ("exam", "is_submitted")
    list_filter_submit = True
    search_fields = ("user__username", "user__email", "exam__title")
    list_select_related = ("user", "exam")
    readonly_fields = (
        "user",
        "exam",
        "score",
        "total_correct",
        "total_wrong",
        "total_unanswered",
        "warning_count",
        "proctoring_log",
        "started_at",
        "submitted_at",
    )
    actions = ["export_as_csv"]

    @admin.display(description="C / W / S")
    def breakdown_display(self, obj: Participant) -> str:
        return f"{obj.total_correct} / {obj.total_wrong} / {obj.total_unanswered}"

    @display(
        description="Status",
        ordering="is_submitted",
        label={True: "success", False: "warning"},
    )
    def status_badge(self, obj: Participant) -> tuple[bool, str]:
        return obj.is_submitted, "Submitted" if obj.is_submitted else "In Progress"

    @admin.display(description="Date", ordering="started_at")
    def exam_date(self, obj: Participant) -> Any:
        return obj.started_at.date() if obj.started_at else None

    def get_queryset(self, request: HttpRequest) -> QuerySet[Participant]:
        qs = super().get_queryset(request)
        if request.user.is_superuser or getattr(request.user, "role",
                                                "") == "ADMIN":
            return qs
        return qs.filter(exam__created_by=request.user)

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
                _sanitize_csv_cell(participant.user.username if participant.user else ""),
                _sanitize_csv_cell(participant.exam.title if participant.exam else ""),
                participant.score,
                date_val,
                participant.is_submitted,
            ])

        return response
