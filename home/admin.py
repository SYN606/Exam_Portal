from collections import defaultdict
from django import forms
from django.contrib import admin, messages
from django.contrib.auth.admin import GroupAdmin as BaseGroupAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group, Permission
from django.db import transaction
from django.db.models import Avg, Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from unfold.admin import ModelAdmin
from unfold.decorators import display
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm

from exam.models import AdminAuditLog, Exam, Participant, Question
from .models import ContactMessage, User

admin.site.unregister(Group)


class GroupedPermissionsWidget(forms.CheckboxSelectMultiple):
    """Render permissions grouped by app and model in a searchable card grid."""

    def render(self, name, value, attrs=None, renderer=None):
        selected_ids = {str(v) for v in (value or [])}
        grouped = defaultdict(list)
        ct_map = {}
        all_perms = Permission.objects.select_related("content_type").order_by(
            "content_type__app_label",
            "content_type__model",
            "codename",
        )
        admin_access_perm = None
        for perm in all_perms:
            app_label = perm.content_type.app_label
            model_name = perm.content_type.model
            if app_label == "home" and perm.codename == "access_admin_site":
                admin_access_perm = {
                    "id": str(perm.pk),
                    "codename": perm.codename,
                    "label": perm.name,
                }
                continue
            ct_map[(app_label, model_name)] = perm.content_type
            grouped[(app_label, model_name)].append({
                "id": str(perm.pk),
                "codename": perm.codename,
                "label": perm.name,
            })

        app_priority = {"exam": 0, "home": 1, "auth": 2}
        permission_groups = []
        total_permissions = 1 if admin_access_perm else 0
        sorted_items = sorted(
            grouped.items(),
            key=lambda kv: (app_priority.get(kv[0][0], 9), kv[0][0], kv[0][1]),
        )
        for (app_label, model_name), perms in sorted_items:
            total_permissions += len(perms)
            app_display = app_label.replace("_", " ").title()
            model_cls = ct_map[(app_label, model_name)].model_class()
            model_display = (
                str(model_cls._meta.verbose_name_plural).title()
                if model_cls is not None
                else model_name.replace("_", " ").title()
            )
            search_text = " ".join([app_display, model_display] + [p["label"] for p in perms])
            permission_groups.append({
                "key": f"{app_label}_{model_name}",
                "app_label": app_display,
                "model_label": model_display,
                "permissions": perms,
                "search_text": search_text,
            })

        html = render_to_string(
            "admin/widgets/grouped_permissions.html",
            {
                "widget_name": name,
                "selected_ids": selected_ids,
                "admin_access_perm": admin_access_perm,
                "permission_groups": permission_groups,
                "total_permissions": total_permissions,
            },
        )
        return mark_safe(html)


class GroupAdminForm(forms.ModelForm):
    permissions = forms.ModelMultipleChoiceField(
        queryset=Permission.objects.all(),
        required=False,
        widget=GroupedPermissionsWidget,
    )

    class Meta:
        model = Group
        fields = ("name", "permissions")


@admin.register(Group)
class GroupAdmin(BaseGroupAdmin, ModelAdmin):
    form = GroupAdminForm
    list_display = ("name", "permission_count", "user_count")
    search_fields = ("name",)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            perm_count=Count("permissions", distinct=True),
            member_count=Count("user", distinct=True),
        )

    @admin.display(description=_("Permissions"), ordering="perm_count")
    def permission_count(self, obj: Group) -> int:
        if hasattr(obj, "perm_count"):
            return obj.perm_count
        return obj.permissions.count()

    @admin.display(description=_("Members"), ordering="member_count")
    def user_count(self, obj: Group) -> int:
        if hasattr(obj, "member_count"):
            return obj.member_count
        return User.objects.filter(groups=obj).count()


class AuthMethodFilter(admin.SimpleListFilter):
    """Filter users by authentication method (Google OAuth vs password)."""

    title = _("Sign-In Method")
    parameter_name = "auth_method"

    def lookups(self, request, model_admin):
        return (
            ("google", _("Google OAuth")),
            ("password", _("Password")),
        )

    def queryset(self, request, queryset):
        if self.value() == "google":
            return queryset.filter(password__startswith="!")
        if self.value() == "password":
            return queryset.exclude(password__startswith="!")
        return queryset


@admin.register(User)
class UserAdmin(BaseUserAdmin, ModelAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm

    list_display = (
        'username',
        'email',
        'role_badge',
        'auth_method_badge',
        'exam_stats_display',
        'dashboard_link',
        'is_staff',
        'is_active',
        'date_joined',
    )
    list_filter = ('role', AuthMethodFilter, 'is_staff', 'is_superuser', 'is_active', 'groups')
    list_filter_submit = True
    search_fields = ('username', 'email', 'first_name', 'last_name')
    ordering = ('-date_joined', )
    actions = ['clear_security_recovery']

    readonly_fields = ('security_answer', )

    def get_readonly_fields(self, request, obj=None):
        ro = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            ro.extend(['is_superuser', 'is_staff', 'role', 'groups', 'user_permissions'])
        return tuple(dict.fromkeys(ro))

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.is_superuser and not request.user.is_superuser:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.is_superuser and not request.user.is_superuser:
            return False
        return super().has_delete_permission(request, obj)

    def delete_queryset(self, request, queryset):
        if request.POST.get("delete_exams_mode") != "delete_all":
            Exam.objects.filter(created_by__in=queryset).update(created_by=None)
        super().delete_queryset(request, queryset)

    def delete_view(self, request, object_id, extra_context=None):
        obj = get_object_or_404(User, pk=object_id)
        if not self.has_delete_permission(request, obj):
            return super().delete_view(request, object_id, extra_context=extra_context)

        created_exams_qs = Exam.objects.filter(created_by=obj)
        created_exams_count = created_exams_qs.count()
        if created_exams_count == 0:
            return super().delete_view(request, object_id, extra_context=extra_context)

        created_questions_count = Question.objects.filter(exam__in=created_exams_qs).count()
        created_participants_count = Participant.objects.filter(exam__in=created_exams_qs).count()

        if request.method == "POST":
            mode = request.POST.get("delete_exams_mode", "keep")
            if mode not in ("keep", "delete_all"):
                mode = "keep"

            username = obj.username
            user_pk = obj.pk
            with transaction.atomic():
                if mode == "keep":
                    created_exams_qs.update(created_by=None)
                obj.delete()

            AdminAuditLog.record(
                action="admin.user_deleted",
                actor=request.user,
                target_model="User",
                target_id=str(user_pk),
                details=f"Deleted user '{username}' (exams_mode={mode}, exams={created_exams_count})",
            )
            if mode == "keep":
                self.message_user(
                    request,
                    f"Deleted user '{username}' while keeping {created_exams_count} exam(s), questions, and results.",
                    messages.SUCCESS,
                )
            else:
                self.message_user(
                    request,
                    f"Deleted user '{username}' and all {created_exams_count} exam(s) created by them.",
                    messages.WARNING,
                )
            return redirect("admin:home_user_changelist")

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": f"Delete User: {obj.username}",
            "object": obj,
            "created_exams_count": created_exams_count,
            "created_questions_count": created_questions_count,
            "created_participants_count": created_participants_count,
        }
        if extra_context:
            context.update(extra_context)
        return render(request, "admin/user_delete_confirmation.html", context)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            completed_exams=Count(
                "participants",
                filter=Q(participants__is_submitted=True),
                distinct=True,
            ),
            avg_exam_score=Avg(
                "participants__score",
                filter=Q(participants__is_submitted=True),
            ),
        )

    @admin.display(description=_("Exam Performance"), ordering="completed_exams")
    def exam_stats_display(self, obj: User) -> str:
        completed = getattr(obj, "completed_exams", 0) or 0
        if completed == 0:
            return "—"
        avg_score = getattr(obj, "avg_exam_score", None)
        if avg_score is not None:
            return f"{completed} exam{'s' if completed != 1 else ''} (avg {avg_score:.1f})"
        return f"{completed} exam{'s' if completed != 1 else ''}"

    @admin.display(description=_("Dashboard"))
    def dashboard_link(self, obj: User) -> str:
        url = f"{reverse('home:student-dashboard')}?student_id={obj.pk}"
        return format_html('<a href="{}" style="font-weight:600;">View Dashboard</a>', url)

    @admin.action(description="Clear security recovery question & answer", permissions=["change"])
    def clear_security_recovery(self, request, queryset):
        updated = queryset.update(security_question="", security_answer="")
        self.message_user(
            request,
            f"Cleared security recovery details for {updated} user(s).",
            messages.SUCCESS,
        )

    @display(
        description=_("Sign-In"),
        label={
            "Google OAuth": "info",
            "Password": "success",
        },
    )
    def auth_method_badge(self, obj: User) -> str:
        return "Google OAuth" if not obj.has_usable_password() else "Password"

    @display(
        description=_("Role"),
        ordering="role",
        label={
            User.Role.ADMIN: "danger",
            User.Role.TEACHER: "info",
            User.Role.STUDENT: "success",
        },
    )
    def role_badge(self, obj: User) -> str:
        return obj.role

    fieldsets = list(BaseUserAdmin.fieldsets or []) + [
        (_('Custom Profile Info'), {
            'fields': ('role', )
        }),
        (_('Security Recovery'), {
            'fields': ('security_question', 'security_answer'),
            'description':
            _('Note: The security answer is stored as a secure hash. '
              'Use custom user methods to update it safely.')
        })
    ]

    add_fieldsets = list(BaseUserAdmin.add_fieldsets
                         or []) + [(_('Custom Profile Info'), {
                             'classes': ('wide', ),
                             'fields': ('role', 'security_question'),
                         })]


@admin.register(ContactMessage)
class ContactMessageAdmin(ModelAdmin):
    list_display = ("name", "email", "category", "status_badge", "created_at")
    list_filter = ("status", "category", "created_at")
    list_filter_submit = True
    search_fields = ("name", "email", "message")
    list_select_related = ("user",)
    readonly_fields = ("user", "name", "email", "category", "message", "created_at")
    actions = ["mark_in_progress", "mark_resolved"]

    @display(
        description=_("Sign-In"),
        label={
            "Google OAuth": "info",
            "Password": "success",
        },
    )
    def auth_method_badge(self, obj: User) -> str:
        return "Google OAuth" if not obj.has_usable_password() else "Password"

    @display(
        description=_("Status"),
        ordering="status",
        label={
            ContactMessage.Status.NEW: "danger",
            ContactMessage.Status.IN_PROGRESS: "warning",
            ContactMessage.Status.RESOLVED: "success",
        },
    )
    def status_badge(self, obj: ContactMessage) -> str:
        return obj.status

    @admin.action(description="Mark selected messages as In Progress")
    def mark_in_progress(self, request, queryset):
        queryset.update(status=ContactMessage.Status.IN_PROGRESS)

    @admin.action(description="Mark selected messages as Resolved")
    def mark_resolved(self, request, queryset):
        queryset.update(status=ContactMessage.Status.RESOLVED)
