from django.conf import settings
from django.db.models import Avg, Count, Q
from django.http import HttpRequest
from django.urls import reverse

from home.models import ContactMessage, User
from .models import AdminAuditLog, Category, Exam, Participant, Question


def environment_callback(request: HttpRequest) -> list[str]:
    """Display current environment pill in Unfold admin header."""
    if settings.DEBUG:
        return ["Development", "info"]
    return ["Production", "danger"]


def unread_messages_badge(request: HttpRequest) -> str:
    """Return unread ContactMessage count for Unfold sidebar badge."""
    if not request.user.has_perm("home.view_contactmessage"):
        return ""
    count = ContactMessage.objects.filter(
        status=ContactMessage.Status.NEW).count()
    return str(count) if count > 0 else ""


def active_sessions_badge(request: HttpRequest) -> str:
    """Return in-progress Participant count for Unfold sidebar badge."""
    user = request.user
    if not user.has_perm("exam.view_participant"):
        return ""
    qs = Participant.objects.filter(is_submitted=False)
    if not (user.is_superuser or getattr(user, "role", "") == User.Role.ADMIN):
        qs = qs.filter(Q(exam__created_by=user) | Q(exam__shared_with__user=user)).distinct()
    count = qs.count()
    return str(count) if count > 0 else ""


def dashboard_callback(request: HttpRequest, context: dict) -> dict:
    """Populate Unfold admin index with role-scoped exam portal KPIs, live sessions, and alerts."""
    user = request.user
    is_admin = user.is_superuser or getattr(user, "role",
                                            "") == User.Role.ADMIN

    exam_qs = Exam.objects.all()
    question_qs = Question.objects.all()
    participant_qs = Participant.objects.all()

    if not is_admin:
        exam_qs = exam_qs.filter(Q(created_by=user) | Q(shared_with__user=user)).distinct()
        question_qs = question_qs.filter(Q(exam__created_by=user) | Q(exam__shared_with__user=user)).distinct()
        participant_qs = participant_qs.filter(Q(exam__created_by=user) | Q(exam__shared_with__user=user)).distinct()

    exam_counts = exam_qs.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(is_active=True)),
    )
    total_questions = question_qs.count()
    participant_stats = participant_qs.aggregate(
        total=Count("id"),
        submitted=Count("id", filter=Q(is_submitted=True)),
        in_progress=Count("id", filter=Q(is_submitted=False)),
        flagged=Count("id", filter=Q(warning_count__gt=0)),
        avg_score=Avg("score", filter=Q(is_submitted=True)),
    )

    kpis = [
        {
            "title": "Active Exams",
            "value": exam_counts["active"] or 0,
            "subtitle": f"{exam_counts['total'] or 0} total exams",
            "icon": "school",
            "url":
            f"{reverse('admin:exam_exam_changelist')}?is_active__exact=1",
        },
        {
            "title": "Question Bank",
            "value": total_questions,
            "subtitle": "Total questions",
            "icon": "quiz",
            "url": reverse("admin:exam_question_changelist"),
        },
        {
            "title":
            "Exam Submissions",
            "value":
            participant_stats["submitted"] or 0,
            "subtitle":
            f"{participant_stats['in_progress'] or 0} in progress",
            "icon":
            "assignment_turned_in",
            "url":
            f"{reverse('admin:exam_participant_changelist')}?is_submitted__exact=1",
        },
        {
            "title":
            "Average Score",
            "value":
            round(participant_stats["avg_score"] or 0.0, 2),
            "subtitle":
            f"{participant_stats['flagged'] or 0} flagged attempts",
            "icon":
            "analytics",
            "url":
            f"{reverse('admin:exam_participant_changelist')}?warning_count__gt=0",
        },
    ]

    unread_messages_count = 0
    student_count = 0
    google_oauth_count = 0
    google_oauth_users = []
    audit_log_count = 0
    category_count = Category.objects.count()
    if is_admin:
        student_count = User.objects.filter(role=User.Role.STUDENT).count()
        google_oauth_qs = User.objects.filter(password__startswith="!").order_by("-date_joined")
        google_oauth_count = google_oauth_qs.count()
        google_oauth_users = list(google_oauth_qs[:6])
        unread_messages_count = ContactMessage.objects.filter(
            status=ContactMessage.Status.NEW).count()
        audit_log_count = AdminAuditLog.objects.count()
        kpis.append({
            "title":
            "Registered Students",
            "value":
            student_count,
            "subtitle":
            f"{google_oauth_count} Google OAuth · {unread_messages_count} unread",
            "icon":
            "group",
            "url":
            f"{reverse('admin:home_user_changelist')}?role__exact=STUDENT",
        })

    recent_submissions = (participant_qs.filter(
        is_submitted=True).select_related(
            "user", "exam").order_by("-submitted_at")[:8])

    active_sessions = (participant_qs.filter(
        is_submitted=False).select_related("user",
                                           "exam").order_by("-started_at")[:6])

    flagged_attempts = (participant_qs.filter(
        warning_count__gt=0).select_related("user", "exam").order_by(
            "-warning_count", "-started_at")[:6])

    exam_overview = list(
        exam_qs.annotate(
            question_count=Count("questions", distinct=True),
            attempt_count=Count("participants", distinct=True),
            avg_score=Avg("participants__score",
                          filter=Q(participants__is_submitted=True)),
        ).order_by("-created_at")[:6])
    for exam in exam_overview:
        effective_q = exam.question_count
        if exam.questions_to_serve and exam.questions_to_serve < effective_q:
            effective_q = exam.questions_to_serve
        total_marks = effective_q * exam.marks_per_question
        if exam.avg_score is not None and total_marks > 0:
            exam.avg_percentage = round(
                max(0.0, min(100.0, (exam.avg_score / total_marks) * 100)), 1)
        else:
            exam.avg_percentage = None

    context.update({
        "is_portal_admin": is_admin,
        "kpis": kpis,
        "recent_submissions": recent_submissions,
        "active_sessions": active_sessions,
        "flagged_attempts": flagged_attempts,
        "exam_overview": exam_overview,
        "unread_messages_count": unread_messages_count,
        "student_count": student_count,
        "google_oauth_count": google_oauth_count,
        "google_oauth_users": google_oauth_users,
        "category_count": category_count,
        "audit_log_count": audit_log_count,
    })
    return context
