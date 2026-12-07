from typing import Any, cast

from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import DetailView

from ..models import Participant


class ResultPageView(LoginRequiredMixin, DetailView):
    """Displays exam results and breakdown for a given participant."""

    model = Participant
    template_name = "exam/result.html"
    context_object_name = "participant"
    pk_url_kwarg = "participant_id"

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
        answers = participant.answers.select_related(
            "question", "selected_option"
        ).prefetch_related("question__options").all()
        context["answers"] = answers
        context["attempted_questions_count"] = answers.filter(
            selected_option__isnull=False).count()
        return context
