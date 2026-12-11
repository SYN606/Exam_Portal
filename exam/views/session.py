import json
import random
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from ..models import Exam, Participant, ParticipantAnswer, Question


class StartExamView(LoginRequiredMixin, View):
    """Initializes exam sessions and renders the active exam page."""

    login_url = "home:login"

    def get(self, request: HttpRequest, exam_uuid: UUID) -> HttpResponse:
        exam = get_object_or_404(Exam, uuid=exam_uuid, is_active=True)
        now = timezone.now()

        if exam.start_time and now < exam.start_time:
            return render(request, "exam/not_started.html", {"exam": exam})

        if exam.end_time and now > exam.end_time:
            return render(request, "exam/ended.html", {"exam": exam})

        participant, created = Participant.objects.get_or_create(
            user=request.user, exam=exam)

        if created or not participant.started_at:
            participant.started_at = timezone.now()
            participant.save(update_fields=["started_at"])

        if participant.is_submitted:
            return render(request, "exam/already_submitted.html",
                          {"exam": exam})

        questions = list(
            Question.objects.filter(exam=exam).prefetch_related("options")
        )

        if (created or not ParticipantAnswer.objects.filter(
                participant=participant).exists()):
            ParticipantAnswer.objects.bulk_create([
                ParticipantAnswer(participant=participant, question=q)
                for q in questions
            ],
                                                  ignore_conflicts=True)

        elapsed = (timezone.now() - participant.started_at).total_seconds()
        remaining_seconds = max(0, exam.duration * 60 - int(elapsed))

        if remaining_seconds <= 0:
            participant.is_submitted = True
            participant.submitted_at = timezone.now()
            participant.save(update_fields=["is_submitted", "submitted_at"])
            participant.calculate_score()

            messages.error(request,
                           "Time is up! Your exam has been submitted.")
            return redirect("exam:result_page", participant_uuid=participant.uuid)

        saved_answers = dict(
            ParticipantAnswer.objects.filter(
                participant=participant,
                selected_option__isnull=False).values_list(
                    "question_id", "selected_option_id"))

        # Deterministically shuffle question IDs per participant so every user gets
        # a unique order that stays stable across refreshes, without exposing the
        # full question bank in the initial HTML (anti-scraping).
        rng = random.Random(
            f"exam-{exam.pk}-participant-{participant.pk}-user-{request.user.pk}"
        )
        rng.shuffle(questions)

        question_ids = [
            {"id": q.pk, "order": idx}
            for idx, q in enumerate(questions, start=1)
        ]

        initial_question = None
        if questions:
            first_q = questions[0]
            q_rng = random.Random(
                f"exam-{exam.pk}-participant-{participant.pk}-user-{request.user.pk}-q-{first_q.pk}"
            )
            options = list(first_q.options.all())
            q_rng.shuffle(options)
            initial_question = {
                "id": first_q.pk,
                "text": first_q.text,
                "options": [{"id": opt.pk, "text": opt.text} for opt in options],
            }

        return render(
            request, "exam/exam_page.html", {
                "exam": exam,
                "question_ids_json": json.dumps(question_ids),
                "initial_question_json": json.dumps(initial_question),
                "saved_answers": json.dumps(saved_answers),
                "participant_id": str(participant.uuid),
                "remaining_seconds": int(remaining_seconds),
                "initial_warning_count": participant.warning_count,
            })
