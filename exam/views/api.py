from datetime import timedelta
import json
import logging
import random
from django.core.exceptions import ValidationError

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_protect

from ..models import Option, Participant, ParticipantAnswer, Question

logger = logging.getLogger(__name__)
MAX_PROCTORING_WARNINGS = 3
SUBMISSION_GRACE_SECONDS = 15


def _validate_active_session(participant: Participant,
                             now,
                             grace_seconds: int = 0) -> tuple[str | None, bool]:
    """Return (error_message, time_expired) for an active exam session."""
    if participant.is_submitted:
        return "Exam already submitted", False
    exam = participant.exam
    if not exam.is_active:
        return "Exam is no longer active", False
    if exam.end_time and now > exam.end_time + timedelta(seconds=grace_seconds):
        return "Time expired", True
    elapsed = (now - participant.started_at).total_seconds()
    if elapsed > exam.duration * 60 + grace_seconds:
        return "Time expired", True
    return None, False


@method_decorator(csrf_protect, name="dispatch")
class SaveAnswerView(LoginRequiredMixin, View):
    """AJAX endpoint to auto-save single question answers as the student progresses."""

    def post(self, request: HttpRequest) -> JsonResponse:
        try:
            data = json.loads(request.body)
            participant = Participant.objects.select_related("exam").get(
                uuid=data.get("participant_id"), user=request.user)

            now = timezone.now()
            err, _ = _validate_active_session(participant, now)
            if err:
                payload: dict[str, object] = {"error": err}
                if not participant.exam.is_active:
                    payload["exam_inactive"] = True
                    payload["redirect_url"] = "/exam/"
                return JsonResponse(payload, status=400)

            exam = participant.exam

            question = Question.objects.get(id=data.get("question_id"),
                                            exam=exam)
            max_secs = exam.duration * 60
            try:
                delta = max(
                    0, min(int(data.get("time_spent_delta", 0) or 0),
                           max_secs))
            except (ValueError, TypeError):
                delta = 0

            if question.question_type == Question.QuestionType.DESCRIPTIVE:
                raw_text = data.get("text_answer")
                if raw_text is not None and not isinstance(raw_text, str):
                    return JsonResponse({"error": "Invalid text answer"},
                                        status=400)
                text_val = raw_text[:20000] if raw_text is not None else ""
                answer_obj, _ = ParticipantAnswer.objects.get_or_create(
                    participant=participant, question=question)
                answer_obj.selected_option = None
                answer_obj.text_answer = text_val
                if delta > 0:
                    answer_obj.time_spent_seconds = min(
                        max_secs, (answer_obj.time_spent_seconds or 0) + delta)
                answer_obj.save(update_fields=[
                    "selected_option", "text_answer", "time_spent_seconds",
                    "answered_at"
                ])
                return JsonResponse(
                    {"message": "saved" if text_val.strip() else "cleared"})

            selected_opt_id = data.get("selected_option")
            if selected_opt_id in (None, ""):
                answer_obj, _ = ParticipantAnswer.objects.get_or_create(
                    participant=participant, question=question)
                answer_obj.selected_option = None
                if delta > 0:
                    answer_obj.time_spent_seconds = min(
                        max_secs, (answer_obj.time_spent_seconds or 0) + delta)
                answer_obj.save(update_fields=[
                    "selected_option", "time_spent_seconds", "answered_at"
                ])
                return JsonResponse({"message": "cleared"})

            option = Option.objects.get(id=selected_opt_id, question=question)

            answer_obj, _ = ParticipantAnswer.objects.get_or_create(
                participant=participant, question=question)

            answer_obj.selected_option = option
            if delta > 0:
                answer_obj.time_spent_seconds = min(
                    max_secs, (answer_obj.time_spent_seconds or 0) + delta)
            answer_obj.save(update_fields=[
                "selected_option", "time_spent_seconds", "answered_at"
            ])
            return JsonResponse({"message": "saved"})

        except (
                json.JSONDecodeError,
                Participant.DoesNotExist,
                Question.DoesNotExist,
                Option.DoesNotExist,
                ValidationError,
                ValueError,
                TypeError,
        ):
            return JsonResponse({"error": "Invalid request"}, status=400)
        except Exception:
            logger.exception("Unexpected error in SaveAnswerView")
            return JsonResponse({"error": "Something went wrong"}, status=400)


@method_decorator(csrf_protect, name="dispatch")
class SubmitExamView(LoginRequiredMixin, View):
    """AJAX endpoint to evaluate and finalize full exam submissions."""

    @transaction.atomic
    def post(self, request: HttpRequest) -> JsonResponse:
        try:
            data = json.loads(request.body)
            participant = (Participant.objects.select_for_update(
            ).select_related("exam").get(uuid=data.get("participant_id"),
                                         user=request.user))

            if participant.is_submitted:
                return JsonResponse({"error": "Already submitted"}, status=400)

            now = timezone.now()
            err, is_expired = _validate_active_session(
                participant, now, grace_seconds=SUBMISSION_GRACE_SECONDS)
            if err and err != "Exam is no longer active":
                if is_expired:
                    participant.is_submitted = True
                    participant.submitted_at = now
                    participant.save(
                        update_fields=["is_submitted", "submitted_at"])
                    participant.calculate_score()

                    return JsonResponse(
                        {
                            "error": "Time expired",
                            "redirect_url":
                            f"/exam/result/{participant.uuid}/",
                        },
                        status=400,
                    )
                return JsonResponse({"error": err}, status=400)

            answers = data.get("answers", {})
            if not isinstance(answers, dict):
                answers = {}
            text_answers = data.get("text_answers", {})
            if not isinstance(text_answers, dict):
                text_answers = {}
            answer_qs = list(
                ParticipantAnswer.objects.select_for_update().filter(
                    participant=participant).select_related(
                        "question", "selected_option"))

            option_ids = []
            for ans in answer_qs:
                opt_id = answers.get(str(ans.question_id))
                if opt_id:
                    try:
                        option_ids.append(int(opt_id))
                    except (ValueError, TypeError):
                        pass

            options_map = {
                opt.id: opt
                for opt in Option.objects.filter(
                    id__in=option_ids, question__exam=participant.exam)
            }

            attempted = 0
            to_update = []
            text_to_update = []
            for ans in answer_qs:
                if ans.question.question_type == Question.QuestionType.DESCRIPTIVE:
                    qid_str = str(ans.question_id)
                    if qid_str in text_answers:
                        raw_new = text_answers.get(qid_str)
                        new_text = raw_new[:20000] if isinstance(raw_new,
                                                                 str) else ""
                        if ans.text_answer != new_text:
                            ans.text_answer = new_text
                            text_to_update.append(ans)
                    if (ans.text_answer or "").strip():
                        attempted += 1
                    continue

                selected_option_id = answers.get(str(ans.question_id))
                if selected_option_id in (None, ""):
                    if ans.selected_option_id is not None:
                        ans.selected_option = None
                        to_update.append(ans)
                    continue

                try:
                    opt_id_int = int(selected_option_id)
                except (ValueError, TypeError):
                    if ans.selected_option_id is not None:
                        attempted += 1
                    continue

                opt = options_map.get(opt_id_int)
                if opt and opt.question_id == ans.question_id:
                    attempted += 1
                    if ans.selected_option_id != opt.id:
                        ans.selected_option = opt
                        to_update.append(ans)
                elif ans.selected_option_id is not None:
                    attempted += 1

            if to_update:
                ParticipantAnswer.objects.bulk_update(to_update,
                                                      ["selected_option"])
            if text_to_update:
                ParticipantAnswer.objects.bulk_update(text_to_update,
                                                      ["text_answer"])

            final_qid = data.get("final_question_id")
            if final_qid:
                try:
                    max_secs = participant.exam.duration * 60
                    final_delta = max(
                        0,
                        min(int(data.get("time_spent_delta", 0) or 0),
                            max_secs))
                    if final_delta > 0:
                        for ans in answer_qs:
                            if ans.question_id == int(final_qid):
                                ans.time_spent_seconds = min(
                                    max_secs, (ans.time_spent_seconds or 0) +
                                    final_delta)
                                ans.save(update_fields=["time_spent_seconds"])
                                break
                except (ValueError, TypeError):
                    pass

            participant.is_submitted = True
            participant.submitted_at = now
            participant.save(update_fields=["is_submitted", "submitted_at"])

            participant.calculate_score(
                prefetched_answers=answer_qs,
                total_questions=len(answer_qs),
            )

            reason = data.get("reason")
            logger.info(
                "Exam submitted: user=%s exam_id=%s participant_id=%s score=%s reason=%s",
                request.user.username,
                participant.exam_id,
                participant.pk,
                participant.score,
                reason or "normal",
            )
            if reason:
                messages.warning(request, reason)
            else:
                messages.success(request, "Exam submitted successfully!")

            return JsonResponse({
                "message": "submitted",
                "score": participant.score,
                "attempted": attempted,
                "total": len(answer_qs),
            })

        except (json.JSONDecodeError, Participant.DoesNotExist,
                ValidationError, ValueError, TypeError):
            return JsonResponse({"error": "Invalid submission request"},
                                status=400)
        except Exception:
            logger.exception("Unexpected error in SubmitExamView")
            return JsonResponse(
                {"error": "Submission failed. Please try again."}, status=400)


@method_decorator(csrf_protect, name="dispatch")
class RecordWarningView(LoginRequiredMixin, View):
    """AJAX endpoint to persist proctoring warnings and auto-submit on threshold."""

    @transaction.atomic
    def post(self, request: HttpRequest) -> JsonResponse:
        try:
            data = json.loads(request.body)
            participant = (Participant.objects.select_for_update(
            ).select_related("exam").get(uuid=data.get("participant_id"),
                                         user=request.user))

            if participant.is_submitted:
                return JsonResponse({
                    "warning_count":
                    participant.warning_count,
                    "auto_submitted":
                    True,
                    "redirect_url":
                    f"/exam/result/{participant.uuid}/",
                })

            if not participant.exam.proctoring_enabled:
                return JsonResponse({
                    "warning_count": participant.warning_count,
                    "auto_submitted": False,
                })

            reason = str(
                data.get("reason") or "Suspicious activity detected.")[:200]
            immediate = bool(data.get("immediate", False))
            now = timezone.now()

            log = list(participant.proctoring_log or [])
            log.append({"reason": reason, "timestamp": now.isoformat()})
            participant.proctoring_log = log
            participant.warning_count += 1

            logger.warning(
                "Proctoring warning #%s for user=%s exam_id=%s reason=%s",
                participant.warning_count,
                request.user.username,
                participant.exam_id,
                reason,
            )

            if not participant.exam.proctoring_enabled:
                return JsonResponse({
                    "warning_count": participant.warning_count,
                    "auto_submitted": False,
                })

            max_warnings = max(
                1, participant.exam.max_warnings or MAX_PROCTORING_WARNINGS)
            if immediate or participant.warning_count >= max_warnings:
                participant.is_submitted = True
                participant.submitted_at = now
                participant.save(update_fields=[
                    "warning_count",
                    "proctoring_log",
                    "is_submitted",
                    "submitted_at",
                ])
                participant.calculate_score()
                messages.warning(request, f"Auto-submitted: {reason}")
                return JsonResponse({
                    "warning_count":
                    participant.warning_count,
                    "auto_submitted":
                    True,
                    "redirect_url":
                    f"/exam/result/{participant.uuid}/",
                })

            participant.save(update_fields=["warning_count", "proctoring_log"])
            return JsonResponse({
                "warning_count": participant.warning_count,
                "auto_submitted": False,
            })

        except (json.JSONDecodeError, Participant.DoesNotExist,
                ValidationError, ValueError, TypeError):
            return JsonResponse({"error": "Invalid warning request"},
                                status=400)
        except Exception:
            logger.exception("Unexpected error in RecordWarningView")
            return JsonResponse({"error": "Could not record warning"},
                                status=400)


@method_decorator(csrf_protect, name="dispatch")
class GetQuestionView(LoginRequiredMixin, View):
    """AJAX endpoint for on-demand single-question delivery (anti-scraping)."""

    def post(self, request: HttpRequest) -> JsonResponse:
        try:
            data = json.loads(request.body)
            participant = Participant.objects.select_related("exam").get(
                uuid=data.get("participant_id"), user=request.user)

            now = timezone.now()
            err, _ = _validate_active_session(participant, now)
            if err:
                payload: dict[str, object] = {"error": err}
                if not participant.exam.is_active:
                    payload["exam_inactive"] = True
                    payload["redirect_url"] = "/exam/"
                return JsonResponse(payload, status=400)

            exam = participant.exam

            question = Question.objects.prefetch_related("options").get(
                id=data.get("question_id"), exam=exam)

            if question.question_type == Question.QuestionType.DESCRIPTIVE:
                options = []
            elif question.question_type == Question.QuestionType.TRUE_FALSE:
                options = sorted(
                    question.options.all(),
                    key=lambda o:
                    (0 if o.text.strip().lower() == "true" else 1, o.pk),
                )
            else:
                rng = random.Random(
                    f"exam-{exam.pk}-participant-{participant.pk}-user-{request.user.pk}-q-{question.pk}"
                )
                options = list(question.options.all())
                rng.shuffle(options)

            return JsonResponse({
                "id":
                question.pk,
                "question_type":
                question.question_type,
                "question_type_label":
                question.get_question_type_display(),
                "text":
                question.text,
                "difficulty":
                question.get_difficulty_display(),
                "image_url":
                question.image.url if question.image else None,
                "options": [{
                    "id": opt.pk,
                    "text": opt.text
                } for opt in options],
            })

        except (
                json.JSONDecodeError,
                Participant.DoesNotExist,
                Question.DoesNotExist,
                ValidationError,
                ValueError,
                TypeError,
        ):
            return JsonResponse({"error": "Invalid question request"},
                                status=400)
        except Exception:
            logger.exception("Unexpected error in GetQuestionView")
            return JsonResponse({"error": "Could not load question"},
                                status=400)


@method_decorator(csrf_protect, name="dispatch")
class LeaveExamView(LoginRequiredMixin, View):
    """AJAX endpoint when a student leaves mid-exam, expiring the session permanently."""

    @transaction.atomic
    def post(self, request: HttpRequest) -> JsonResponse:
        try:
            data = json.loads(request.body)
            participant = (Participant.objects.select_for_update(
            ).select_related("exam").get(uuid=data.get("participant_id"),
                                         user=request.user))

            if participant.is_submitted:
                return JsonResponse({
                    "message":
                    "already_submitted",
                    "redirect_url":
                    f"/exam/result/{participant.uuid}/",
                })

            now = timezone.now()
            log = list(participant.proctoring_log or [])
            log.append({
                "reason":
                "Student chose to leave exam mid-session (session expired).",
                "timestamp": now.isoformat(),
            })

            participant.proctoring_log = log
            participant.is_submitted = True
            participant.submitted_at = now
            participant.save(update_fields=[
                "proctoring_log", "is_submitted", "submitted_at"
            ])
            participant.calculate_score()

            logger.warning(
                "Student left exam mid-session: user=%s exam_id=%s participant_uuid=%s",
                request.user.username,
                participant.exam_id,
                participant.uuid,
            )
            messages.warning(
                request,
                "You left the exam mid-session. Your exam session has expired and saved answers were submitted.",
            )
            return JsonResponse({
                "message":
                "left",
                "redirect_url":
                f"/exam/result/{participant.uuid}/",
            })

        except (json.JSONDecodeError, Participant.DoesNotExist,
                ValidationError, ValueError, TypeError):
            return JsonResponse({"error": "Invalid leave request"}, status=400)
        except Exception:
            logger.exception("Unexpected error in LeaveExamView")
            return JsonResponse({"error": "Could not expire exam session"},
                                status=400)
