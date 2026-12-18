from typing import Any, cast

from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import DetailView

from ..models import Participant


def build_exam_result_context(participant: Participant) -> dict[str, Any]:
    """Build shared scorecard, rank, percentile, and answer breakdown context."""
    answers = list(
        participant.answers.select_related(
            "question",
            "selected_option").prefetch_related("question__options").order_by(
                "question__order", "id").all())

    total_questions = len(
        answers) if answers else participant.exam.questions.count()
    total_marks = total_questions * participant.exam.marks_per_question
    attempted = participant.total_correct + participant.total_wrong
    accuracy = (round((participant.total_correct / attempted) *
                      100, 1) if attempted > 0 else 0.0)
    score_percent = (round((participant.score / total_marks) *
                           100, 1) if total_marks > 0 else 0.0)

    submitted_qs = Participant.objects.filter(exam=participant.exam,
                                              is_submitted=True)
    total_participants = submitted_qs.count()
    higher_count = submitted_qs.filter(score__gt=participant.score).count()
    rank = higher_count + 1 if total_participants > 0 else 1
    if total_participants <= 1:
        percentile = 100.0
    else:
        percentile = round(
            ((total_participants - rank) / (total_participants - 1)) * 100, 1)

    passed = participant.passed
    if passed is None and participant.exam.pass_percentage is not None and total_marks > 0:
        passed = score_percent >= participant.exam.pass_percentage

    leaderboard = []
    if participant.exam.show_leaderboard:
        best_by_user: dict[int, dict[str, Any]] = {}
        for row in (submitted_qs.select_related("user").only(
                "user_id", "user__username", "score", "started_at",
                "submitted_at")):
            dur_secs = (max(
                0, int((row.submitted_at - row.started_at).total_seconds()))
                        if row.submitted_at and row.started_at else 999999)
            entry = {
                "user_id":
                row.user_id,
                "username":
                row.user.username,
                "score":
                row.score,
                "score_percentage":
                round(max(0.0, min(100.0, (row.score / total_marks) *
                                   100)), 1) if total_marks > 0 else 0.0,
                "dur_secs":
                dur_secs,
                "submitted_at":
                row.submitted_at,
                "duration_display":
                f"{dur_secs // 60}m {dur_secs % 60}s"
                if dur_secs < 999999 else "—",
                "is_current_user":
                row.user_id == participant.user_id,
            }
            prev = best_by_user.get(row.user_id)
            entry_ts = entry["submitted_at"].timestamp(
            ) if entry["submitted_at"] else float("inf")
            prev_ts = (prev["submitted_at"].timestamp()
                       if prev and prev["submitted_at"] else float("inf"))
            if prev is None or ((-entry["score"], entry["dur_secs"], entry_ts)
                                < (-prev["score"], prev["dur_secs"], prev_ts)):
                best_by_user[row.user_id] = entry

        sorted_entries = sorted(
            best_by_user.values(),
            key=lambda e: (-e["score"], e["dur_secs"]),
        )[:10]
        for idx, entry in enumerate(sorted_entries, start=1):
            entry["rank"] = idx
            leaderboard.append(entry)

    return {
        "answers": answers,
        "total_questions": total_questions,
        "total_marks": round(total_marks, 2),
        "attempted_questions": attempted,
        "attempted_questions_count": attempted,
        "accuracy": accuracy,
        "score_percent": score_percent,
        "passed": passed,
        "leaderboard": leaderboard,
        "rank": rank,
        "total_participants": total_participants,
        "percentile": percentile,
        "pending_descriptive_count": participant.pending_descriptive_count,
    }


class ResultPageView(LoginRequiredMixin, DetailView):
    """Displays exam results and breakdown using the unified exam_detail template."""

    model = Participant
    template_name = "exam_detail.html"
    context_object_name = "participant"
    slug_field = "uuid"
    slug_url_kwarg = "participant_uuid"

    def get_queryset(self):
        return (Participant.objects.filter(
            user=self.request.user,
            is_submitted=True,
        ).select_related("exam"))

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        participant = cast(Participant, context["participant"])
        context.update(build_exam_result_context(participant))
        return context
