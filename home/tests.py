from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth import get_user_model

User = get_user_model()


class AuthSecurityTests(TestCase):

    def setUp(self):
        self.client = Client()
        self.register_url = reverse("home:register")
        self.login_url = reverse("home:login")
        self.logout_url = reverse("home:logout")
        self.reset_url = reverse("home:reset-password")

    def test_register_weak_password_rejected(self):
        """Weak password (too short / common) must be rejected by password validation."""
        response = self.client.post(
            self.register_url, {
                "username": "student_weak",
                "email": "student_weak@example.com",
                "security_question": User.SecurityQuestion.PET,
                "security_answer": "Fluffy",
                "password1": "123",
                "password2": "123",
            })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="student_weak").exists())

    def test_register_mismatched_passwords_rejected(self):
        """Mismatched passwords must be rejected."""
        response = self.client.post(
            self.register_url, {
                "username": "student_mismatch",
                "email": "mismatch@example.com",
                "security_question": User.SecurityQuestion.PET,
                "security_answer": "Fluffy",
                "password1": "ComplexPass123!@#",
                "password2": "DifferentPass123!@#",
            })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            User.objects.filter(username="student_mismatch").exists())

    def test_register_valid_user_success(self):
        """Valid registration creates a STUDENT user with hashed security answer."""
        response = self.client.post(
            self.register_url, {
                "username": "student_valid",
                "email": "valid@gmail.com",
                "security_question": User.SecurityQuestion.PET,
                "security_answer": "Fluffy",
                "password1": "ComplexPass123!@#",
                "password2": "ComplexPass123!@#",
            })
        self.assertRedirects(response, self.login_url)
        user = User.objects.get(username="student_valid")
        self.assertEqual(user.role, User.Role.STUDENT)
        self.assertTrue(user.check_security_answer("fluffy"))
        self.assertTrue(user.check_password("ComplexPass123!@#"))

    def test_logout_get_request_disallowed(self):
        """GET request to logout should not log out authenticated user and should issue a warning."""
        user = User.objects.create_user(username="testuser",
                                        password="ComplexPass123!@#",
                                        role=User.Role.STUDENT)
        self.client.login(username="testuser", password="ComplexPass123!@#")
        response = self.client.get(self.logout_url)
        self.assertRedirects(response, reverse("home:homepage"))
        # User is still authenticated in session
        self.assertIn("_auth_user_id", self.client.session)

    def test_logout_post_request_allowed(self):
        """POST request to logout successfully logs out the user."""
        user = User.objects.create_user(username="testuser2",
                                        password="ComplexPass123!@#",
                                        role=User.Role.STUDENT)
        self.client.login(username="testuser2", password="ComplexPass123!@#")
        response = self.client.post(self.logout_url)
        self.assertRedirects(response, reverse("home:homepage"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_reset_password_workflow_and_validation(self):
        """Password reset verifies security answer and enforces password validation."""
        user = User.objects.create_user(username="reset_user",
                                        email="reset@example.com",
                                        password="OldPassword123!@#",
                                        role=User.Role.STUDENT)
        user.security_question = User.SecurityQuestion.CITY
        user.set_security_answer("Berlin")
        user.save()

        # Step 1: Request reset for username
        resp1 = self.client.post(self.reset_url, {
            "step": "1",
            "username": "reset_user"
        })
        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(resp1.context["step"], 2)

        # Step 2: Try with weak password
        resp_weak = self.client.post(
            self.reset_url, {
                "step": "2",
                "username": "reset_user",
                "security_answer": "Berlin",
                "new_password": "123",
                "confirm_password": "123",
            })
        self.assertEqual(resp_weak.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.check_password("OldPassword123!@#"))

        # Step 2: Try with incorrect security answer
        resp_wrong_ans = self.client.post(
            self.reset_url, {
                "step": "2",
                "username": "reset_user",
                "security_answer": "WrongCity",
                "new_password": "NewComplexPass123!@#",
                "confirm_password": "NewComplexPass123!@#",
            })
        self.assertEqual(resp_wrong_ans.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.check_password("OldPassword123!@#"))

        # Step 2: Success with valid answer and complex password
        resp_success = self.client.post(
            self.reset_url, {
                "step": "2",
                "username": "reset_user",
                "security_answer": "berlin",
                "new_password": "NewComplexPass123!@#",
                "confirm_password": "NewComplexPass123!@#",
            })
        self.assertRedirects(resp_success, self.login_url)
        user.refresh_from_db()
        self.assertTrue(user.check_password("NewComplexPass123!@#"))

    def test_reset_password_rejects_mismatched_session_username(self):
        """Step 2 cannot target a different username than the one initiated in Step 1."""
        u1 = User.objects.create_user(
            username="user_one",
            password="OldPassword123!@#",
            role=User.Role.STUDENT,
        )
        u1.security_question = User.SecurityQuestion.CITY
        u1.set_security_answer("Paris")
        u1.save()

        u2 = User.objects.create_user(
            username="user_two",
            password="OldPassword123!@#",
            role=User.Role.STUDENT,
        )
        u2.security_question = User.SecurityQuestion.CITY
        u2.set_security_answer("London")
        u2.save()

        # Start Step 1 as user_one
        self.client.post(self.reset_url, {"step": "1", "username": "user_one"})

        # Attempt Step 2 targeting user_two
        resp = self.client.post(
            self.reset_url, {
                "step": "2",
                "username": "user_two",
                "security_answer": "London",
                "new_password": "NewComplexPass123!@#",
                "confirm_password": "NewComplexPass123!@#",
            })
        self.assertRedirects(resp, self.reset_url)
        u2.refresh_from_db()
        self.assertTrue(u2.check_password("OldPassword123!@#"))

    def test_ensure_superuser_command(self):
        """ensure_superuser creates a superuser from env vars and is idempotent."""
        import os
        from unittest.mock import patch
        from django.core.management import call_command

        env_vars = {
            "DJANGO_SUPERUSER_USERNAME": "auto_admin",
            "DJANGO_SUPERUSER_EMAIL": "auto_admin@example.com",
            "DJANGO_SUPERUSER_PASSWORD": "ComplexPass123!@#",
        }
        with patch.dict(os.environ, env_vars):
            call_command("ensure_superuser")
            admin = User.objects.get(username="auto_admin")
            self.assertTrue(admin.is_superuser)
            self.assertTrue(admin.is_staff)
            self.assertEqual(admin.role, User.Role.ADMIN)

            # Calling again should be a safe no-op
            call_command("ensure_superuser")
            self.assertEqual(
                User.objects.filter(username="auto_admin").count(), 1)

        # Even if env vars change to a different username/email/password, existing superuser is untouched
        with patch.dict(
                os.environ, {
                    "DJANGO_SUPERUSER_USERNAME": "another_admin",
                    "DJANGO_SUPERUSER_EMAIL": "another@example.com",
                    "DJANGO_SUPERUSER_PASSWORD": "DifferentPass123!@#",
                }):
            call_command("ensure_superuser")
            self.assertFalse(
                User.objects.filter(username="another_admin").exists())
            admin.refresh_from_db()
            self.assertEqual(admin.email, "auto_admin@example.com")
            self.assertTrue(admin.check_password("ComplexPass123!@#"))

    def test_custom_404_and_500_views(self):
        """Custom 400, 404, and 500 error handlers render non-empty responses with proper status codes."""
        from django.test import RequestFactory
        from home.views import custom_400_view, custom_500_view

        req_400 = RequestFactory().get("/trigger-400/")
        resp_400 = custom_400_view(req_400)
        self.assertEqual(resp_400.status_code, 400)
        self.assertIn(b"Bad Request", resp_400.content)

        resp_404 = self.client.get("/this-page-does-not-exist-404/")
        self.assertEqual(resp_404.status_code, 404)
        self.assertContains(resp_404, "Page Not Found", status_code=404)

        req = RequestFactory().get("/trigger-500/")
        resp_500 = custom_500_view(req)
        self.assertEqual(resp_500.status_code, 500)
        self.assertIn(b"Something Went Wrong", resp_500.content)

    def test_contact_form_submission_and_validation(self):
        """Contact page saves valid ContactMessage and rejects invalid input."""
        from home.models import ContactMessage

        contact_url = reverse("home:contact-us")

        # Invalid short message
        resp_bad = self.client.post(
            contact_url, {
                "name": "Jane Doe",
                "email": "jane@example.com",
                "category": ContactMessage.Category.SUPPORT,
                "message": "Hi",
            })
        self.assertEqual(resp_bad.status_code, 200)
        self.assertEqual(ContactMessage.objects.count(), 0)

        # Valid submission
        resp_ok = self.client.post(
            contact_url, {
                "name": "Jane Doe",
                "email": "jane@example.com",
                "category": ContactMessage.Category.SUPPORT,
                "message": "Need help with exam timer sync.",
            })
        self.assertRedirects(resp_ok, contact_url)
        msg = ContactMessage.objects.get()
        self.assertEqual(msg.name, "Jane Doe")
        self.assertEqual(msg.category, ContactMessage.Category.SUPPORT)
        self.assertEqual(msg.status, ContactMessage.Status.NEW)


class StudentDashboardTests(TestCase):

    def setUp(self):
        self.client = Client()
        self.student = User.objects.create_user(username="dashboard_student",
                                                password="ComplexPass123!@#",
                                                role=User.Role.STUDENT)
        self.other_student = User.objects.create_user(
            username="other_student",
            password="ComplexPass123!@#",
            role=User.Role.STUDENT)
        self.teacher = User.objects.create_user(username="dash_teacher",
                                                password="ComplexPass123!@#",
                                                role=User.Role.TEACHER)

        from exam.models import Exam, Question, Option, Participant, ParticipantAnswer
        self.exam = Exam.objects.create(title="Science Assessment",
                                        duration=45,
                                        marks_per_question=5.0,
                                        negative_marks=1.0,
                                        created_by=self.teacher,
                                        is_active=True)

        self.q1 = Question.objects.create(
            exam=self.exam,
            text="What is H2O?",
            explanation="H2O is the chemical formula for water.",
            order=1)
        self.opt1_correct = Option.objects.create(question=self.q1,
                                                  text="Water",
                                                  is_correct=True)
        self.opt2_wrong = Option.objects.create(question=self.q1,
                                                text="Oxygen",
                                                is_correct=False)

        self.participant = Participant.objects.create(user=self.student,
                                                      exam=self.exam,
                                                      is_submitted=True,
                                                      score=5.0,
                                                      total_correct=1,
                                                      total_wrong=0,
                                                      total_unanswered=0)
        ParticipantAnswer.objects.create(participant=self.participant,
                                         question=self.q1,
                                         selected_option=self.opt1_correct)

    def test_dashboard_requires_login(self):
        """Unauthenticated user is redirected to login."""
        dashboard_url = reverse("home:student-dashboard")
        response = self.client.get(dashboard_url)
        self.assertEqual(response.status_code, 302)

    def test_dashboard_kpis_and_history_rendered(self):
        """Authenticated student sees their completed exams, accuracy, and score stats."""
        self.client.login(username="dashboard_student",
                          password="ComplexPass123!@#")
        dashboard_url = reverse("home:student-dashboard")
        response = self.client.get(dashboard_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Science Assessment")
        self.assertEqual(response.context["total_exams"], 1)
        self.assertEqual(response.context["total_correct"], 1)
        self.assertEqual(response.context["accuracy_rate"], 100.0)

    def test_exam_detail_explanations_rendered(self):
        """Student exam review displays question text, explanation, and correct answer badge."""
        self.client.login(username="dashboard_student",
                          password="ComplexPass123!@#")
        detail_url = reverse(
            "home:exam-detail",
            kwargs={"participant_uuid": self.participant.uuid})
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "What is H2O?")
        self.assertContains(response, "H2O is the chemical formula for water.")
        self.assertContains(response, "Correct")

    def test_student_cannot_view_another_students_exam_detail(self):
        """A student cannot access another student's exam review page, nor guess integer IDs."""
        self.client.login(username="other_student",
                          password="ComplexPass123!@#")
        detail_url = reverse(
            "home:exam-detail",
            kwargs={"participant_uuid": self.participant.uuid})
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, 404)

        # Numeric ID URLs are rejected
        numeric_resp = self.client.get(f"/dashboard/{self.participant.pk}/")
        self.assertEqual(numeric_resp.status_code, 404)

    def test_dashboard_active_session_and_available_exams(self):
        """Dashboard surfaces in-progress exam sessions and available exams with attempt counts."""
        from exam.models import Exam, Participant

        active_exam = Exam.objects.create(
            title="Physics Midterm",
            duration=45,
            marks_per_question=2.0,
            max_attempts=3,
            is_active=True,
        )
        Participant.objects.create(
            user=self.student,
            exam=active_exam,
            attempt_number=1,
            is_submitted=False,
        )
        self.client.login(username="dashboard_student",
                          password="ComplexPass123!@#")
        response = self.client.get(reverse("home:student-dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["active_sessions"]), 1)
        self.assertContains(response, "Resume Exam")
        self.assertContains(response, "Physics Midterm")
        self.assertContains(response, "Available Exams")

    def test_dashboard_search_filter_and_trend_points(self):
        """Dashboard supports exam title search and computes percentage trend points."""
        self.client.login(username="dashboard_student",
                          password="ComplexPass123!@#")
        dashboard_url = reverse("home:student-dashboard")

        resp_match = self.client.get(f"{dashboard_url}?q=Science")
        self.assertEqual(resp_match.status_code, 200)
        self.assertContains(resp_match, "Science Assessment")
        self.assertEqual(resp_match.context["best_percentage"], 100.0)
        self.assertEqual(len(resp_match.context["trend_points"]), 1)

        resp_miss = self.client.get(f"{dashboard_url}?q=NonExistentExam")
        self.assertEqual(resp_miss.status_code, 200)
        self.assertContains(resp_miss, "No matching exams found")

    def test_admin_can_view_student_dashboard_and_exam_detail(self):
        """Admins can inspect any student's dashboard via ?student_id= and view their exam detail."""
        User.objects.create_superuser(
            username="dash_admin",
            email="dash_admin@example.com",
            password="ComplexPass123!@#",
        )
        self.client.login(username="dash_admin", password="ComplexPass123!@#")

        dash_resp = self.client.get(
            f"{reverse('home:student-dashboard')}?student_id={self.student.pk}"
        )
        self.assertEqual(dash_resp.status_code, 200)
        self.assertContains(dash_resp, "Inspecting dashboard for")
        self.assertContains(dash_resp, "dashboard_student")
        self.assertContains(dash_resp, "Science Assessment")

        detail_resp = self.client.get(
            reverse("home:exam-detail",
                    kwargs={"participant_uuid": self.participant.uuid}))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, "What is H2O?")
        self.assertContains(detail_resp, "Student: dashboard_student")

    def test_seo_endpoints_and_favicon_tags(self):
        """Public SEO endpoints (/robots.txt, /sitemap.xml, /favicon.ico) and meta tags work."""
        home_resp = self.client.get(reverse("home:homepage"))
        self.assertEqual(home_resp.status_code, 200)
        self.assertContains(home_resp, "favicon.svg")
        self.assertContains(home_resp, 'rel="canonical"')
        self.assertContains(home_resp, 'property="og:title"')

        robots_resp = self.client.get(reverse("robots_txt"))
        self.assertEqual(robots_resp.status_code, 200)
        self.assertContains(robots_resp, "Sitemap:")
        self.assertContains(robots_resp, "Disallow: /admin/")

        sitemap_resp = self.client.get(reverse("sitemap_xml"))
        self.assertEqual(sitemap_resp.status_code, 200)
        self.assertEqual(sitemap_resp["Content-Type"], "application/xml")
        self.assertContains(sitemap_resp, "<urlset")

        fav_resp = self.client.get("/favicon.ico")
        self.assertEqual(fav_resp.status_code, 301)


class XForwardedForSecurityTests(TestCase):

    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username="xff_victim",
            password="ComplexPass123!@#",
            role=User.Role.STUDENT,
        )

    def test_xff_spoofing_ignored_from_untrusted_peer(self):
        """Direct clients cannot spoof X-Forwarded-For or X-Real-IP when REMOTE_ADDR is untrusted."""
        from django.test import RequestFactory
        from home.utils import get_client_ip

        rf = RequestFactory()
        req = rf.get(
            "/admin/",
            REMOTE_ADDR="198.51.100.10",
            HTTP_X_FORWARDED_FOR="127.0.0.1, 10.0.0.1",
            HTTP_X_REAL_IP="127.0.0.1",
        )
        self.assertEqual(get_client_ip(req), "198.51.100.10")

    def test_xff_rightmost_untrusted_ip_selected_and_invalid_rejected(self):
        """Behind a trusted proxy, rightmost untrusted valid IP is used and log-poisoning strings are ignored."""
        from django.test import RequestFactory
        from home.utils import get_client_ip

        rf = RequestFactory()
        req = rf.get(
            "/login/",
            REMOTE_ADDR="127.0.0.1",
            HTTP_X_FORWARDED_FOR=
            "127.0.0.1, evil-poison\nFAKE LOG, 203.0.113.50, 127.0.0.1",
        )
        self.assertEqual(get_client_ip(req), "203.0.113.50")

    def test_login_rate_limit_cannot_be_bypassed_by_rotating_xff(self):
        """Rotating X-Forwarded-For headers cannot bypass login brute-force throttling."""
        login_url = reverse("home:login")
        for i in range(10):
            resp = self.client.post(
                login_url,
                {
                    "username": "xff_victim",
                    "password": "WrongPassword!"
                },
                REMOTE_ADDR="198.51.100.25",
                HTTP_X_FORWARDED_FOR=f"10.0.0.{i + 1}",
            )
            self.assertEqual(resp.status_code, 200)

        blocked_resp = self.client.post(
            login_url,
            {
                "username": "xff_victim",
                "password": "WrongPassword!"
            },
            REMOTE_ADDR="198.51.100.25",
            HTTP_X_FORWARDED_FOR="10.0.0.99",
        )
        self.assertContains(blocked_resp, "Too many failed login attempts")

    def test_admin_account_blocked_from_security_reset_enumeration(self):
        """Privileged accounts cannot be enumerated or reset via security-question password reset."""
        admin_user = User.objects.create_superuser(
            username="secret_admin",
            email="secret_admin@example.com",
            password="ComplexPass123!@#",
        )
        admin_user.security_question = "pet"
        admin_user.set_security_answer("Fluffy")
        admin_user.save()

        reset_url = reverse("home:reset-password")
        resp = self.client.post(reset_url, {
            "step": "1",
            "username": "secret_admin"
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(
            resp, "Account not found or password recovery is not configured")
        self.assertNotIn("reset_username", self.client.session)

    def test_password_reset_step1_is_rate_limited(self):
        """Step 1 username lookup on /reset-password/ is rate-limited per IP."""
        reset_url = reverse("home:reset-password")
        for i in range(10):
            resp = self.client.post(
                reset_url,
                {
                    "step": "1",
                    "username": f"probe_{i}"
                },
                REMOTE_ADDR="198.51.100.77",
            )
            self.assertEqual(resp.status_code, 200)

        blocked = self.client.post(
            reset_url,
            {
                "step": "1",
                "username": "probe_11"
            },
            REMOTE_ADDR="198.51.100.77",
        )
        self.assertContains(blocked, "Too many password reset requests")

    def test_robots_txt_hides_custom_admin_url(self):
        """Custom ADMIN_URL is never leaked in robots.txt."""
        from django.test import override_settings

        with override_settings(ADMIN_URL="secret-admin-portal/"):
            resp = self.client.get(reverse("robots_txt"))
            self.assertEqual(resp.status_code, 200)
            self.assertNotContains(resp, "secret-admin-portal")
            self.assertNotContains(resp, "/admin/")

    def test_revision_bank_and_profile_update(self):
        """Revision bank shows only submitted missed questions, and profile updates require current password."""
        self.client.login(username="xff_victim", password="ComplexPass123!@#")

        rev_resp = self.client.get(reverse("home:revision-mode"))
        self.assertEqual(rev_resp.status_code, 200)

        profile_url = reverse("home:profile")
        bad_resp = self.client.post(
            profile_url,
            {
                "email": "new@example.com",
                "current_password": "WrongPassword!"
            },
            follow=True,
        )
        self.assertContains(bad_resp, "Current password is incorrect")

        ok_resp = self.client.post(
            profile_url,
            {
                "email": "updated_xff@gmail.com",
                "current_password": "ComplexPass123!@#"
            },
            follow=True,
        )
        self.assertEqual(ok_resp.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "updated_xff@gmail.com")

    def test_generate_secret_key_command(self):
        """generate-secret-key management command outputs a 64+ char .env-safe key."""
        from io import StringIO
        from django.core.management import call_command
        from django.core.management.base import CommandError

        out = StringIO()
        call_command("generate-secret-key", stdout=out)
        key = out.getvalue().strip()
        self.assertEqual(len(key), 64)
        self.assertNotIn("#", key)
        self.assertNotIn("$", key)

        env_out = StringIO()
        call_command("generate-secret-key",
                     "--env",
                     "--length",
                     "72",
                     stdout=env_out)
        self.assertTrue(env_out.getvalue().strip().startswith("SECRET_KEY="))
        self.assertEqual(len(env_out.getvalue().strip()),
                         len("SECRET_KEY=") + 72)

        with self.assertRaises(CommandError):
            call_command("generate-secret-key", "--length", "20")


class TrustedEmailDomainTests(TestCase):
    """Tests for home.email_policy trusted email domain enforcement."""

    def test_email_policy_allows_trusted_and_institutional_domains(self):
        from django.test import override_settings
        from home.email_policy import is_trusted_email_domain

        self.assertTrue(is_trusted_email_domain("Student@Gmail.com"))
        self.assertTrue(is_trusted_email_domain("prof@mit.edu"))
        self.assertTrue(is_trusted_email_domain("alice@iitb.ac.in"))
        self.assertFalse(
            is_trusted_email_domain("spammer@disposable-temp.xyz"))
        self.assertFalse(is_trusted_email_domain("invalid@edu"))
        self.assertFalse(is_trusted_email_domain("not-an-email"))
        self.assertFalse(is_trusted_email_domain("student@gm\u0430il.com"))

        with override_settings(TRUSTED_EMAIL_DOMAINS=["company.com"]):
            self.assertTrue(is_trusted_email_domain("hr@company.com"))
            self.assertFalse(is_trusted_email_domain("user@gmail.com"))

    def test_registration_rejects_untrusted_email_domain(self):
        resp = self.client.post(
            reverse("home:register"), {
                "username": "untrusted_student",
                "email": "temp@mailinator.com",
                "security_question": User.SecurityQuestion.PET,
                "security_answer": "Rex",
                "password1": "ComplexPass123!@#",
                "password2": "ComplexPass123!@#",
            })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Temporary or disposable email addresses are not allowed")
        self.assertFalse(
            User.objects.filter(username="untrusted_student").exists())

        untrusted_resp = self.client.post(
            reverse("home:register"), {
                "username": "untrusted_student_2",
                "email": "user@custom-untrusted-domain.org",
                "security_question": User.SecurityQuestion.PET,
                "security_answer": "Rex",
                "password1": "ComplexPass123!@#",
                "password2": "ComplexPass123!@#",
            })
        self.assertEqual(untrusted_resp.status_code, 200)
        self.assertContains(untrusted_resp, "trusted email provider")
        self.assertFalse(
            User.objects.filter(username="untrusted_student_2").exists())

    def test_profile_update_rejects_untrusted_email_domain(self):
        user = User.objects.create_user(
            username="trusted_user",
            email="trusted@gmail.com",
            password="ComplexPass123!@#",
        )
        self.client.force_login(user)
        resp = self.client.post(
            reverse("home:profile"),
            {
                "email": "bad@tempmail.xyz",
                "current_password": "ComplexPass123!@#"
            },
            follow=True,
        )
        self.assertContains(resp, "trusted email provider")
        user.refresh_from_db()
        self.assertEqual(user.email, "trusted@gmail.com")

    def test_temp_email_blocked_even_if_in_allowlist(self):
        from django.core.exceptions import ValidationError
        from django.test import override_settings
        from home.email_policy import is_temp_email, validate_trusted_email_domain

        self.assertTrue(is_temp_email("user@mailinator.com"))
        self.assertTrue(is_temp_email("user@10minutemail.com"))
        self.assertFalse(is_temp_email("user@gmail.com"))

        with override_settings(TRUSTED_EMAIL_DOMAINS=["mailinator.com"]):
            with self.assertRaises(ValidationError):
                validate_trusted_email_domain("user@mailinator.com")


class GoogleOAuthTests(TestCase):
    """Tests for Google OAuth 2.0 login initiation and callback verification."""

    def test_google_login_disabled_redirects_to_login(self):
        from django.test import override_settings

        with override_settings(GOOGLE_OAUTH_CLIENT_ID="", GOOGLE_OAUTH_CLIENT_SECRET=""):
            resp = self.client.get(reverse("home:google-login"))
            self.assertRedirects(resp, reverse("home:login"))

    def test_google_login_redirects_to_google_when_configured(self):
        from django.test import override_settings

        with override_settings(
            GOOGLE_OAUTH_CLIENT_ID="test-client-id",
            GOOGLE_OAUTH_CLIENT_SECRET="test-client-secret",
        ):
            resp = self.client.get(reverse("home:google-login"))
            self.assertEqual(resp.status_code, 302)
            self.assertTrue(resp["Location"].startswith("https://accounts.google.com/o/oauth2/v2/auth?"))
            self.assertIn("state=", resp["Location"])
            self.assertIn("nonce=", resp["Location"])

    def test_google_callback_rejects_bad_state_and_logs_in_verified_user(self):
        from unittest.mock import MagicMock, patch
        from django.test import override_settings

        with override_settings(
            GOOGLE_OAUTH_CLIENT_ID="test-client-id",
            GOOGLE_OAUTH_CLIENT_SECRET="test-client-secret",
        ):
            # Bad state rejected
            bad_resp = self.client.get(
                reverse("home:google-callback"),
                {"state": "wrong-state", "code": "abc"},
            )
            self.assertRedirects(bad_resp, reverse("home:login"))

            # Valid state + verified Google token creates student and logs in
            session = self.client.session
            session["google_oauth_state"] = "valid-state"
            session["google_oauth_nonce"] = "valid-nonce"
            session.save()

            mock_token_resp = MagicMock()
            mock_token_resp.ok = True
            mock_token_resp.json.return_value = {"id_token": "fake-jwt"}

            mock_idinfo = {
                "email": "oauth_student@gmail.com",
                "email_verified": True,
                "nonce": "valid-nonce",
                "name": "OAuth Student",
                "given_name": "OAuth",
                "family_name": "Student",
            }

            with patch("home.views.google_oauth.requests.post", return_value=mock_token_resp), \
                 patch("home.views.google_oauth.google_id_token.verify_oauth2_token", return_value=mock_idinfo):
                ok_resp = self.client.get(
                    reverse("home:google-callback"),
                    {"state": "valid-state", "code": "auth-code"},
                )
            self.assertRedirects(ok_resp, reverse("home:student-dashboard"))
            created_user = User.objects.get(email="oauth_student@gmail.com")
            self.assertEqual(created_user.role, User.Role.STUDENT)
            self.assertFalse(created_user.has_usable_password())

    def test_delete_account_removes_all_user_data(self):
        from exam.models import Exam, Participant
        from home.models import ContactMessage

        student = User.objects.create_user(
            username="delete_me",
            email="delete_me@gmail.com",
            password="ComplexPass123!@#",
        )
        exam = Exam.objects.create(title="Delete Test Exam", duration=10)
        Participant.objects.create(user=student, exam=exam, is_submitted=True, score=1.0)
        ContactMessage.objects.create(
            user=student,
            name="Delete Me",
            email="delete_me@gmail.com",
            message="Help!",
        )

        self.client.force_login(student)
        # Wrong confirmation rejected
        bad_resp = self.client.post(
            reverse("home:delete-account"),
            {"confirm_delete": "NO", "current_password": "ComplexPass123!@#"},
            follow=True,
        )
        self.assertContains(bad_resp, "type DELETE")
        self.assertTrue(User.objects.filter(pk=student.pk).exists())

        # Valid deletion removes user, participant, and contact messages
        ok_resp = self.client.post(
            reverse("home:delete-account"),
            {"confirm_delete": "DELETE", "current_password": "ComplexPass123!@#"},
            follow=True,
        )
        self.assertContains(ok_resp, "permanently deleted")
        self.assertFalse(User.objects.filter(pk=student.pk).exists())
        self.assertFalse(Participant.objects.filter(exam=exam).exists())
        self.assertFalse(ContactMessage.objects.filter(email="delete_me@gmail.com").exists())

    def test_oauth_user_can_customize_name_and_username_without_password(self):
        oauth_user = User.objects.create_user(
            username="google_raw_name",
            email="oauth_custom@gmail.com",
        )
        oauth_user.set_unusable_password()
        oauth_user.save()

        self.client.force_login(oauth_user)
        resp = self.client.post(
            reverse("home:profile"),
            {
                "username": "custom_student_99",
                "first_name": "Aarav",
                "last_name": "Sharma",
                "email": "oauth_custom@gmail.com",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Profile settings updated successfully.")
        oauth_user.refresh_from_db()
        self.assertEqual(oauth_user.username, "custom_student_99")
        self.assertEqual(oauth_user.first_name, "Aarav")
        self.assertEqual(oauth_user.last_name, "Sharma")

    def test_group_admin_site_permission_syncs_is_staff(self):
        from django.contrib.auth.models import Group, Permission

        student = User.objects.create_user(
            username="promoted_teacher",
            email="teacher_promo@gmail.com",
            password="ComplexPass123!@#",
            role=User.Role.STUDENT,
        )
        self.assertFalse(student.is_staff)

        group = Group.objects.create(name="Moderators")
        perm = Permission.objects.get(
            codename="access_admin_site",
            content_type__app_label="home",
        )
        group.permissions.add(perm)
        student.groups.add(group)

        student.refresh_from_db()
        self.assertTrue(student.is_staff)

        # Removing the permission from the group revokes is_staff
        group.permissions.remove(perm)
        student.refresh_from_db()
        self.assertFalse(student.is_staff)

    def test_non_superuser_cannot_edit_superuser_or_escalate_privileges(self):
        from django.contrib.auth.models import Group, Permission

        superuser = User.objects.create_superuser(
            username="root_admin",
            email="rootadmin@gmail.com",
            password="ComplexPass123!@#",
        )
        mod = User.objects.create_user(
            username="user_mod",
            email="usermod@gmail.com",
            password="ComplexPass123!@#",
            role=User.Role.STUDENT,
        )
        mod_group = Group.objects.create(name="User Moderators")
        mod_group.permissions.set(
            Permission.objects.filter(codename__in=["access_admin_site", "view_user", "change_user"])
        )
        mod.groups.add(mod_group)

        client = Client()
        client.login(username="user_mod", password="ComplexPass123!@#")

        # Cannot POST/modify superuser record
        self.assertEqual(
            client.post(
                reverse("admin:home_user_change", args=[superuser.pk]),
                {"username": "hacked"},
            ).status_code,
            403,
        )
        # Privilege fields are read-only on own/other non-superuser change page
        own_change = client.get(reverse("admin:home_user_change", args=[mod.pk]))
        self.assertEqual(own_change.status_code, 200)
        self.assertNotContains(own_change, 'name="is_superuser"')
        self.assertNotContains(own_change, 'name="role"')

    def test_delete_superuser_prompts_and_supports_keep_or_delete_all_exams(self):
        from exam.models import Exam, Question

        acting_super = User.objects.create_superuser(
            username="acting_super",
            email="actingsuper@gmail.com",
            password="ComplexPass123!@#",
        )
        super_keep = User.objects.create_superuser(
            username="super_keep",
            email="superkeep@gmail.com",
            password="ComplexPass123!@#",
        )
        super_wipe = User.objects.create_superuser(
            username="super_wipe",
            email="superwipe@gmail.com",
            password="ComplexPass123!@#",
        )

        kept_exam = Exam.objects.create(title="Kept Exam", duration=10, created_by=super_keep)
        Question.objects.create(exam=kept_exam, text="Kept Q1?")

        wiped_exam = Exam.objects.create(title="Wiped Exam", duration=10, created_by=super_wipe)
        Question.objects.create(exam=wiped_exam, text="Wiped Q1?")

        client = Client()
        client.login(username="acting_super", password="ComplexPass123!@#")

        # GET confirmation page asks whether to keep or delete all
        get_resp = client.get(reverse("admin:home_user_delete", args=[super_keep.pk]))
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, "Delete account only")
        self.assertContains(get_resp, "Delete account AND all related exams")

        # POST keep -> deletes user, keeps exam & question
        client.post(
            reverse("admin:home_user_delete", args=[super_keep.pk]),
            {"delete_exams_mode": "keep"},
        )
        self.assertFalse(User.objects.filter(pk=super_keep.pk).exists())
        kept_exam.refresh_from_db()
        self.assertIsNone(kept_exam.created_by)
        self.assertTrue(Question.objects.filter(exam=kept_exam).exists())

        # POST delete_all -> deletes user AND exam & question
        client.post(
            reverse("admin:home_user_delete", args=[super_wipe.pk]),
            {"delete_exams_mode": "delete_all"},
        )
        self.assertFalse(User.objects.filter(pk=super_wipe.pk).exists())
        self.assertFalse(Exam.objects.filter(pk=wiped_exam.pk).exists())
