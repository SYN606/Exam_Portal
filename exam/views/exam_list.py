from typing import Any

from django.contrib import messages
from django.db.models import Count, Q
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.views.generic import ListView

from ..models import Category, Exam, Participant


class HomeView(ListView):
    """Lists all active exams for authenticated users with category, search, and attempt metadata."""

    model = Exam
    template_name = "exam/home.html"
    context_object_name = "exams"

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponse:
        if not request.user.is_authenticated:
            messages.error(request,
                           "Please login first before attempting exams!")
            return redirect("home:login")
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        now = timezone.now()
        qs = (Exam.objects.filter(is_active=True).filter(
            Q(end_time__isnull=True)
            | Q(end_time__gt=now)).select_related("category").annotate(
                question_count=Count("questions", distinct=True)).order_by(
                    "-created_at"))
        category_slug = self.request.GET.get("category", "").strip()
        if category_slug:
            qs = qs.filter(category__slug=category_slug)
        search_query = self.request.GET.get("q", "").strip()
        if search_query:
            qs = qs.filter(
                Q(title__icontains=search_query)
                | Q(description__icontains=search_query))
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        now = timezone.now()
        exams = list(context["exams"])

        if exams:
            attempt_counts = {
                row["exam_id"]: row["used"]
                for row in Participant.objects.filter(
                    user=self.request.user,
                    exam__in=exams,
                    is_submitted=True,
                ).values("exam_id").annotate(used=Count("id"))
            }
            active_exam_ids = set(
                Participant.objects.filter(
                    user=self.request.user,
                    exam__in=exams,
                    is_submitted=False,
                ).values_list("exam_id", flat=True))
            for exam in exams:
                used = attempt_counts.get(exam.id, 0)
                q_count = exam.total_questions
                if exam.questions_to_serve and exam.questions_to_serve < q_count:
                    q_count = exam.questions_to_serve
                exam.served_questions = q_count
                exam.attempt_total_marks = round(
                    q_count * exam.marks_per_question, 2)
                exam.attempts_used = used
                exam.can_attempt = exam.max_attempts is None or used < exam.max_attempts
                exam.is_upcoming = bool(exam.start_time
                                        and exam.start_time > now)
                exam.has_active_session = exam.id in active_exam_ids

        context["exams"] = exams
        context["categories"] = Category.objects.all()
        context["selected_category"] = self.request.GET.get("category",
                                                            "").strip()
        context["search_query"] = self.request.GET.get("q", "").strip()
        return context
