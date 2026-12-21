from django.templatetags.static import static
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _

UNFOLD = {
    "SITE_TITLE": _("Exam Portal Admin"),
    "SITE_HEADER": _("Exam Management System"),
    "SITE_SUBHEADER": _("Proctored Assessment Platform"),
    "SITE_URL": "/",
    "SITE_SYMBOL": "school",
    "SITE_FAVICONS": [
        {
            "rel": "icon",
            "sizes": "any",
            "type": "image/svg+xml",
            "href": lambda request: static("img/favicon.svg"),
        },
    ],
    "SHOW_HISTORY": True,
    "SHOW_VIEW_ON_SITE": True,
    "SHOW_BACK_BUTTON": True,
    "THEME":
    None,  # Enables Light / Dark / System theme switcher in the header
    "ENVIRONMENT": "exam.dashboard.environment_callback",
    "DASHBOARD_CALLBACK": "exam.dashboard.dashboard_callback",
    "COLORS": {
        "base": {
            "50": "oklch(98.5% .002 247.839)",
            "100": "oklch(96.7% .003 264.542)",
            "200": "oklch(92.8% .006 264.531)",
            "300": "oklch(87.2% .01 258.338)",
            "400": "oklch(70.7% .022 261.325)",
            "500": "oklch(55.1% .027 264.364)",
            "600": "oklch(44.6% .03 256.802)",
            "700": "oklch(37.3% .034 259.733)",
            "800": "oklch(27.8% .033 256.848)",
            "900": "oklch(21% .034 264.665)",
            "950": "oklch(13% .028 261.692)",
        },
        "primary": {
            "50": "oklch(96.2% .018 272.314)",
            "100": "oklch(93% .034 272.788)",
            "200": "oklch(87% .065 274.039)",
            "300": "oklch(78.5% .115 274.713)",
            "400": "oklch(67.3% .182 276.935)",
            "500": "oklch(58.5% .233 277.117)",
            "600": "oklch(51.1% .262 276.966)",
            "700": "oklch(45.7% .24 277.023)",
            "800": "oklch(39.8% .195 277.366)",
            "900": "oklch(35.9% .144 278.697)",
            "950": "oklch(25.7% .09 281.288)",
        },
        "font": {
            "subtle-light": "var(--color-base-500)",
            "subtle-dark": "var(--color-base-400)",
            "default-light": "var(--color-base-600)",
            "default-dark": "var(--color-base-300)",
            "important-light": "var(--color-base-900)",
            "important-dark": "var(--color-base-100)",
        },
    },
    "SIDEBAR": {
        "show_search":
        True,
        "show_all_applications":
        False,
        "navigation": [
            {
                "title":
                _("Overview"),
                "separator":
                False,
                "collapsible":
                False,
                "items": [
                    {
                        "title": _("Dashboard"),
                        "icon": "dashboard",
                        "link": reverse_lazy("admin:index"),
                    },
                ],
            },
            {
                "title":
                _("Exam Management"),
                "separator":
                True,
                "collapsible":
                False,
                "items": [
                    {
                        "title":
                        _("Exams"),
                        "icon":
                        "school",
                        "link":
                        reverse_lazy("admin:exam_exam_changelist"),
                        "permission":
                        lambda request: request.user.has_perm("exam.view_exam"
                                                              ),
                    },
                    {
                        "title":
                        _("Categories"),
                        "icon":
                        "category",
                        "link":
                        reverse_lazy("admin:exam_category_changelist"),
                        "permission":
                        lambda request: request.user.has_perm("exam.view_category"),
                    },
                    {
                        "title":
                        _("Questions"),
                        "icon":
                        "quiz",
                        "link":
                        reverse_lazy("admin:exam_question_changelist"),
                        "permission":
                        lambda request: request.user.has_perm(
                            "exam.view_question"),
                    },
                    {
                        "title":
                        _("Import Questions CSV"),
                        "icon":
                        "upload_file",
                        "link":
                        reverse_lazy("admin:import_questions_csv"),
                        "permission":
                        lambda request: request.user.has_perm(
                            "exam.add_question"),
                    },
                    {
                        "title":
                        _("Participants & Results"),
                        "icon":
                        "assignment_ind",
                        "link":
                        reverse_lazy("admin:exam_participant_changelist"),
                        "badge":
                        "exam.dashboard.active_sessions_badge",
                        "permission":
                        lambda request: request.user.has_perm(
                            "exam.view_participant"),
                    },
                ],
            },
            {
                "title":
                _("Users & Access"),
                "separator":
                True,
                "collapsible":
                True,
                "items": [
                    {
                        "title":
                        _("Users"),
                        "icon":
                        "manage_accounts",
                        "link":
                        reverse_lazy("admin:home_user_changelist"),
                        "permission":
                        lambda request: request.user.has_perm("home.view_user"
                                                              ),
                    },
                    {
                        "title":
                        _("Groups"),
                        "icon":
                        "group",
                        "link":
                        reverse_lazy("admin:auth_group_changelist"),
                        "permission":
                        lambda request: request.user.has_perm("auth.view_group"
                                                              ),
                    },
                    {
                        "title":
                        _("Contact Messages"),
                        "icon":
                        "mail",
                        "link":
                        reverse_lazy("admin:home_contactmessage_changelist"),
                        "badge":
                        "exam.dashboard.unread_messages_badge",
                        "permission":
                        lambda request: request.user.has_perm(
                            "home.view_contactmessage"),
                    },
                    {
                        "title":
                        _("Audit Logs"),
                        "icon":
                        "history_edu",
                        "link":
                        reverse_lazy("admin:exam_adminauditlog_changelist"),
                        "permission":
                        lambda request: request.user.has_perm(
                            "exam.view_adminauditlog"),
                    },
                    {
                        "title":
                        _("System Logs"),
                        "icon":
                        "terminal",
                        "link":
                        reverse_lazy("admin:exam_system_logs"),
                        "permission":
                        lambda request: request.user.is_superuser,
                    },
                ],
            },
        ],
    },
}
