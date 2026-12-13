import uuid
from typing import TYPE_CHECKING
from django.db import models
from django.contrib.auth import get_user_model

User = get_user_model()


class Exam(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4,
                            unique=True,
                            editable=False,
                            db_index=True)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    duration = models.PositiveIntegerField(help_text="Duration in minutes")
    marks_per_question = models.FloatField(default=1.0)
    negative_marks = models.FloatField(default=0.0)
    questions_to_serve = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=
        "Number of random questions to serve per attempt (leave blank for all questions).",
    )
    max_attempts = models.PositiveIntegerField(
        default=1,
        null=True,
        blank=True,
        help_text=
        "Maximum attempts allowed per student (leave blank for unlimited attempts).",
    )

    created_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="created_exams",
        limit_choices_to={'role__in': ['ADMIN', 'TEACHER']},
        null=True,
        blank=True)

    is_active = models.BooleanField(default=True)
    start_time = models.DateTimeField(null=True, blank=True)
    end_time = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    if TYPE_CHECKING:
        questions: models.Manager["Question"]
        participants: models.Manager["Participant"]

    class Meta:
        indexes = [
            models.Index(fields=["is_active", "-created_at"]),
        ]

    def __str__(self):
        return self.title

    @property
    def total_questions(self) -> int:
        if hasattr(self, "question_count"):
            return self.question_count
        return self.questions.count()

    @property
    def total_marks(self) -> float:
        return self.total_questions * self.marks_per_question


class Question(models.Model):
    exam = models.ForeignKey(Exam,
                             on_delete=models.CASCADE,
                             related_name="questions")
    text = models.TextField()
    explanation = models.TextField(
        blank=True, help_text="Explanation for the correct answer")
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    if TYPE_CHECKING:
        options: models.Manager["Option"]

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return f"Q{self.pk} - {self.text[:50]}"


class Option(models.Model):
    question = models.ForeignKey(Question,
                                 on_delete=models.CASCADE,
                                 related_name="options")
    text = models.CharField(max_length=255)
    is_correct = models.BooleanField(default=False)

    def __str__(self):
        return self.text


class Participant(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4,
                            unique=True,
                            editable=False,
                            db_index=True)
    user = models.ForeignKey(User,
                             on_delete=models.CASCADE,
                             related_name="participants")
    exam = models.ForeignKey(Exam,
                             on_delete=models.CASCADE,
                             related_name="participants")
    attempt_number = models.PositiveIntegerField(default=1)

    score = models.FloatField(default=0.0)
    total_correct = models.PositiveIntegerField(default=0)
    total_wrong = models.PositiveIntegerField(default=0)
    total_unanswered = models.PositiveIntegerField(default=0)

    started_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    is_submitted = models.BooleanField(default=False)
    warning_count = models.PositiveIntegerField(default=0)
    proctoring_log = models.JSONField(default=list, blank=True)

    if TYPE_CHECKING:
        answers: models.Manager["ParticipantAnswer"]

    class Meta:
        indexes = [
            models.Index(fields=["user", "is_submitted", "-submitted_at"]),
            models.Index(fields=["user", "exam", "is_submitted"]),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.exam.title}"

    @property
    def attempt_total_marks(self) -> float:
        q_count = self.exam.total_questions
        if self.exam.questions_to_serve and self.exam.questions_to_serve < q_count:
            q_count = self.exam.questions_to_serve
        return round(q_count * self.exam.marks_per_question, 2)

    def calculate_score(self, prefetched_answers=None, total_questions=None):
        """Calculates score, correct, wrong, and unattempted metrics upon submission."""
        correct = 0
        wrong = 0

        if prefetched_answers is not None:
            answers = prefetched_answers
        else:
            answers = list(self.answers.select_related("selected_option"))

        if total_questions is not None:
            all_questions_count = total_questions
        elif answers:
            all_questions_count = len(answers)
        else:
            all_questions_count = self.exam.questions.count()
        answered_q_ids = {
            ans.question_id
            for ans in answers if ans.selected_option_id is not None
        }

        for answer in answers:
            if answer.selected_option and answer.selected_option.is_correct:
                correct += 1
            elif answer.selected_option:
                wrong += 1

        unanswered = max(0, all_questions_count - len(answered_q_ids))

        self.total_correct = correct
        self.total_wrong = wrong
        self.total_unanswered = unanswered
        self.score = max(
            0.0,
            round((correct * self.exam.marks_per_question) -
                  (wrong * self.exam.negative_marks), 2))
        self.save(update_fields=[
            "total_correct", "total_wrong", "total_unanswered", "score"
        ])


class ParticipantAnswer(models.Model):
    question_id: int
    participant = models.ForeignKey(Participant,
                                    on_delete=models.CASCADE,
                                    related_name="answers")
    question = models.ForeignKey(Question, on_delete=models.CASCADE)
    selected_option = models.ForeignKey(Option,
                                        on_delete=models.CASCADE,
                                        null=True,
                                        blank=True)
    answered_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("participant", "question")

    @property
    def is_correct(self) -> bool:
        return bool(self.selected_option and self.selected_option.is_correct)

    def __str__(self):
        return f"{self.participant} - Q{self.question_id}"
