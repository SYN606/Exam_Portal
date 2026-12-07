from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin as BaseGroupAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group
from django.utils.translation import gettext_lazy as _
from unfold.admin import ModelAdmin
from unfold.decorators import display
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm

from .models import User

admin.site.unregister(Group)


@admin.register(Group)
class GroupAdmin(BaseGroupAdmin, ModelAdmin):
    pass


@admin.register(User)
class UserAdmin(BaseUserAdmin, ModelAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm

    list_display = (
        'username',
        'email',
        'role_badge',
        'is_staff',
        'is_active',
        'date_joined',
    )
    list_filter = ('role', 'is_staff', 'is_superuser', 'is_active', 'groups')
    list_filter_submit = True
    search_fields = ('username', 'email', 'first_name', 'last_name')
    ordering = ('-date_joined', )

    readonly_fields = ('security_answer', )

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
