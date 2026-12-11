from typing import Any, cast

from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import DetailView

from ..models import Participant


class ResultPageView(LoginRequiredMixin, DetailView):
    """Displays exam results and breakdown using the unified exam_detail template."""

    model = Participant
    template_name = "exam_detail.html"
    context_object_name = "participant"
    slug_field = "uuid"
    slug_url_kwarg = "participant_uuid"

    def get_queryset(self):
        return (
            Participant.objects.filter(
                user=self.request.user,
                is_submitted=True,
            )
            .select_related("exam")
        )

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        participant = cast(Participant, context["participant"])
        answers = list(
            participant.answers.select_related(
                "question", "selected_option"
            )
            .prefetch_related("question__options")
            .order_by("question__order", "id")
            .all()
        )

        total_questions = participant.exam.questions.count()
        total_marks = total_questions * participant.exam.marks_per_question
        attempted = participant.total_correct + participant.total_wrong
        accuracy = (
            round((participant.total_correct / attempted) * 100, 1)
            if attempted > 0 else 0.0
        )
        score_percent = (
            round((participant.score / total_marks) * 100, 1)
            if total_marks > 0 else 0.0
        )

        context["answers"] = answers
        context["total_questions"] = total_questions
        context["attempted_questions"] = attempted
        context["attempted_questions_count"] = attempted
        context["accuracy"] = accuracy
        context["score_percent"] = score_percent
        return context
