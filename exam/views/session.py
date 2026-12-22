import json
import random
import secrets
from uuid import UUID

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from home.utils import get_client_ip, is_rate_limited, record_rate_limit_hit
from ..models import Exam, Participant, ParticipantAnswer, Question


class StartExamView(LoginRequiredMixin, View):
    """Initializes exam sessions and renders the active exam page."""

    login_url = "home:login"

    def _check_access_code(self, request: HttpRequest, exam: Exam) -> bool:
        if not exam.access_code:
            return True
        session_key = f"exam_unlocked_{exam.uuid}"
        return secrets.compare_digest(
            str(request.session.get(session_key, "")),
            exam.access_code,
        )

    def post(self, request: HttpRequest, exam_uuid: UUID) -> HttpResponse:
        exam = get_object_or_404(Exam, uuid=exam_uuid)
        if not exam.is_active:
            messages.warning(request,
                             f'"{exam.title}" is currently unavailable.')
            return redirect("exam:exam_list")

        client_ip = get_client_ip(request)
        rate_key = f"exam_pin:{client_ip}:{exam.uuid}"
        if is_rate_limited(rate_key, limit=5, timeout=300):
            messages.error(
                request,
                "Too many incorrect access code attempts. Please try again later."
            )
            return render(request, "exam/access_code.html", {"exam": exam})

        entered = request.POST.get("access_code", "").strip()
        if exam.access_code and secrets.compare_digest(entered,
                                                       exam.access_code):
            request.session[f"exam_unlocked_{exam.uuid}"] = exam.access_code
            return redirect("exam:start_exam", exam_uuid=exam.uuid)

        record_rate_limit_hit(rate_key, timeout=300)
        messages.error(request, "Invalid exam access code.")
        return render(request, "exam/access_code.html", {"exam": exam})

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

        if not Question.objects.filter(exam=exam).exists():
            messages.warning(
                request,
                f'"{exam.title}" has no questions yet. Please check back later.',
            )
            return redirect("exam:exam_list")

        created = False
        with transaction.atomic():
            # Serialize concurrent StartExam requests per user to prevent max_attempts race
            get_user_model().objects.select_for_update().filter(
                pk=request.user.pk).exists()
            participant = (Participant.objects.filter(
                user=request.user, exam=exam,
                is_submitted=False).order_by("-attempt_number").first())
            if participant is None and not self._check_access_code(request, exam):
                return render(request, "exam/access_code.html", {"exam": exam})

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

        # Deterministically shuffle all_questions per participant so resume order stays identical
        rng = random.Random(
            f"exam-{exam.pk}-participant-{participant.pk}-user-{request.user.pk}"
        )
        rng.shuffle(all_questions)

        existing_q_ids = list(
            ParticipantAnswer.objects.filter(
                participant=participant).values_list("question_id", flat=True))

        if created or not existing_q_ids:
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

        now = timezone.now()
        elapsed = (now - participant.started_at).total_seconds()
        remaining_seconds = max(0, exam.duration * 60 - int(elapsed))
        if exam.end_time:
            end_remaining = max(0, int((exam.end_time - now).total_seconds()))
            remaining_seconds = min(remaining_seconds, end_remaining)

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

        saved_text_answers = {
            qid: txt
            for qid, txt in ParticipantAnswer.objects.filter(
                participant=participant).exclude(
                    text_answer="").values_list("question_id", "text_answer")
        }

        question_ids = [{
            "id": q.pk,
            "order": idx
        } for idx, q in enumerate(questions, start=1)]

        initial_question = None
        if questions:
            first_q = questions[0]
            if first_q.question_type == Question.QuestionType.DESCRIPTIVE:
                options = []
            elif first_q.question_type == Question.QuestionType.TRUE_FALSE:
                options = sorted(
                    first_q.options.all(),
                    key=lambda o:
                    (0 if o.text.strip().lower() == "true" else 1, o.pk),
                )
            else:
                q_rng = random.Random(
                    f"exam-{exam.pk}-participant-{participant.pk}-user-{request.user.pk}-q-{first_q.pk}"
                )
                options = list(first_q.options.all())
                q_rng.shuffle(options)
            initial_question = {
                "id": first_q.pk,
                "question_type": first_q.question_type,
                "question_type_label": first_q.get_question_type_display(),
                "text": first_q.text,
                "difficulty": first_q.get_difficulty_display(),
                "image_url": first_q.image.url if first_q.image else None,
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
                "saved_text_answers": json.dumps(saved_text_answers),
                "participant_id": str(participant.uuid),
                "remaining_seconds": int(remaining_seconds),
                "initial_warning_count": participant.warning_count,
                "proctoring_enabled": exam.proctoring_enabled,
                "max_warnings": max(1, exam.max_warnings),
            },
        )
