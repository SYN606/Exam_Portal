from django.core.cache import cache


def get_client_ip(request) -> str:
    """Return the client IP address, respecting X-Forwarded-For behind a proxy."""
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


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
