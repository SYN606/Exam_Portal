"""Trusted email domain verification policy for account creation and profile updates."""

from __future__ import annotations

from disposable_email import is_disposable as _is_disposable
from django.conf import settings
from django.core.exceptions import ValidationError
from email_validator import EmailNotValidError, validate_email as _ev_validate_email

DEFAULT_TRUSTED_EMAIL_DOMAINS: tuple[str, ...] = (
    # Major consumer email providers
    "gmail.com",
    "googlemail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "msn.com",
    "icloud.com",
    "me.com",
    "mac.com",
    "yahoo.com",
    "ymail.com",
    "proton.me",
    "protonmail.com",
    "zoho.com",
    "aol.com",
    "fastmail.com",
    # Academic / institutional suffixes
    ".edu",
    ".edu.in",
    ".ac.in",
    ".ac.uk",
)


def get_trusted_email_domains() -> tuple[str, ...]:
    """Return normalized allowlisted email domains/suffixes from settings or defaults."""
    configured = getattr(settings, "TRUSTED_EMAIL_DOMAINS", None)
    if not configured:
        return DEFAULT_TRUSTED_EMAIL_DOMAINS

    if isinstance(configured, str):
        raw_items = configured.split(",")
    else:
        raw_items = configured

    normalized = tuple(item.strip().lower() for item in raw_items
                       if isinstance(item, str) and item.strip())
    return normalized or DEFAULT_TRUSTED_EMAIL_DOMAINS


def extract_email_domain(email: str) -> str:
    """Extract and normalize the domain part of an email address, or return ''."""
    if not isinstance(email, str):
        return ""
    cleaned = email.strip().lower()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return ""
    if cleaned.count("@") != 1:
        return ""
    local_part, domain = cleaned.split("@", 1)
    domain = domain.rstrip(".")
    if not local_part or not domain or "." not in domain:
        return ""
    if domain.startswith(".") or ".." in domain:
        return ""
    return domain


def is_temp_email(email: str) -> bool:
    """Return True if the email uses a known temporary/disposable mail domain."""
    domain = extract_email_domain(email)
    if not domain:
        return False
    return bool(_is_disposable(f"user@{domain}"))


def is_trusted_email_domain(email: str) -> bool:
    """Return True if the email belongs to an allowlisted trusted domain and is not disposable."""
    domain = extract_email_domain(email)
    if not domain or is_temp_email(email):
        return False

    for entry in get_trusted_email_domains():
        if entry.startswith("."):
            # Suffix match (e.g. '.edu' matches 'mit.edu', not 'edu')
            if domain.endswith(entry) and len(domain) > len(entry):
                return True
        elif domain == entry:
            return True
    return False


def validate_trusted_email_domain(email: str) -> str:
    """Validate syntax, IDN/homograph safety, temp-mail block, optional MX check, and allowlist."""
    if not isinstance(email, str) or not email.strip():
        raise ValidationError("Please enter a valid email address.")

    check_mx = bool(getattr(settings, "EMAIL_CHECK_DELIVERABILITY", False))
    try:
        info = _ev_validate_email(
            email.strip(),
            check_deliverability=check_mx,
            timeout=3,
        )
    except EmailNotValidError as exc:
        raise ValidationError(str(exc)) from exc

    ascii_email = f"{info.local_part}@{info.ascii_domain}"
    if is_temp_email(ascii_email):
        raise ValidationError("Temporary or disposable email addresses are not allowed.")
    if not is_trusted_email_domain(ascii_email):
        raise ValidationError(
            "Please use a trusted email provider (e.g. Gmail, Outlook, iCloud, Proton) or an institutional (.edu / .ac.in) email address."
        )
    return info.normalized
