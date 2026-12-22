from datetime import timedelta
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Avg, Count, Max, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.generic import DetailView, ListView
from exam.models import Exam, Participant, ParticipantAnswer, Question
from exam.views.result import build_exam_result_context
from home.models import User


def _format_duration(started_at, submitted_at) -> str:
    """Format elapsed duration between start and submission into a compact string."""
    if not started_at or not submitted_at:
        return "—"
    total_seconds = max(0, int((submitted_at - started_at).total_seconds()))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours > 0:
        return f"{hours}h {minutes}m"
    if minutes > 0:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


def _compute_attempt_total(q_count: int, questions_to_serve, marks_per_question: float) -> float:
    """Compute total possible marks for an attempt."""
    effective_count = q_count
    if questions_to_serve and questions_to_serve < effective_count:
        effective_count = questions_to_serve
    return round(effective_count * marks_per_question, 2)


class StudentDashboardView(LoginRequiredMixin, ListView):
    """Rich student dashboard showing active sessions, trend analytics, available exams, and history."""

    model = Participant
    template_name = "student_dashboard.html"
    context_object_name = "submitted_exams"
    paginate_by = 10

    def _get_target_user(self):
        user = self.request.user
        student_id = self.request.GET.get("student_id", "").strip()
        is_admin = user.is_superuser or getattr(user, "role", "") == User.Role.ADMIN
        if student_id and is_admin:
            return get_object_or_404(User, pk=student_id)
        return user

    def get_queryset(self):
        self.target_user = self._get_target_user()
        qs = (
            Participant.objects.filter(user=self.target_user, is_submitted=True)
            .select_related("exam")
            .annotate(exam_question_count=Count("exam__questions", distinct=True))
            .order_by("-submitted_at")
        )
        search_query = self.request.GET.get("q", "").strip()
        if search_query:
            qs = qs.filter(exam__title__icontains=search_query)
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        now = timezone.now()
        target_user = getattr(self, "target_user", self._get_target_user())

        for item in context["submitted_exams"]:
            item.exam.question_count = item.exam_question_count
            total_marks = item.attempt_total_marks
            item.score_percentage = (
                round(max(0.0, min(100.0, (item.score / total_marks) * 100)), 1)
                if total_marks > 0
                else 0.0
            )
            item.duration_taken = _format_duration(item.started_at, item.submitted_at)

        user_submissions = Participant.objects.filter(
            user=target_user,
            is_submitted=True,
        )

        stats = user_submissions.aggregate(
            total_exams=Count("id"),
            avg_score=Avg("score"),
            best_score=Max("score"),
            total_correct=Sum("total_correct"),
            total_wrong=Sum("total_wrong"),
            total_unanswered=Sum("total_unanswered"),
        )

        total_correct = stats["total_correct"] or 0
        total_wrong = stats["total_wrong"] or 0
        total_unanswered = stats["total_unanswered"] or 0
        total_attempted = total_correct + total_wrong
        total_questions_encountered = total_attempted + total_unanswered

        accuracy_rate = (
            round((total_correct / total_attempted) * 100, 1)
            if total_attempted > 0
            else 0.0
        )
        completion_rate = (
            round((total_attempted / total_questions_encountered) * 100, 1)
            if total_questions_encountered > 0
            else 0.0
        )
        avg_score = round(stats["avg_score"] or 0.0, 2)
        best_score = round(stats["best_score"] or 0.0, 2)

        # Compute percentage metrics & recent trend points without N+1 queries
        recent_rows = list(
            user_submissions.select_related("exam")
            .annotate(exam_question_count=Count("exam__questions", distinct=True))
            .order_by("-submitted_at")
            .values(
                "score",
                "attempt_number",
                "submitted_at",
                "exam__title",
                "exam__marks_per_question",
                "exam__questions_to_serve",
                "exam_question_count",
            )[:10]
        )

        percentages = []
        trend_points = []
        for row in reversed(recent_rows):
            total_marks = _compute_attempt_total(
                row["exam_question_count"],
                row["exam__questions_to_serve"],
                row["exam__marks_per_question"],
            )
            pct = (
                round(max(0.0, min(100.0, (row["score"] / total_marks) * 100)), 1)
                if total_marks > 0
                else 0.0
            )
            percentages.append(pct)
            title = row["exam__title"]
            trend_points.append({
                "title": title,
                "short_title": title[:16] + ("…" if len(title) > 16 else ""),
                "percentage": pct,
                "score": row["score"],
                "total": total_marks,
                "attempt": row["attempt_number"],
                "date": row["submitted_at"].strftime("%b %d") if row["submitted_at"] else "",
            })

        # Precompute SVG coordinates (viewBox 0 0 600 170) for the trend chart
        if trend_points:
            count = len(trend_points)
            x_start, x_end = 36, 564
            y_top, y_bottom = 20, 136
            step_x = (x_end - x_start) / max(1, count - 1)
            for idx, pt in enumerate(trend_points):
                x = 300.0 if count == 1 else round(x_start + idx * step_x, 1)
                y = round(y_bottom - (pt["percentage"] / 100.0) * (y_bottom - y_top), 1)
                pt["x"] = x
                pt["y"] = y
            polyline_points = " ".join(f"{pt['x']},{pt['y']}" for pt in trend_points)
            area_points = f"{trend_points[0]['x']},{y_bottom} {polyline_points} {trend_points[-1]['x']},{y_bottom}"
        else:
            polyline_points = ""
            area_points = ""

        avg_percentage = round(sum(percentages) / len(percentages), 1) if percentages else 0.0
        best_percentage = max(percentages) if percentages else 0.0

        # Active (in-progress) exam sessions that have not expired
        in_progress_qs = (
            Participant.objects.filter(
                user=target_user,
                is_submitted=False,
                exam__is_active=True,
            )
            .select_related("exam")
            .order_by("-started_at")
        )
        active_sessions = []
        active_exam_ids = set()
        for session in in_progress_qs:
            deadline = session.started_at + timedelta(minutes=session.exam.duration)
            if session.exam.end_time and session.exam.end_time < deadline:
                deadline = session.exam.end_time
            if deadline > now and session.exam_id not in active_exam_ids:
                remaining_secs = int((deadline - now).total_seconds())
                session.remaining_minutes = max(1, (remaining_secs + 59) // 60)
                active_sessions.append(session)
                active_exam_ids.add(session.exam_id)

        # Available exams (active and not past end_time) with user's attempt counts
        available_exams = list(
            Exam.objects.filter(is_active=True)
            .filter(Q(end_time__isnull=True) | Q(end_time__gt=now))
            .annotate(question_count=Count("questions", distinct=True))
            .order_by("-created_at")[:6]
        )
        if available_exams:
            attempt_counts = {
                row["exam_id"]: row["used"]
                for row in Participant.objects.filter(
                    user=target_user,
                    exam__in=available_exams,
                )
                .values("exam_id")
                .annotate(used=Count("id"))
            }
            for exam in available_exams:
                used = attempt_counts.get(exam.id, 0)
                exam.attempts_used = used
                exam.can_attempt = exam.max_attempts is None or used < exam.max_attempts
                exam.is_upcoming = bool(exam.start_time and exam.start_time > now)
                exam.has_active_session = exam.id in active_exam_ids
            available_exams.sort(
                key=lambda e: (
                    0 if e.has_active_session else (1 if (e.can_attempt and not e.is_upcoming) else (2 if e.is_upcoming else 3)),
                    -e.created_at.timestamp(),
                )
            )

        context["total_exams"] = stats["total_exams"] or 0
        context["avg_score"] = avg_score
        context["best_score"] = best_score
        context["avg_percentage"] = avg_percentage
        context["best_percentage"] = best_percentage
        context["total_correct"] = total_correct
        context["total_wrong"] = total_wrong
        context["total_unanswered"] = total_unanswered
        context["total_attempted"] = total_attempted
        context["total_questions_encountered"] = total_questions_encountered
        context["accuracy_rate"] = accuracy_rate
        context["completion_rate"] = completion_rate

        # Weak-area / Topic Breakdown aggregated by Exam Category
        topic_rows = (
            user_submissions.values("exam__category__name")
            .annotate(
                attempts=Count("id"),
                correct=Sum("total_correct"),
                wrong=Sum("total_wrong"),
                unanswered=Sum("total_unanswered"),
            )
            .order_by("exam__category__name")
        )
        topic_breakdown = []
        for tr in topic_rows:
            c = tr["correct"] or 0
            w = tr["wrong"] or 0
            att = c + w
            acc = round((c / att) * 100, 1) if att > 0 else 0.0
            topic_breakdown.append({
                "name": tr["exam__category__name"] or "General",
                "attempts": tr["attempts"],
                "correct": c,
                "wrong": w,
                "unanswered": tr["unanswered"] or 0,
                "accuracy": acc,
            })
        topic_breakdown.sort(key=lambda x: x["accuracy"])
        context["topic_breakdown"] = topic_breakdown
        context["available_exams"] = available_exams
        context["active_sessions"] = active_sessions
        context["trend_points"] = trend_points
        context["trend_polyline"] = polyline_points
        context["trend_area"] = area_points
        context["search_query"] = self.request.GET.get("q", "").strip()
        context["target_user"] = target_user
        context["is_admin_viewing"] = target_user.pk != self.request.user.pk

        return context


class StudentExamDetailView(LoginRequiredMixin, DetailView):
    """Shows right and wrong answer breakdown, explanations, and question filtering."""

    model = Participant
    template_name = "exam_detail.html"
    context_object_name = "participant"
    slug_field = "uuid"
    slug_url_kwarg = "participant_uuid"

    def get_queryset(self):
        user = self.request.user
        base_qs = Participant.objects.filter(is_submitted=True).select_related("exam", "user")
        if user.is_superuser or getattr(user, "role", "") == User.Role.ADMIN:
            return base_qs
        if getattr(user, "role", "") == User.Role.TEACHER:
            return base_qs.filter(
                Q(user=user) | Q(exam__created_by=user) | Q(exam__shared_with__user=user)
            ).distinct()
        return base_qs.filter(user=user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        participant = context["participant"]
        context.update(build_exam_result_context(participant))
        return context


class RevisionView(LoginRequiredMixin, ListView):
    """Wrong and skipped question revision bank scoped to submitted attempts only."""

    model = ParticipantAnswer
    template_name = "revision.html"
    context_object_name = "missed_answers"
    paginate_by = 15

    def get_queryset(self):
        is_desc = Q(question__question_type=Question.QuestionType.DESCRIPTIVE)
        wrong_q = (
            (~is_desc & Q(selected_option__isnull=False, selected_option__is_correct=False))
            | (is_desc & Q(marks_awarded__isnull=False, marks_awarded__lte=0) & ~Q(text_answer=""))
        )
        skipped_q = (
            (~is_desc & Q(selected_option__isnull=True))
            | (is_desc & Q(text_answer=""))
        )
        qs = (
            ParticipantAnswer.objects.filter(
                participant__user=self.request.user,
                participant__is_submitted=True,
            )
            .filter(wrong_q | skipped_q)
            .select_related("question", "selected_option", "participant", "participant__exam")
            .prefetch_related("question__options")
            .order_by("-participant__submitted_at", "question__order")
        )
        mode = self.request.GET.get("filter", "all")
        if mode == "wrong":
            qs = qs.filter(wrong_q)
        elif mode == "skipped":
            qs = qs.filter(skipped_q)
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["filter_mode"] = self.request.GET.get("filter", "all")
        return context

