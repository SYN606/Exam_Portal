import ipaddress
from django.conf import settings
from django.core.cache import cache

DEFAULT_TRUSTED_PROXIES = frozenset({"127.0.0.1", "::1"})


def _parse_valid_ip(raw: str) -> str | None:
    """Return normalized IP string if `raw` is a valid IPv4/IPv6 address, else None."""
    candidate = (raw or "").strip()
    if not candidate:
        return None
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def get_client_ip(request) -> str:
    """Return validated client IP, trusting proxy headers only from trusted proxies."""
    trusted_proxies = set(
        getattr(settings, "TRUSTED_PROXY_IPS", DEFAULT_TRUSTED_PROXIES))
    raw_remote = (request.META.get("REMOTE_ADDR") or "").strip()
    remote_ip = _parse_valid_ip(raw_remote)

    # Direct connection from an untrusted peer: ignore client-supplied forwarding headers
    is_trusted_hop = (raw_remote == "") or (remote_ip in trusted_proxies)
    if not is_trusted_hop:
        return remote_ip or "unknown"

    # Prefer X-Real-IP set by Nginx ($remote_addr)
    real_ip = _parse_valid_ip(request.META.get("HTTP_X_REAL_IP", ""))
    if real_ip:
        return real_ip

    # Walk X-Forwarded-For from right to left, skipping trusted proxy hops
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if xff:
        last_valid = None
        for part in reversed(xff.split(",")):
            parsed = _parse_valid_ip(part)
            if not parsed:
                continue
            last_valid = parsed
            if parsed not in trusted_proxies:
                return parsed
        if last_valid:
            return last_valid

    return remote_ip or "unknown"


def is_rate_limited(key: str, limit: int, timeout: int) -> bool:
    """Return True if the rate-limit counter for `key` has reached `limit`."""
    return cache.get(key, 0) >= limit


def record_rate_limit_hit(key: str, timeout: int) -> None:
    """Increment the rate-limit counter for `key`, initializing it if absent."""
    if cache.add(key, 1, timeout=timeout):
        return
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=timeout)
