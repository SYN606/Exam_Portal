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
        exam = get_object_or_404(Exam, uuid=exam_uuid)
        if not exam.is_active:
            messages.warning(request,
                             f'"{exam.title}" is currently unavailable.')
            return redirect("exam:exam_list")
        now = timezone.now()

        if exam.start_time and now < exam.start_time:
            return render(request, "exam/not_started.html", {"exam": exam})

        if exam.end_time and now > exam.end_time:
            return render(request, "exam/ended.html", {"exam": exam})

        # Resume any in-progress attempt first
        participant = (Participant.objects.filter(
            user=request.user, exam=exam,
            is_submitted=False).order_by("-attempt_number").first())
        created = False

        if participant is None:
            submitted_count = Participant.objects.filter(
                user=request.user, exam=exam, is_submitted=True).count()

            if exam.max_attempts is not None and submitted_count >= exam.max_attempts:
                return render(
                    request,
                    "exam/already_submitted.html",
                    {
                        "exam": exam,
                        "attempts_used": submitted_count,
                        "max_attempts": exam.max_attempts,
                    },
                )

            participant = Participant.objects.create(
                user=request.user,
                exam=exam,
                attempt_number=submitted_count + 1,
            )
            created = True

        if created or not participant.started_at:
            participant.started_at = timezone.now()
            participant.save(update_fields=["started_at"])

        all_questions = list(
            Question.objects.filter(exam=exam).prefetch_related("options"))

        # Deterministically shuffle question IDs per participant
        rng = random.Random(
            f"exam-{exam.pk}-participant-{participant.pk}-user-{request.user.pk}"
        )

        existing_q_ids = list(
            ParticipantAnswer.objects.filter(
                participant=participant).values_list("question_id", flat=True))

        if created or not existing_q_ids:
            rng.shuffle(all_questions)
            if exam.questions_to_serve and exam.questions_to_serve > 0:
                questions = all_questions[:exam.questions_to_serve]
            else:
                questions = all_questions

            ParticipantAnswer.objects.bulk_create(
                [
                    ParticipantAnswer(participant=participant, question=q)
                    for q in questions
                ],
                ignore_conflicts=True,
            )
        else:
            existing_set = set(existing_q_ids)
            questions = [q for q in all_questions if q.pk in existing_set]
            rng.shuffle(questions)

        elapsed = (timezone.now() - participant.started_at).total_seconds()
        remaining_seconds = max(0, exam.duration * 60 - int(elapsed))

        if remaining_seconds <= 0:
            participant.is_submitted = True
            participant.submitted_at = timezone.now()
            participant.save(update_fields=["is_submitted", "submitted_at"])
            participant.calculate_score()

            messages.error(request,
                           "Time is up! Your exam has been submitted.")
            return redirect("exam:result_page",
                            participant_uuid=participant.uuid)

        saved_answers = dict(
            ParticipantAnswer.objects.filter(
                participant=participant,
                selected_option__isnull=False).values_list(
                    "question_id", "selected_option_id"))

        question_ids = [{
            "id": q.pk,
            "order": idx
        } for idx, q in enumerate(questions, start=1)]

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
                "options": [{
                    "id": opt.pk,
                    "text": opt.text
                } for opt in options],
            }

        return render(
            request,
            "exam/exam_page.html",
            {
                "exam": exam,
                "question_ids_json": json.dumps(question_ids),
                "initial_question_json": json.dumps(initial_question),
                "saved_answers": json.dumps(saved_answers),
                "participant_id": str(participant.uuid),
                "remaining_seconds": int(remaining_seconds),
                "initial_warning_count": participant.warning_count,
            },
        )
