from typing import Any

from django.contrib import messages
from django.db.models import Count
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.views.generic import ListView

from ..models import Exam


class HomeView(ListView):
    """Lists all active exams for authenticated users."""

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
        return (
            Exam.objects.filter(is_active=True)
            .annotate(question_count=Count("questions"))
            .order_by("-created_at")
        )
