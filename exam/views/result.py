from typing import Any, cast

from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import DetailView

from ..models import Participant


def build_exam_result_context(participant: Participant) -> dict[str, Any]:
    """Build shared scorecard, rank, percentile, and answer breakdown context."""
    answers = list(
        participant.answers.select_related("question", "selected_option")
        .prefetch_related("question__options")
        .order_by("question__order", "id")
        .all()
    )

    total_questions = len(answers) if answers else participant.exam.questions.count()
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

    submitted_qs = Participant.objects.filter(
        exam=participant.exam, is_submitted=True
    )
    total_participants = submitted_qs.count()
    higher_count = submitted_qs.filter(score__gt=participant.score).count()
    rank = higher_count + 1 if total_participants > 0 else 1
    if total_participants <= 1:
        percentile = 100.0
    else:
        percentile = round(
            ((total_participants - rank) / (total_participants - 1)) * 100, 1
        )

    return {
        "answers": answers,
        "total_questions": total_questions,
        "total_marks": round(total_marks, 2),
        "attempted_questions": attempted,
        "attempted_questions_count": attempted,
        "accuracy": accuracy,
        "score_percent": score_percent,
        "rank": rank,
        "total_participants": total_participants,
        "percentile": percentile,
    }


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
        context.update(build_exam_result_context(participant))
        return context
