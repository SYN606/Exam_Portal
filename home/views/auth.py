import logging
from django.shortcuts import render, redirect
from django.views import View
from django.contrib.auth import login as auth_login, logout as auth_logout, authenticate, update_session_auth_hash
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.contrib import messages
from django.core.cache import cache

from django.db import transaction
from django.db.models import Q
from home.models import ContactMessage, User
from exam.models import AdminAuditLog
from home.email_policy import validate_trusted_email_domain
from home.forms import LoginForm, RegisterForm, ResetPasswordStep1Form, ResetPasswordStep2Form
from home.utils import get_client_ip, is_rate_limited, record_rate_limit_hit
from home.views.google_oauth import is_google_oauth_enabled

logger = logging.getLogger(__name__)


class RegisterView(View):
    template_name = "register.html"

    def get(self, request):
        if request.user.is_authenticated:
            return redirect("home:homepage")

        return render(request, self.template_name, {
            "questions": User.SecurityQuestion.choices,
            "google_oauth_enabled": is_google_oauth_enabled(),
        })

    def post(self, request):
        if request.user.is_authenticated:
            return redirect("home:homepage")

        form = RegisterForm(request.POST)
        if form.is_valid():
            new_user = form.save()
            AdminAuditLog.record(
                action="user.registered",
                actor=new_user,
                target_model="User",
                target_id=str(new_user.pk),
                details=f"Registered student account '{new_user.username}'",
                ip_address=get_client_ip(request),
            )
            messages.success(
                request, "Student account created successfully! Please login.")
            return redirect("home:login")

        # Report all validation errors via messages
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(request, error)

        context = {
            "questions": User.SecurityQuestion.choices,
            "form_data": {
                "username": request.POST.get("username", "").strip(),
                "email": request.POST.get("email", "").strip(),
                "security_question": request.POST.get("security_question", ""),
                "security_answer": request.POST.get("security_answer", "").strip(),
            }
        }
        return render(request, self.template_name, context)


class LoginView(View):
    template_name = "login.html"

    def get(self, request):
        if request.user.is_authenticated:
            return redirect("home:homepage")
        return render(request, self.template_name, {
            "google_oauth_enabled": is_google_oauth_enabled(),
        })

    def post(self, request):
        if request.user.is_authenticated:
            return redirect("home:homepage")

        form = LoginForm(request.POST)
        username = request.POST.get("username", "").strip()
        client_ip = get_client_ip(request)
        rate_key = f"login_fail:{client_ip}:{username.lower()}"
        user_rate_key = f"login_fail_user:{username.lower()}"

        if is_rate_limited(rate_key, limit=10, timeout=300) or (
            username and is_rate_limited(user_rate_key, limit=15, timeout=300)
        ):
            logger.warning("Rate limited login attempt for username=%s ip=%s", username, client_ip)
            messages.error(request, "Too many failed login attempts. Please try again in a few minutes.")
            return render(request, self.template_name, {"username": username})

        if form.is_valid():
            username = form.cleaned_data["username"]
            password = form.cleaned_data["password"]
            user = authenticate(request, username=username, password=password)

            if user is not None:
                cache.delete(rate_key)
                cache.delete(user_rate_key)
                auth_login(request, user)
                logger.info("User logged in: username=%s ip=%s", user.username, client_ip)
                messages.success(request, f"Welcome back, {user.username}!")
                return redirect("home:homepage")

        record_rate_limit_hit(rate_key, timeout=300)
        if username:
            record_rate_limit_hit(user_rate_key, timeout=300)
        logger.warning("Failed login attempt for username=%s ip=%s", username, client_ip)
        messages.error(request, "Invalid username or password")
        return render(request, self.template_name, {"username": username})


class LogoutView(View):
    def post(self, request):
        if request.user.is_authenticated:
            auth_logout(request)
            messages.success(request, "You've been logged out successfully")
        return redirect("home:homepage")

    def get(self, request):
        messages.warning(request, "Logout must be submitted via a POST request.")
        return redirect("home:homepage")


class SecurityResetPasswordView(View):
    template_name = "reset_password.html"

    def get(self, request):
        if request.user.is_authenticated:
            messages.warning(request,
                             "Log out first to perform a password reset.")
            return redirect("home:homepage")
        return render(request, self.template_name, {"step": 1})

    def post(self, request):
        if request.user.is_authenticated:
            return redirect("home:homepage")

        step = request.POST.get("step")

        # STEP 1: Verify username and check for security setup
        if step == "1":
            client_ip = get_client_ip(request)
            step1_rate_key = f"reset_step1:{client_ip}"
            if is_rate_limited(step1_rate_key, limit=10, timeout=300):
                messages.error(request, "Too many password reset requests. Please try again later.")
                return render(request, self.template_name, {"step": 1})

            form = ResetPasswordStep1Form(request.POST)
            if not form.is_valid():
                messages.error(request, "Please enter a valid username.")
                return render(request, self.template_name, {"step": 1})

            username = form.cleaned_data["username"].strip()
            user = User.objects.filter(username=username).first()
            is_privileged = bool(
                user and (
                    user.is_superuser
                    or user.is_staff
                    or user.role in (User.Role.ADMIN, User.Role.TEACHER)
                )
            )

            if not user or not user.security_question or is_privileged:
                record_rate_limit_hit(step1_rate_key, timeout=300)
                messages.error(request, "Account not found or password recovery is not configured for this user.")
                return render(request, self.template_name, {
                    "step": 1,
                    "username": username
                })

            record_rate_limit_hit(step1_rate_key, timeout=300)
            question_label = user.get_security_question_display()
            request.session["reset_username"] = username
            return render(
                request, self.template_name, {
                    "step": 2,
                    "username": username,
                    "question_display": question_label
                })

        # STEP 2: Validate security answer and process new password
        elif step == "2":
            session_username = request.session.get("reset_username")
            posted_username = request.POST.get("username", "").strip()
            if not session_username or (posted_username and posted_username != session_username):
                messages.error(request, "Password reset session expired. Please start over.")
                return redirect("home:reset-password")

            username = session_username
            client_ip = get_client_ip(request)
            rate_key = f"reset_fail:{client_ip}:{username.lower()}"
            user_rate_key = f"reset_fail_user:{username.lower()}"
            if is_rate_limited(rate_key, limit=5, timeout=900) or is_rate_limited(user_rate_key, limit=5, timeout=900):
                messages.error(request, "Too many failed recovery attempts. Please try again later.")
                return redirect("home:reset-password")

            user = User.objects.filter(username=username).first()
            question_label = (user.get_security_question_display()
                              if user and user.security_question else "")

            form = ResetPasswordStep2Form(request.POST)
            if not form.is_valid():
                for field, errors in form.errors.items():
                    for error in errors:
                        messages.error(request, error)
                return render(
                    request, self.template_name, {
                        "step": 2,
                        "username": username,
                        "question_display": question_label
                    })

            if not user or user.is_superuser or user.is_staff or user.role in (User.Role.ADMIN, User.Role.TEACHER):
                messages.error(request, "An error occurred. Please try again.")
                return redirect("home:login")

            security_answer = form.cleaned_data["security_answer"]
            new_password = form.cleaned_data["new_password"]

            if user.check_security_answer(security_answer):
                cache.delete(rate_key)
                cache.delete(user_rate_key)
                request.session.pop("reset_username", None)
                user.set_password(new_password)
                user.save()
                logger.info("Password reset succeeded for username=%s ip=%s", user.username, client_ip)
                messages.success(
                    request,
                    "Password reset successfully! You can now log in.")
                return redirect("home:login")
            else:
                record_rate_limit_hit(rate_key, timeout=900)
                record_rate_limit_hit(user_rate_key, timeout=900)
                logger.warning("Failed password reset security answer for username=%s ip=%s", username, client_ip)
                messages.error(request, "Incorrect security answer.")
                return render(
                    request, self.template_name, {
                        "step": 2,
                        "username": username,
                        "question_display": question_label
                    })

        return redirect("home:login")


class ProfileView(LoginRequiredMixin, View):
    """Allow authenticated users to update email, password, and security recovery."""

    template_name = "profile.html"

    def get(self, request):
        return render(
            request,
            self.template_name,
            {"questions": User.SecurityQuestion.choices},
        )

    def post(self, request):
        user = request.user
        if user.has_usable_password():
            current_password = request.POST.get("current_password", "")
            if not current_password or not user.check_password(current_password):
                messages.error(request, "Current password is incorrect.")
                return render(
                    request,
                    self.template_name,
                    {"questions": User.SecurityQuestion.choices},
                )

        new_username = request.POST.get("username", "").strip()
        first_name = request.POST.get("first_name", "").strip()[:150]
        last_name = request.POST.get("last_name", "").strip()[:150]
        email = request.POST.get("email", "").strip()
        new_password = request.POST.get("new_password", "")
        confirm_password = request.POST.get("confirm_password", "")
        security_question = request.POST.get("security_question", "").strip()
        security_answer = request.POST.get("security_answer", "").strip()

        if new_username and new_username != user.username:
            try:
                user.username_validator(new_username)
            except ValidationError as exc:
                messages.error(request, exc.messages[0] if exc.messages else "Please enter a valid username.")
                return render(request, self.template_name, {"questions": User.SecurityQuestion.choices})
            if len(new_username) < 3 or len(new_username) > 150:
                messages.error(request, "Username must be between 3 and 150 characters.")
                return render(request, self.template_name, {"questions": User.SecurityQuestion.choices})
            if User.objects.filter(username__iexact=new_username).exclude(pk=user.pk).exists():
                messages.error(request, "That username is already taken.")
                return render(request, self.template_name, {"questions": User.SecurityQuestion.choices})
            user.username = new_username

        user.first_name = first_name
        user.last_name = last_name

        if email and email != user.email:
            try:
                validate_email(email)
                validate_trusted_email_domain(email)
            except ValidationError as exc:
                messages.error(request, exc.messages[0] if exc.messages else "Please enter a valid email address.")
                return render(request, self.template_name, {"questions": User.SecurityQuestion.choices})
            if User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists():
                messages.error(request, "That email address is already in use.")
                return render(request, self.template_name, {"questions": User.SecurityQuestion.choices})
            user.email = email

        if new_password:
            if new_password != confirm_password:
                messages.error(request, "New passwords do not match.")
                return render(request, self.template_name, {"questions": User.SecurityQuestion.choices})
            try:
                validate_password(new_password, user=user)
            except ValidationError as exc:
                for err in exc.messages:
                    messages.error(request, err)
                return render(request, self.template_name, {"questions": User.SecurityQuestion.choices})
            user.set_password(new_password)

        if bool(security_question) != bool(security_answer):
            messages.error(request, "Please provide both a security question and an answer to update recovery settings.")
            return render(request, self.template_name, {"questions": User.SecurityQuestion.choices})

        if security_question and security_answer:
            valid_keys = {k for k, _ in User.SecurityQuestion.choices}
            if security_question in valid_keys:
                user.security_question = security_question
                user.set_security_answer(security_answer)

        user.save()
        if new_password:
            update_session_auth_hash(request, user)
        messages.success(request, "Profile settings updated successfully.")
        return redirect("home:profile")


class DeleteAccountView(LoginRequiredMixin, View):
    """Permanently delete the authenticated user's account and all associated data."""

    login_url = "home:login"

    def get(self, request):
        return redirect("home:profile")

    def post(self, request):
        user = request.user
        if user.is_superuser:
            messages.error(request, "Superuser accounts cannot be deleted from the profile page.")
            return redirect("home:profile")

        confirm_text = request.POST.get("confirm_delete", "").strip()
        if confirm_text != "DELETE":
            messages.error(request, "Please type DELETE to confirm account deletion.")
            return redirect("home:profile")

        if user.has_usable_password():
            current_password = request.POST.get("current_password", "")
            if not user.check_password(current_password):
                messages.error(request, "Current password is incorrect.")
                return redirect("home:profile")

        username = user.username
        user_id = user.pk
        email = user.email
        ip_addr = get_client_ip(request)
        with transaction.atomic():
            if email:
                ContactMessage.objects.filter(Q(user=user) | Q(email__iexact=email)).delete()
            else:
                ContactMessage.objects.filter(user=user).delete()
            auth_logout(request)
            user.delete()

        AdminAuditLog.record(
            action="user.account_deleted",
            target_model="User",
            target_id=str(user_id),
            details=f"User '{username}' permanently deleted their account and data",
            ip_address=ip_addr,
        )
        logger.info("User permanently deleted account: username=%s", username)
        messages.success(request, "Your account and all associated data have been permanently deleted.")
        return redirect("home:homepage")
