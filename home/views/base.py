import logging

from django.contrib import messages
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.views import View
from django.views.generic import TemplateView

from home.forms import ContactForm
from home.models import ContactMessage

logger = logging.getLogger(__name__)


class HomePageView(TemplateView):
    template_name = "index.html"


class AboutView(TemplateView):
    template_name = "about.html"


class ContactView(View):
    template_name = "contact.html"

    def _client_ip(self, request) -> str:
        xff = request.META.get("HTTP_X_FORWARDED_FOR")
        if xff:
            return xff.split(",")[0].strip()
        return request.META.get("REMOTE_ADDR", "unknown")

    def get(self, request):
        initial_name = ""
        initial_email = ""
        if request.user.is_authenticated:
            initial_name = request.user.get_full_name() or request.user.username
            initial_email = request.user.email or ""

        return render(
            request,
            self.template_name,
            {
                "categories": ContactMessage.Category.choices,
                "form_data": {
                    "name": initial_name,
                    "email": initial_email,
                    "category": ContactMessage.Category.GENERAL,
                    "message": "",
                },
            },
        )

    def post(self, request):
        rate_key = f"contact_submit:{self._client_ip(request)}"
        attempts = cache.get(rate_key, 0)
        if attempts >= 5:
            messages.error(
                request,
                "Too many messages sent recently. Please try again in a few minutes.",
            )
            return redirect("home:contact-us")

        form = ContactForm(request.POST)
        if form.is_valid():
            contact_msg = form.save(commit=False)
            if request.user.is_authenticated:
                contact_msg.user = request.user
            contact_msg.save()

            if not cache.add(rate_key, 1, timeout=600):
                try:
                    cache.incr(rate_key)
                except ValueError:
                    cache.set(rate_key, 1, timeout=600)

            logger.info(
                "Contact message received: id=%s category=%s email=%s",
                contact_msg.pk,
                contact_msg.category,
                contact_msg.email,
            )
            messages.success(
                request,
                "Thank you! Your message has been received and our team will respond soon.",
            )
            return redirect("home:contact-us")

        for _field, errors in form.errors.items():
            for error in errors:
                messages.error(request, error)

        return render(
            request,
            self.template_name,
            {
                "categories": ContactMessage.Category.choices,
                "form_data": {
                    "name": request.POST.get("name", "").strip(),
                    "email": request.POST.get("email", "").strip(),
                    "category": request.POST.get("category", ContactMessage.Category.GENERAL),
                    "message": request.POST.get("message", "").strip(),
                },
            },
        )


class FAQView(TemplateView):
    template_name = "faq.html"


def custom_400_view(request, exception=None):
    return render(request, "400.html", status=400)


def custom_404_view(request, exception=None):
    return render(request, "404.html", status=404)


def custom_500_view(request):
    return render(request, "500.html", status=500)
