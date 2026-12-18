import secrets
from django.core.management.base import BaseCommand, CommandError

# Safe high-entropy alphabet without quotes, '$', or '#' so .env/systemd/dotenv never misparse it
SAFE_KEY_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!%^&*(-_=+)"


class Command(BaseCommand):
    help = "Generate a cryptographically secure SECRET_KEY safe for .env and production."

    def add_arguments(self, parser):
        parser.add_argument(
            "--length",
            type=int,
            default=64,
            help="Key length (minimum 50, default 64).",
        )
        parser.add_argument(
            "--env",
            action="store_true",
            help="Print as SECRET_KEY=<value> for .env files.",
        )

    def handle(self, *args, **options):
        length = options["length"]
        if length < 50:
            raise CommandError("SECRET_KEY length must be at least 50 characters.")

        key = "".join(secrets.choice(SAFE_KEY_CHARS) for _ in range(length))
        if options["env"]:
            self.stdout.write(f"SECRET_KEY={key}")
        else:
            self.stdout.write(key)
