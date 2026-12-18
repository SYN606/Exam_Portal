from .auth import DeleteAccountView, LoginView, LogoutView, ProfileView, RegisterView, SecurityResetPasswordView
from .google_oauth import GoogleCallbackView, GoogleLoginView
from .base import AboutView, ContactView, FAQView, HomePageView, custom_400_view, custom_404_view, custom_500_view
from .student import RevisionView, StudentDashboardView, StudentExamDetailView

__all__ = [
    "HomePageView",
    "AboutView",
    "ContactView",
    "FAQView",
    "StudentDashboardView",
    "StudentExamDetailView",
    "RevisionView",
    "ProfileView",
    "DeleteAccountView",
    "RegisterView",
    "LoginView",
    "LogoutView",
    "GoogleLoginView",
    "GoogleCallbackView",
    "SecurityResetPasswordView",
    "custom_400_view",
    "custom_404_view",
    "custom_500_view",
]