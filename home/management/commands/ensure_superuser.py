import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = ("Create a superuser automatically if DJANGO_SUPERUSER_USERNAME, "
            "DJANGO_SUPERUSER_EMAIL, and DJANGO_SUPERUSER_PASSWORD are set.")

    def handle(self, *args, **options):
        username = os.environ.get("DJANGO_SUPERUSER_USERNAME", "").strip()
        email = os.environ.get("DJANGO_SUPERUSER_EMAIL", "").strip()
        password = os.environ.get("DJANGO_SUPERUSER_PASSWORD", "")

        if not (username and email and password):
            return

        User = get_user_model()
        if User.objects.filter(is_superuser=True).exists():
            self.stdout.write(
                "A superuser already exists. Skipping automatic creation.")
            return

        if User.objects.filter(username=username).exists():
            self.stdout.write(
                f"User '{username}' already exists. Skipping automatic creation."
            )
            return

        User.objects.create_superuser(
            username=username,
            email=email,
            password=password,
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Superuser '{username}' created successfully."))
