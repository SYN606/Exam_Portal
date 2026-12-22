import uuid
from typing import TYPE_CHECKING
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group

User = get_user_model()

MAX_QUESTION_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB
ALLOWED_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")


def validate_question_image(file_obj) -> None:
    """Validate question image extension, size, and magic bytes (blocks SVG/XSS)."""
    if not file_obj:
        return
    name = (getattr(file_obj, "name", "") or "").lower()
    if not name.endswith(ALLOWED_IMAGE_EXTENSIONS):
        raise ValidationError(
            "Only PNG, JPG, JPEG, and WEBP images are allowed.")
    if getattr(file_obj, "size", 0) > MAX_QUESTION_IMAGE_BYTES:
        raise ValidationError("Question image must be 2 MB or smaller.")
    try:
        pos = file_obj.tell()
        header = file_obj.read(16)
        file_obj.seek(pos)
    except Exception:
        return
    is_png = header.startswith(b"\x89PNG\r\n\x1a\n")
    is_jpeg = header.startswith(b"\xff\xd8\xff")
    is_webp = header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    if header and not (is_png or is_jpeg or is_webp):
        raise ValidationError(
            "Invalid image file header. Please upload a valid PNG, JPG, or WEBP image."
        )


class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=120, unique=True)
    description = models.TextField(blank=True)

    class Meta:
        verbose_name_plural = "Categories"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Exam(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4,
                            unique=True,
                            editable=False,
                            db_index=True)
    title = models.CharField(max_length=200)
    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exams",
    )
    description = models.TextField(blank=True)
    duration = models.PositiveIntegerField(help_text="Duration in minutes")
    marks_per_question = models.FloatField(default=1.0)
    negative_marks = models.FloatField(default=0.0)
    pass_percentage = models.FloatField(
        null=True,
        blank=True,
        help_text=
        "Minimum percentage (0-100) required to pass (leave blank for no pass/fail grade).",
    )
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
    access_code = models.CharField(
        max_length=50,
        blank=True,
        help_text="Optional PIN/access code required to start this exam.",
    )
    proctoring_enabled = models.BooleanField(
        default=True,
        help_text=
        "Enforce fullscreen mode, anti-copy, and tab-switch warnings.",
    )
    max_warnings = models.PositiveIntegerField(
        default=3,
        help_text="Number of proctoring warnings before automatic submission.",
    )
    show_leaderboard = models.BooleanField(
        default=False,
        help_text="Show top performers leaderboard on the exam result page.",
    )

    created_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="created_exams",
        limit_choices_to={'role__in': ['ADMIN', 'TEACHER']},
        null=True,
        blank=True)
    shared_with = models.ManyToManyField(
        Group,
        blank=True,
        related_name="shared_exams",
        help_text="Groups (e.g. Teacher) whose members can also view and manage this exam, its questions, and its participants.",
    )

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

    class QuestionType(models.TextChoices):
        MCQ = "MCQ", "Multiple Choice"
        TRUE_FALSE = "TRUE_FALSE", "True / False"
        DESCRIPTIVE = "DESCRIPTIVE", "Descriptive / Written"

    class Difficulty(models.TextChoices):
        EASY = "EASY", "Easy"
        MEDIUM = "MEDIUM", "Medium"
        HARD = "HARD", "Hard"

    exam = models.ForeignKey(Exam,
                             on_delete=models.CASCADE,
                             related_name="questions")
    question_type = models.CharField(
        max_length=20,
        choices=QuestionType.choices,
        default=QuestionType.MCQ,
        db_index=True,
    )
    text = models.TextField()
    image = models.FileField(
        upload_to="question_images/",
        null=True,
        blank=True,
        validators=[validate_question_image],
        help_text="Optional PNG/JPG/WEBP diagram or screenshot (max 2 MB).",
    )
    difficulty = models.CharField(
        max_length=10,
        choices=Difficulty.choices,
        default=Difficulty.MEDIUM,
    )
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
    passed = models.BooleanField(null=True, blank=True)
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

    @property
    def pending_descriptive_count(self) -> int:
        texts = self.answers.filter(
            question__question_type=Question.QuestionType.DESCRIPTIVE,
            marks_awarded__isnull=True,
        ).values_list("text_answer", flat=True)
        return sum(1 for t in texts if (t or "").strip())

    def calculate_score(self, prefetched_answers=None, total_questions=None):
        """Calculates score, correct, wrong, and unattempted metrics upon submission."""
        correct = 0
        wrong = 0
        descriptive_marks = 0.0

        if prefetched_answers is not None:
            answers = prefetched_answers
        else:
            answers = list(
                self.answers.select_related("question", "selected_option"))

        if total_questions is not None:
            all_questions_count = total_questions
        elif answers:
            all_questions_count = len(answers)
        else:
            all_questions_count = self.exam.questions.count()

        answered_q_ids = set()
        objective_correct = 0
        objective_wrong = 0

        for answer in answers:
            q_type = getattr(answer.question, "question_type",
                             Question.QuestionType.MCQ)
            if q_type == Question.QuestionType.DESCRIPTIVE:
                has_text = bool((answer.text_answer or "").strip())
                if has_text:
                    answered_q_ids.add(answer.question_id)
                if answer.marks_awarded is not None:
                    descriptive_marks += max(0.0, float(answer.marks_awarded))
                    if answer.marks_awarded > 0:
                        correct += 1
                    elif has_text:
                        wrong += 1
            else:
                if answer.selected_option_id is not None:
                    answered_q_ids.add(answer.question_id)
                if answer.selected_option and answer.selected_option.is_correct:
                    objective_correct += 1
                    correct += 1
                elif answer.selected_option:
                    objective_wrong += 1
                    wrong += 1

        unanswered = max(0, all_questions_count - len(answered_q_ids))

        self.total_correct = correct
        self.total_wrong = wrong
        self.total_unanswered = unanswered
        objective_score = (objective_correct * self.exam.marks_per_question
                           ) - (objective_wrong * self.exam.negative_marks)
        self.score = max(0.0, round(objective_score + descriptive_marks, 2))
        total_possible = round(
            all_questions_count * self.exam.marks_per_question, 2)
        if self.exam.pass_percentage is not None and total_possible > 0:
            pct = max(0.0, min(100.0, (self.score / total_possible) * 100))
            self.passed = pct >= self.exam.pass_percentage
        else:
            self.passed = None
        self.save(update_fields=[
            "total_correct", "total_wrong", "total_unanswered", "score",
            "passed"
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
    text_answer = models.TextField(blank=True, default="")
    marks_awarded = models.FloatField(
        null=True,
        blank=True,
        help_text="Manual grade awarded for descriptive answers.",
    )
    grader_feedback = models.TextField(blank=True, default="")
    time_spent_seconds = models.PositiveIntegerField(default=0)
    answered_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("participant", "question")

    @property
    def is_answered(self) -> bool:
        if getattr(self.question, "question_type", Question.QuestionType.MCQ
                   ) == Question.QuestionType.DESCRIPTIVE:
            return bool((self.text_answer or "").strip())
        return self.selected_option_id is not None

    @property
    def is_correct(self) -> bool:
        if getattr(self.question, "question_type", Question.QuestionType.MCQ
                   ) == Question.QuestionType.DESCRIPTIVE:
            return bool(self.marks_awarded is not None
                        and self.marks_awarded > 0)
        return bool(self.selected_option and self.selected_option.is_correct)

    def __str__(self):
        return f"{self.participant} - Q{self.question_id}"


class AdminAuditLog(models.Model):
    actor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="admin_audit_logs",
    )
    action = models.CharField(max_length=100, db_index=True)
    target_model = models.CharField(max_length=100, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    details = models.TextField(blank=True)
    ip_address = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        actor_name = self.actor.username if self.actor else "System"
        return f"{actor_name}: {self.action} ({self.created_at:%Y-%m-%d %H:%M})"

    @classmethod
    def record(
        cls,
        action: str,
        actor=None,
        target_model: str = "",
        target_id: str = "",
        details: str = "",
        ip_address: str = "",
    ) -> None:
        """Safely persist an audit trail entry without raising on transient DB errors."""
        try:
            cls.objects.create(
                actor=actor if getattr(actor, "is_authenticated", False) else None,
                action=action[:100],
                target_model=target_model[:100],
                target_id=str(target_id)[:64],
                details=details,
                ip_address=ip_address[:64],
            )
        except Exception:
            pass


@receiver(post_delete, sender=Question)
def delete_question_image_file(sender, instance: Question, **kwargs) -> None:
    """Remove uploaded question diagram from storage when a Question (or its Exam) is deleted."""
    if instance.image:
        instance.image.delete(save=False)
