import logging

from django.contrib import messages
from django.shortcuts import redirect, render
from django.views import View
from django.views.generic import TemplateView

from exam.models import Exam, Participant, Question
from home.forms import ContactForm
from home.models import ContactMessage
from home.utils import get_client_ip, is_rate_limited, record_rate_limit_hit

logger = logging.getLogger(__name__)


class HomePageView(TemplateView):
    template_name = "index.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["live_exam_count"] = Exam.objects.filter(is_active=True).count()
        context["live_question_count"] = Question.objects.count()
        context["live_submission_count"] = Participant.objects.filter(is_submitted=True).count()
        return context


class AboutView(TemplateView):
    template_name = "about.html"


class ContactView(View):
    template_name = "contact.html"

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
        rate_key = f"contact_submit:{get_client_ip(request)}"
        if is_rate_limited(rate_key, limit=5, timeout=600):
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

            record_rate_limit_hit(rate_key, timeout=600)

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
