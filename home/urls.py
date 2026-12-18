from django.urls import path
from .views import (
    HomePageView,
    AboutView,
    ContactView,
    FAQView,  # Added missing view
    RegisterView,
    LoginView,
    LogoutView,
    GoogleLoginView,
    GoogleCallbackView,
    ProfileView,
    DeleteAccountView,
    RevisionView,
    SecurityResetPasswordView,
    StudentDashboardView,
    StudentExamDetailView,
)

app_name = "home"

urlpatterns = [
    path("", HomePageView.as_view(), name="homepage"),
    path("about/", AboutView.as_view(), name="about-us"),
    path("contact/", ContactView.as_view(), name="contact-us"),
    path("faq/", FAQView.as_view(), name="faq"),
    path("register/", RegisterView.as_view(), name="register"),
    path("login/", LoginView.as_view(), name="login"),
    path("auth/google/login/", GoogleLoginView.as_view(), name="google-login"),
    path("auth/google/callback/", GoogleCallbackView.as_view(), name="google-callback"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path(
        "reset-password/",
        SecurityResetPasswordView.as_view(),
        name="reset-password",
    ),
    # Student Dashboard & Exam Tracking Routes
    path("dashboard/",
         StudentDashboardView.as_view(),
         name="student-dashboard"),
    path("dashboard/revision/", RevisionView.as_view(), name="revision-mode"),
    path("profile/", ProfileView.as_view(), name="profile"),
    path("profile/delete/", DeleteAccountView.as_view(), name="delete-account"),
    path(
        "dashboard/<uuid:participant_uuid>/",
        StudentExamDetailView.as_view(),
        name="exam-detail",
    ),
]
