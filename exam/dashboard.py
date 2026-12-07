from django.db.models import Avg, Count, Q
from django.http import HttpRequest

from home.models import User
from .models import Exam, Participant, Question


def dashboard_callback(request: HttpRequest, context: dict) -> dict:
    """Populate Unfold admin index with role-scoped exam portal KPIs and activity."""
    user = request.user
    is_admin = user.is_superuser or getattr(user, "role", "") == User.Role.ADMIN

    exam_qs = Exam.objects.all()
    question_qs = Question.objects.all()
    participant_qs = Participant.objects.all()

    if not is_admin:
        exam_qs = exam_qs.filter(created_by=user)
        question_qs = question_qs.filter(exam__created_by=user)
        participant_qs = participant_qs.filter(exam__created_by=user)

    exam_counts = exam_qs.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(is_active=True)),
    )
    total_questions = question_qs.count()
    participant_stats = participant_qs.aggregate(
        total=Count("id"),
        submitted=Count("id", filter=Q(is_submitted=True)),
        in_progress=Count("id", filter=Q(is_submitted=False)),
        avg_score=Avg("score", filter=Q(is_submitted=True)),
    )

    kpis = [
        {
            "title": "Active Exams",
            "value": exam_counts["active"] or 0,
            "subtitle": f"{exam_counts['total'] or 0} total exams",
            "icon": "school",
        },
        {
            "title": "Question Bank",
            "value": total_questions,
            "subtitle": "Total questions",
            "icon": "quiz",
        },
        {
            "title": "Exam Submissions",
            "value": participant_stats["submitted"] or 0,
            "subtitle": f"{participant_stats['in_progress'] or 0} in progress",
            "icon": "assignment_turned_in",
        },
        {
            "title": "Average Score",
            "value": round(participant_stats["avg_score"] or 0.0, 2),
            "subtitle": "Across submitted attempts",
            "icon": "analytics",
        },
    ]

    if is_admin:
        student_count = User.objects.filter(role=User.Role.STUDENT).count()
        kpis.append({
            "title": "Registered Students",
            "value": student_count,
            "subtitle": "Student accounts",
            "icon": "group",
        })

    recent_submissions = (
        participant_qs.filter(is_submitted=True)
        .select_related("user", "exam")
        .order_by("-submitted_at")[:8]
    )

    exam_overview = (
        exam_qs.annotate(
            question_count=Count("questions", distinct=True),
            attempt_count=Count("participants", distinct=True),
            avg_score=Avg("participants__score", filter=Q(participants__is_submitted=True)),
        )
        .order_by("-created_at")[:6]
    )

    context.update({
        "kpis": kpis,
        "recent_submissions": recent_submissions,
        "exam_overview": exam_overview,
    })
    return context
