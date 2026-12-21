import logging
import re
import secrets
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from home.email_policy import validate_trusted_email_domain
from home.models import User
from home.utils import get_client_ip
from exam.models import AdminAuditLog

logger = logging.getLogger(__name__)

GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"


def is_google_oauth_enabled() -> bool:
    """Return True when both Google OAuth client ID and secret are configured."""
    return bool(
        getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "")
        and getattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "")
    )


def _generate_unique_username(email: str, full_name: str = "") -> str:
    """Generate a unique, URL-safe username from Google profile info."""
    raw_base = full_name.strip() or email.split("@", 1)[0]
    base = re.sub(r"[^a-zA-Z0-9_.-]+", "_", raw_base).strip("_.-")[:24] or "student"
    candidate = base
    counter = 1
    while User.objects.filter(username__iexact=candidate).exists():
        suffix = f"_{counter}"
        candidate = f"{base[:30 - len(suffix)]}{suffix}"
        counter += 1
    return candidate


class GoogleLoginView(View):
    """Initiate Google OAuth 2.0 login with CSRF state and OIDC nonce."""

    def get(self, request: HttpRequest) -> HttpResponse:
        if request.user.is_authenticated:
            return redirect("home:student-dashboard")
        if not is_google_oauth_enabled():
            messages.error(request, "Google sign-in is not configured on this server.")
            return redirect("home:login")

        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        request.session["google_oauth_state"] = state
        request.session["google_oauth_nonce"] = nonce

        next_url = request.GET.get("next", "")
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            request.session["google_oauth_next"] = next_url
        else:
            request.session.pop("google_oauth_next", None)

        redirect_uri = request.build_absolute_uri(reverse("home:google-callback"))
        params = urlencode({
            "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "prompt": "select_account",
        })
        return redirect(f"{GOOGLE_AUTH_ENDPOINT}?{params}")


class GoogleCallbackView(View):
    """Handle Google OAuth 2.0 callback, verify ID token, and sign in or create student user."""

    def get(self, request: HttpRequest) -> HttpResponse:
        expected_state = request.session.pop("google_oauth_state", "")
        expected_nonce = request.session.pop("google_oauth_nonce", "")
        next_url = request.session.pop("google_oauth_next", "")

        if not is_google_oauth_enabled():
            messages.error(request, "Google sign-in is not configured on this server.")
            return redirect("home:login")

        if request.GET.get("error"):
            messages.warning(request, "Google sign-in was cancelled.")
            return redirect("home:login")

        returned_state = request.GET.get("state", "")
        code = request.GET.get("code", "")
        if not expected_state or not returned_state or not secrets.compare_digest(returned_state, expected_state):
            messages.error(request, "Invalid or expired Google sign-in session. Please try again.")
            return redirect("home:login")
        if not code:
            messages.error(request, "Google did not return an authorization code.")
            return redirect("home:login")

        redirect_uri = request.build_absolute_uri(reverse("home:google-callback"))
        try:
            token_resp = requests.post(
                GOOGLE_TOKEN_ENDPOINT,
                data={
                    "code": code,
                    "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
                    "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
                timeout=10,
            )
            token_data = token_resp.json() if token_resp.ok else {}
        except requests.RequestException:
            logger.exception("Google OAuth token exchange failed")
            messages.error(request, "Could not connect to Google. Please try again.")
            return redirect("home:login")

        raw_id_token = token_data.get("id_token")
        if not raw_id_token:
            messages.error(request, "Google authentication failed. Please try again.")
            return redirect("home:login")

        try:
            idinfo = google_id_token.verify_oauth2_token(
                raw_id_token,
                google_requests.Request(),
                settings.GOOGLE_OAUTH_CLIENT_ID,
                clock_skew_in_seconds=60,
            )
        except Exception as exc:
            err_msg = str(exc)
            logger.warning("Invalid Google ID token received: %s", err_msg)
            access_token = token_data.get("access_token")
            is_clock_err = "too early" in err_msg.lower() or "expired" in err_msg.lower()
            if is_clock_err and access_token:
                try:
                    ui_resp = requests.get(
                        "https://openidconnect.googleapis.com/v1/userinfo",
                        headers={"Authorization": f"Bearer {access_token}"},
                        timeout=10,
                    )
                    if ui_resp.ok:
                        idinfo = ui_resp.json()
                    else:
                        messages.error(request, "Could not verify Google account token.")
                        return redirect("home:login")
                except requests.RequestException:
                    messages.error(request, "Could not verify Google account token.")
                    return redirect("home:login")
            else:
                messages.error(request, "Could not verify Google account token.")
                return redirect("home:login")

        token_nonce = idinfo.get("nonce", "")
        if expected_nonce and token_nonce and not secrets.compare_digest(str(token_nonce), expected_nonce):
            messages.error(request, "Google token verification failed. Please try again.")
            return redirect("home:login")

        if not idinfo.get("email_verified"):
            messages.error(request, "Your Google email address must be verified to sign in.")
            return redirect("home:login")

        try:
            email = validate_trusted_email_domain(idinfo.get("email", ""))
        except ValidationError as exc:
            messages.error(request, exc.messages[0] if exc.messages else "Email domain is not allowed.")
            return redirect("home:login")

        user = User.objects.filter(email__iexact=email).first()
        if user is not None:
            if not user.is_active:
                messages.error(request, "This account has been disabled.")
                return redirect("home:login")
            AdminAuditLog.record(
                action="user.oauth_login",
                actor=user,
                target_model="User",
                target_id=str(user.pk),
                details=f"Signed in via Google OAuth ({email})",
                ip_address=get_client_ip(request),
            )
        else:
            full_name = str(idinfo.get("name") or "")
            username = _generate_unique_username(email, full_name)
            user = User(
                username=username,
                email=email,
                role=User.Role.STUDENT,
                first_name=str(idinfo.get("given_name") or "")[:150],
                last_name=str(idinfo.get("family_name") or "")[:150],
            )
            user.set_unusable_password()
            user.save()
            logger.info("Created student account via Google OAuth: username=%s", user.username)
            AdminAuditLog.record(
                action="user.oauth_registered",
                actor=user,
                target_model="User",
                target_id=str(user.pk),
                details=f"Registered via Google OAuth ({email})",
                ip_address=get_client_ip(request),
            )

        auth_login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, f"Welcome back, {user.username}!")

        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect("home:student-dashboard")
