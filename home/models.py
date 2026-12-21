from django.contrib.auth.models import AbstractUser, Group
from django.contrib.auth.hashers import make_password, check_password
from django.db import models
from django.db.models.signals import m2m_changed
from django.dispatch import receiver


class User(AbstractUser):

    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        TEACHER = "TEACHER", "Teacher"
        STUDENT = "STUDENT", "Student"

    class SecurityQuestion(models.TextChoices):
        PET = "PET", "What was the name of your first pet?"
        SCHOOL = "SCHOOL", "What primary school did you attend?"
        CITY = "CITY", "In what city were you born?"
        MOTHER = "MOTHER", "What is your mother's maiden name?"

    role = models.CharField(max_length=10,
                            choices=Role.choices,
                            default=Role.STUDENT)

    security_question = models.CharField(max_length=20,
                                         choices=SecurityQuestion.choices,
                                         blank=True,
                                         null=True)
    security_answer = models.CharField(max_length=255,
                                       blank=True,
                                       null=True,
                                       help_text="Stored as a secure hash.")

    # Fix reverse accessor clashes with default auth.User
    groups = models.ManyToManyField(
        'auth.Group',
        verbose_name='groups',
        blank=True,
        help_text='The groups this user belongs to.',
        related_name='custom_user_set',
        related_query_name='user',
    )
    user_permissions = models.ManyToManyField(
        'auth.Permission',
        verbose_name='user permissions',
        blank=True,
        help_text='Specific permissions for this user.',
        related_name='custom_user_set_permissions',
        related_query_name='user',
    )

    def set_security_answer(self, raw_answer: str):
        """Hashes the security answer in lowercase to ensure case-insensitive matching."""
        if raw_answer:
            self.security_answer = make_password(raw_answer.strip().lower())

    def check_security_answer(self, raw_answer: str) -> bool:
        """Verifies the input against the stored answer hash."""
        if not self.security_answer or not raw_answer:
            return False
        return check_password(raw_answer.strip().lower(), self.security_answer)

    def _has_admin_access_permission(self) -> bool:
        if not self.pk:
            return False
        return (
            self.groups.filter(
                permissions__codename="access_admin_site",
                permissions__content_type__app_label="home",
            ).exists()
            or self.user_permissions.filter(
                codename="access_admin_site",
                content_type__app_label="home",
            ).exists()
        )

    def save(self, *args, **kwargs):
        if self.is_superuser:
            self.role = self.Role.ADMIN
            self.is_staff = True
        elif self.role in [self.Role.ADMIN, self.Role.TEACHER]:
            self.is_staff = True
        else:
            self.is_staff = self._has_admin_access_permission()

        super().save(*args, **kwargs)

    class Meta(AbstractUser.Meta):
        permissions = [
            ("access_admin_site", "Can log in to the admin site"),
        ]


def _sync_staff_for_users(users_qs) -> None:
    for user in users_qs.iterator():
        desired = bool(
            user.is_superuser
            or user.role in (User.Role.ADMIN, User.Role.TEACHER)
            or user._has_admin_access_permission()
        )
        if user.is_staff != desired:
            User.objects.filter(pk=user.pk).update(is_staff=desired)


@receiver(m2m_changed, sender=User.groups.through)
@receiver(m2m_changed, sender=User.user_permissions.through)
def sync_user_staff_on_user_perm_change(sender, instance, action, **kwargs):
    if action in ("post_add", "post_remove", "post_clear") and isinstance(instance, User):
        _sync_staff_for_users(User.objects.filter(pk=instance.pk))


@receiver(m2m_changed, sender=Group.permissions.through)
def sync_group_members_staff_on_group_perm_change(sender, instance, action, **kwargs):
    if action in ("post_add", "post_remove", "post_clear") and isinstance(instance, Group):
        _sync_staff_for_users(User.objects.filter(groups=instance).distinct())


class ContactMessage(models.Model):

    class Category(models.TextChoices):
        GENERAL = "general", "General Inquiry"
        SUPPORT = "support", "Technical Support"
        EXAM = "exam", "Exam Related Issue"
        FEEDBACK = "feedback", "Feedback & Suggestions"

    class Status(models.TextChoices):
        NEW = "NEW", "New"
        IN_PROGRESS = "IN_PROGRESS", "In Progress"
        RESOLVED = "RESOLVED", "Resolved"

    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="contact_messages",
    )
    name = models.CharField(max_length=150)
    email = models.EmailField()
    category = models.CharField(
        max_length=20,
        choices=Category.choices,
        default=Category.GENERAL,
    )
    message = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.NEW,
    )
    admin_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.get_category_display()}) - {self.status}"
