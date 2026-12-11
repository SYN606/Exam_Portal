from django.conf import settings


class ContentSecurityPolicyMiddleware:
    """Attach a Content-Security-Policy header when CSP_POLICY is configured."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        policy = getattr(settings, "CSP_POLICY", None)
        if policy and "Content-Security-Policy" not in response:
            response["Content-Security-Policy"] = policy
        return response
