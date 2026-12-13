import json
from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.utils import timezone

from exam.models import Exam, Question, Option, Participant, ParticipantAnswer

User = get_user_model()


class ExamLogicAndScoringTests(TestCase):

    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(username="exam_taker",
                                             password="ComplexPass123!@#",
                                             role=User.Role.STUDENT)
        self.client.login(username="exam_taker", password="ComplexPass123!@#")

        # Create teacher and exam
        self.teacher = User.objects.create_user(username="teacher1",
                                                password="ComplexPass123!@#",
                                                role=User.Role.TEACHER)
        self.exam = Exam.objects.create(title="Python Fundamentals",
                                        duration=30,
                                        marks_per_question=2.0,
                                        negative_marks=0.5,
                                        created_by=self.teacher,
                                        is_active=True)

        # Create 3 questions with options
        # Q1: Correct is Opt1
        self.q1 = Question.objects.create(exam=self.exam,
                                          text="What is Python?",
                                          order=1)
        self.opt1_q1 = Option.objects.create(question=self.q1,
                                             text="Programming Language",
                                             is_correct=True)
        self.opt2_q1 = Option.objects.create(question=self.q1,
                                             text="Snake",
                                             is_correct=False)

        # Q2: Correct is Opt1
        self.q2 = Question.objects.create(exam=self.exam,
                                          text="Is Python typed?",
                                          order=2)
        self.opt1_q2 = Option.objects.create(question=self.q2,
                                             text="Dynamically typed",
                                             is_correct=True)
        self.opt2_q2 = Option.objects.create(question=self.q2,
                                             text="Not typed",
                                             is_correct=False)

        # Q3: Correct is Opt1
        self.q3 = Question.objects.create(exam=self.exam,
                                          text="Keyword for functions?",
                                          order=3)
        self.opt1_q3 = Option.objects.create(question=self.q3,
                                             text="def",
                                             is_correct=True)
        self.opt2_q3 = Option.objects.create(question=self.q3,
                                             text="function",
                                             is_correct=False)

    def test_participant_calculate_score_direct(self):
        """Test Participant.calculate_score() accuracy for correct, wrong, and unanswered questions."""
        participant = Participant.objects.create(user=self.user,
                                                 exam=self.exam)

        # Answer Q1 correctly
        ParticipantAnswer.objects.create(participant=participant,
                                         question=self.q1,
                                         selected_option=self.opt1_q1)
        # Answer Q2 incorrectly
        ParticipantAnswer.objects.create(participant=participant,
                                         question=self.q2,
                                         selected_option=self.opt2_q2)
        # Q3 left with no option selected (unanswered placeholder)
        ParticipantAnswer.objects.create(participant=participant,
                                         question=self.q3,
                                         selected_option=None)

        participant.calculate_score()
        participant.refresh_from_db()

        self.assertEqual(participant.total_correct, 1)
        self.assertEqual(participant.total_wrong, 1)
        self.assertEqual(participant.total_unanswered, 1)
        # Score = (1 * 2.0) - (1 * 0.5) = 1.5
        self.assertEqual(participant.score, 1.5)

    def test_start_exam_and_answer_flow(self):
        """Test starting exam, auto-saving answer, and final submission."""
        start_url = reverse("exam:start_exam",
                            kwargs={"exam_uuid": self.exam.uuid})
        response = self.client.get(start_url)
        self.assertEqual(response.status_code, 200)

        participant = Participant.objects.get(user=self.user, exam=self.exam)
        self.assertFalse(participant.is_submitted)
        self.assertEqual(
            ParticipantAnswer.objects.filter(participant=participant).count(),
            3)

        # Save single answer via AJAX
        save_url = reverse("exam:save_answer")
        save_resp = self.client.post(save_url,
                                     data=json.dumps({
                                         "participant_id":
                                         str(participant.uuid),
                                         "question_id":
                                         self.q1.pk,
                                         "selected_option":
                                         self.opt1_q1.pk
                                     }),
                                     content_type="application/json")
        self.assertEqual(save_resp.status_code, 200)
        self.assertEqual(save_resp.json().get("message"), "saved")

        # Submit full exam via AJAX
        submit_url = reverse("exam:submit_exam")
        submit_resp = self.client.post(
            submit_url,
            data=json.dumps({
                "participant_id": str(participant.uuid),
                "answers": {
                    str(self.q1.pk): self.opt1_q1.pk,  # correct: +2.0
                    str(self.q2.pk): self.opt2_q2.pk,  # wrong: -0.5
                    # Q3 not answered
                }
            }),
            content_type="application/json")
        self.assertEqual(submit_resp.status_code, 200)
        data = submit_resp.json()
        self.assertEqual(data.get("message"), "submitted")
        self.assertEqual(data.get("score"), 1.5)
        self.assertEqual(data.get("attempted"), 2)

        participant.refresh_from_db()
        self.assertTrue(participant.is_submitted)
        self.assertEqual(participant.total_correct, 1)
        self.assertEqual(participant.total_wrong, 1)
        self.assertEqual(participant.total_unanswered, 1)
        self.assertEqual(participant.score, 1.5)

        # Verify Result Page loads and shows answers
        result_url = reverse("exam:result_page",
                             kwargs={"participant_uuid": participant.uuid})
        result_resp = self.client.get(result_url)
        self.assertEqual(result_resp.status_code, 200)
        self.assertContains(result_resp, "1.5")

    def test_auto_submit_with_suspicious_activity_reason(self):
        """Auto-submitting due to inspect mode or tab switch sets reason warning and submits exam."""
        participant = Participant.objects.create(user=self.user,
                                                 exam=self.exam)
        ParticipantAnswer.objects.create(participant=participant,
                                         question=self.q1)
        ParticipantAnswer.objects.create(participant=participant,
                                         question=self.q2)
        ParticipantAnswer.objects.create(participant=participant,
                                         question=self.q3)

        submit_url = reverse("exam:submit_exam")
        reason_msg = "Developer tools / inspect mode shortcut detected."
        submit_resp = self.client.post(submit_url,
                                       data=json.dumps({
                                           "participant_id":
                                           str(participant.uuid),
                                           "answers": {},
                                           "reason":
                                           reason_msg
                                       }),
                                       content_type="application/json")
        self.assertEqual(submit_resp.status_code, 200)
        participant.refresh_from_db()
        self.assertTrue(participant.is_submitted)

        # Check that result page loads and shows the warning message
        result_url = reverse("exam:result_page",
                             kwargs={"participant_uuid": participant.uuid})
        result_resp = self.client.get(result_url)
        self.assertEqual(result_resp.status_code, 200)
        self.assertContains(result_resp, reason_msg)

    def test_result_page_blocked_before_submission(self):
        """Students must not be able to view correct answers on ResultPageView before submitting."""
        participant = Participant.objects.create(user=self.user,
                                                 exam=self.exam)
        result_url = reverse("exam:result_page",
                             kwargs={"participant_uuid": participant.uuid})
        response = self.client.get(result_url)
        self.assertEqual(response.status_code, 404)

    def test_save_answer_rejected_after_time_expired(self):
        """SaveAnswerView must reject answers after exam duration has elapsed."""
        from datetime import timedelta
        participant = Participant.objects.create(user=self.user,
                                                 exam=self.exam)
        Participant.objects.filter(pk=participant.pk).update(
            started_at=timezone.now() - timedelta(minutes=31))

        save_url = reverse("exam:save_answer")
        response = self.client.post(
            save_url,
            data=json.dumps({
                "participant_id": str(participant.uuid),
                "question_id": self.q1.pk,
                "selected_option": self.opt1_q1.pk,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json().get("error"), "Time expired")

    def test_start_exam_calculates_score_when_time_expired(self):
        """Refreshing StartExamView after time expires must finalize submission AND calculate score."""
        from datetime import timedelta
        participant = Participant.objects.create(user=self.user,
                                                 exam=self.exam)
        ParticipantAnswer.objects.create(
            participant=participant,
            question=self.q1,
            selected_option=self.opt1_q1,
        )
        Participant.objects.filter(pk=participant.pk).update(
            started_at=timezone.now() - timedelta(minutes=31))

        start_url = reverse("exam:start_exam",
                            kwargs={"exam_uuid": self.exam.uuid})
        response = self.client.get(start_url)
        self.assertEqual(response.status_code, 302)

        participant.refresh_from_db()
        self.assertTrue(participant.is_submitted)
        self.assertEqual(participant.total_correct, 1)
        self.assertEqual(participant.score, 2.0)

    def test_unfold_admin_pages_render(self):
        """Verify Unfold admin dashboard, changelists, and CSV import page render cleanly."""
        admin_user = User.objects.create_superuser(
            username="admin_unfold",
            email="admin@example.com",
            password="ComplexPass123!@#",
        )
        admin_client = Client()
        admin_client.login(username="admin_unfold",
                           password="ComplexPass123!@#")

        for url_name in [
                "admin:index",
                "admin:exam_exam_changelist",
                "admin:exam_question_changelist",
                "admin:exam_participant_changelist",
                "admin:home_user_changelist",
                "admin:import_questions_csv",
        ]:
            resp = admin_client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200,
                             f"Failed rendering {url_name}")

        # Verify new admin dashboard panels and environment badge
        index_resp = admin_client.get(reverse("admin:index"))
        self.assertContains(index_resp, "Live Active Sessions")
        self.assertContains(index_resp, "Flagged Proctoring Attempts")

        # Verify custom Group permissions matrix renders and saves
        from django.contrib.auth.models import Group, Permission
        group_add_url = reverse("admin:auth_group_add")
        group_resp = admin_client.get(group_add_url)
        self.assertEqual(group_resp.status_code, 200)
        self.assertContains(group_resp, "Filter models or permissions...")
        self.assertContains(group_resp, "View Only")

        perm = Permission.objects.filter(codename="view_exam").first()
        create_resp = admin_client.post(
            group_add_url,
            {
                "name": "Invigilators",
                "permissions": [str(perm.pk)]
            },
            follow=True,
        )
        self.assertEqual(create_resp.status_code, 200)
        grp = Group.objects.get(name="Invigilators")
        self.assertTrue(grp.permissions.filter(pk=perm.pk).exists())

    def test_admin_exam_clone_and_export_csv(self):
        """Admins can clone an exam with its questions/options and export per-exam CSV."""
        User.objects.create_superuser(
            username="admin_cloner",
            email="cloner@example.com",
            password="ComplexPass123!@#",
        )
        admin_client = Client()
        admin_client.login(username="admin_cloner",
                           password="ComplexPass123!@#")

        # Clone exam via changelist action
        resp = admin_client.post(
            reverse("admin:exam_exam_changelist"),
            {
                "action": "clone_selected_exams",
                "_selected_action": [str(self.exam.pk)]
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        cloned = Exam.objects.get(title=f"{self.exam.title} (Copy)")
        self.assertFalse(cloned.is_active)
        self.assertEqual(cloned.questions.count(), self.exam.questions.count())

        # Export per-exam CSV
        csv_resp = admin_client.get(
            reverse("admin:export_exam_csv", args=[self.exam.pk]))
        self.assertEqual(csv_resp.status_code, 200)
        self.assertEqual(csv_resp["Content-Type"], "text/csv")

    def test_admin_participant_force_submit_and_proctoring_timeline(self):
        """Admins can force-submit in-progress sessions and inspect formatted proctoring logs."""
        User.objects.create_superuser(
            username="admin_proctor",
            email="proctor@example.com",
            password="ComplexPass123!@#",
        )
        participant = Participant.objects.create(
            user=self.user,
            exam=self.exam,
            warning_count=2,
            proctoring_log=[{
                "timestamp": "2026-12-11T10:00:00Z",
                "reason": "Tab switch"
            }],
        )
        ParticipantAnswer.objects.create(
            participant=participant,
            question=self.q1,
            selected_option=self.opt1_q1,
        )
        admin_client = Client()
        admin_client.login(username="admin_proctor",
                           password="ComplexPass123!@#")

        # Render Participant change page (summary button) and dedicated inspection page
        change_resp = admin_client.get(
            reverse("admin:exam_participant_change", args=[participant.pk]))
        self.assertEqual(change_resp.status_code, 200)
        self.assertContains(change_resp, "Open Full Inspection Page")

        inspect_resp = admin_client.get(
            reverse("admin:exam_participant_inspect", args=[participant.pk]))
        self.assertEqual(inspect_resp.status_code, 200)
        self.assertContains(inspect_resp, "Tab switch")
        self.assertContains(inspect_resp, self.q1.text)

        # Force-submit via action
        action_resp = admin_client.post(
            reverse("admin:exam_participant_changelist"),
            {
                "action": "force_submit_sessions",
                "_selected_action": [str(participant.pk)]
            },
            follow=True,
        )
        self.assertEqual(action_resp.status_code, 200)
        participant.refresh_from_db()
        self.assertTrue(participant.is_submitted)
        self.assertEqual(participant.score, 2.0)

    def test_server_side_proctoring_warnings_persist_and_autosubmit(self):
        """Warnings persist across page refreshes and auto-submit on the 3rd warning."""
        participant = Participant.objects.create(user=self.user,
                                                 exam=self.exam)
        ParticipantAnswer.objects.create(
            participant=participant,
            question=self.q1,
            selected_option=self.opt1_q1,
        )
        warning_url = reverse("exam:record_warning")

        # 1st and 2nd warnings increment count without submitting
        for i in (1, 2):
            resp = self.client.post(
                warning_url,
                data=json.dumps({
                    "participant_id": str(participant.uuid),
                    "reason": "Tab switch"
                }),
                content_type="application/json",
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["warning_count"], i)
            self.assertFalse(resp.json()["auto_submitted"])

        # Refreshing exam page still shows persisted warning_count=2
        start_resp = self.client.get(
            reverse("exam:start_exam", kwargs={"exam_uuid": self.exam.uuid}))
        self.assertEqual(start_resp.status_code, 200)
        self.assertEqual(start_resp.context["initial_warning_count"], 2)

        # 3rd warning auto-submits and calculates score
        resp3 = self.client.post(
            warning_url,
            data=json.dumps({
                "participant_id": str(participant.uuid),
                "reason": "Tab switch"
            }),
            content_type="application/json",
        )
        self.assertEqual(resp3.status_code, 200)
        self.assertTrue(resp3.json()["auto_submitted"])

        participant.refresh_from_db()
        self.assertTrue(participant.is_submitted)
        self.assertEqual(participant.warning_count, 3)
        self.assertEqual(len(participant.proctoring_log), 3)
        self.assertEqual(participant.score, 2.0)

    def test_question_and_option_order_shuffled_per_user_and_stable_on_refresh(
            self):
        """Each user gets a shuffled question & option order that remains stable on refresh."""
        big_exam = Exam.objects.create(
            title="Shuffle Test Exam",
            duration=30,
            created_by=self.teacher,
            is_active=True,
        )
        for i in range(10):
            q = Question.objects.create(exam=big_exam, text=f"Q{i}", order=i)
            for j in range(4):
                Option.objects.create(question=q,
                                      text=f"Q{i}-Opt{j}",
                                      is_correct=(j == 0))

        start_url = reverse("exam:start_exam",
                            kwargs={"exam_uuid": big_exam.uuid})

        # User 1 first load and refresh
        resp_u1_a = self.client.get(start_url)
        resp_u1_b = self.client.get(start_url)
        self.assertEqual(resp_u1_a.status_code, 200)
        q_u1_a = json.loads(resp_u1_a.context["question_ids_json"])
        q_u1_b = json.loads(resp_u1_b.context["question_ids_json"])
        self.assertEqual(q_u1_a, q_u1_b)

        # User 2 load
        user2 = User.objects.create_user(
            username="exam_taker_2",
            password="ComplexPass123!@#",
            role=User.Role.STUDENT,
        )
        client2 = Client()
        client2.login(username="exam_taker_2", password="ComplexPass123!@#")
        resp_u2 = client2.get(start_url)
        self.assertEqual(resp_u2.status_code, 200)
        q_u2 = json.loads(resp_u2.context["question_ids_json"])

        # Same set of question IDs, different order between users
        self.assertEqual({q["id"] for q in q_u1_a}, {q["id"] for q in q_u2})
        self.assertNotEqual([q["id"] for q in q_u1_a], [q["id"] for q in q_u2])

        # Fetch options via GetQuestionView and verify option orders differ across users
        p1 = Participant.objects.get(user=self.user, exam=big_exam)
        p2 = Participant.objects.get(user=user2, exam=big_exam)
        get_q_url = reverse("exam:get_question")

        opts_u1 = {}
        opts_u2 = {}
        for item in q_u1_a:
            r1 = self.client.post(
                get_q_url,
                data=json.dumps({
                    "participant_id": str(p1.uuid),
                    "question_id": item["id"]
                }),
                content_type="application/json",
            )
            r2 = client2.post(
                get_q_url,
                data=json.dumps({
                    "participant_id": str(p2.uuid),
                    "question_id": item["id"]
                }),
                content_type="application/json",
            )
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            opts_u1[item["id"]] = [o["id"] for o in r1.json()["options"]]
            opts_u2[item["id"]] = [o["id"] for o in r2.json()["options"]]

        self.assertTrue(any(opts_u1[qid] != opts_u2[qid] for qid in opts_u1))

    def test_leave_exam_expires_session_and_grades_saved_answers(self):
        """Leaving an exam mid-session expires it permanently and grades saved answers."""
        start_url = reverse("exam:start_exam",
                            kwargs={"exam_uuid": self.exam.uuid})
        self.client.get(start_url)
        participant = Participant.objects.get(user=self.user, exam=self.exam)

        # Save one correct answer
        self.client.post(
            reverse("exam:save_answer"),
            data=json.dumps({
                "participant_id": str(participant.uuid),
                "question_id": self.q1.pk,
                "selected_option": self.opt1_q1.pk,
            }),
            content_type="application/json",
        )

        # Leave exam mid-session
        leave_resp = self.client.post(
            reverse("exam:leave_exam"),
            data=json.dumps({"participant_id": str(participant.uuid)}),
            content_type="application/json",
        )
        self.assertEqual(leave_resp.status_code, 200)
        self.assertEqual(leave_resp.json()["message"], "left")

        participant.refresh_from_db()
        self.assertTrue(participant.is_submitted)
        self.assertEqual(participant.score, 2.0)
        self.assertTrue(
            any("leave exam" in entry["reason"].lower()
                for entry in participant.proctoring_log))

        # Re-entering the exam shows already_submitted
        reenter_resp = self.client.get(start_url)
        self.assertEqual(reenter_resp.status_code, 200)
        self.assertContains(reenter_resp, "Already Submitted Exam")

    def test_csv_import_with_explanation_order_and_sample_download(self):
        """CSV import saves explanation & order, rejects invalid correct_option, and serves sample CSV."""
        from django.core.files.uploadedfile import SimpleUploadedFile

        admin_user = User.objects.create_superuser(
            username="csv_admin",
            email="csv_admin@example.com",
            password="ComplexPass123!@#",
        )
        admin_client = Client()
        admin_client.login(username="csv_admin", password="ComplexPass123!@#")

        sample_resp = admin_client.get(
            reverse("admin:import_questions_csv_sample"))
        self.assertEqual(sample_resp.status_code, 200)
        self.assertIn(b"explanation", sample_resp.content)

        target_exam = Exam.objects.create(
            title="CSV Import Exam",
            duration=20,
            created_by=admin_user,
            is_active=True,
        )
        csv_content = (
            "Question,Option_A,Option_B,Option_C,Option_D,Correct_Option,Explanation,Order\n"
            '"What is 2+2?",1,2,3,4,D,"Adding 2 and 2 equals 4.",5\n'
            '"Empty target option?",Yes,No,,,D,"Invalid correct option",6\n'
        ).encode("utf-8")

        upload = SimpleUploadedFile("questions.csv",
                                    csv_content,
                                    content_type="text/csv")
        resp = admin_client.post(
            reverse("admin:import_questions_csv"),
            {
                "exam_id": target_exam.pk,
                "csv_file": upload
            },
        )
        self.assertEqual(resp.status_code, 302)

        imported = Question.objects.filter(exam=target_exam)
        self.assertEqual(imported.count(), 1)
        q = imported.first()
        self.assertIsNotNone(q)
        assert q is not None
        self.assertEqual(q.explanation, "Adding 2 and 2 equals 4.")
        self.assertEqual(q.order, 5)
        self.assertTrue(q.options.get(text="4").is_correct)

    def test_exam_status_pages_render_without_url_errors(self):
        """not_started, ended, and already_submitted templates render cleanly."""
        from datetime import timedelta

        future_exam = Exam.objects.create(
            title="Future Exam",
            duration=30,
            created_by=self.teacher,
            is_active=True,
            start_time=timezone.now() + timedelta(days=1),
        )
        resp_future = self.client.get(
            reverse("exam:start_exam", kwargs={"exam_uuid": future_exam.uuid}))
        self.assertEqual(resp_future.status_code, 200)
        self.assertContains(resp_future, "Exam Not Available Yet")

        ended_exam = Exam.objects.create(
            title="Ended Exam",
            duration=30,
            created_by=self.teacher,
            is_active=True,
            end_time=timezone.now() - timedelta(days=1),
        )
        resp_ended = self.client.get(
            reverse("exam:start_exam", kwargs={"exam_uuid": ended_exam.uuid}))
        self.assertEqual(resp_ended.status_code, 200)
        self.assertContains(resp_ended, "Exam Ended")

        Participant.objects.create(user=self.user,
                                   exam=self.exam,
                                   is_submitted=True)
        resp_sub = self.client.get(
            reverse("exam:start_exam", kwargs={"exam_uuid": self.exam.uuid}))
        self.assertEqual(resp_sub.status_code, 200)
        self.assertContains(resp_sub, "Already Submitted Exam")

    def test_question_pool_and_optional_max_attempts(self):
        """questions_to_serve limits questions per attempt and max_attempts=None allows retakes."""
        pool_exam = Exam.objects.create(
            title="Pool & Retake Exam",
            duration=30,
            created_by=self.teacher,
            is_active=True,
            questions_to_serve=2,
            max_attempts=None,  # Unlimited retakes
        )
        for i in range(5):
            q = Question.objects.create(exam=pool_exam,
                                        text=f"Pool Q{i}",
                                        order=i)
            Option.objects.create(question=q, text="Right", is_correct=True)
            Option.objects.create(question=q, text="Wrong", is_correct=False)

        start_url = reverse("exam:start_exam",
                            kwargs={"exam_uuid": pool_exam.uuid})

        # Attempt 1: serves 2 questions
        r1 = self.client.get(start_url)
        self.assertEqual(r1.status_code, 200)
        q_ids_1 = json.loads(r1.context["question_ids_json"])
        self.assertEqual(len(q_ids_1), 2)

        p1 = Participant.objects.get(user=self.user,
                                     exam=pool_exam,
                                     attempt_number=1)
        self.client.post(
            reverse("exam:submit_exam"),
            data=json.dumps({
                "participant_id": str(p1.uuid),
                "answers": {}
            }),
            content_type="application/json",
        )

        # Attempt 2 allowed because max_attempts is None
        r2 = self.client.get(start_url)
        self.assertEqual(r2.status_code, 200)
        p2 = Participant.objects.get(user=self.user,
                                     exam=pool_exam,
                                     attempt_number=2)
        self.assertEqual(p2.attempt_number, 2)
        self.assertEqual(p2.answers.count(), 2)

    def test_rank_and_percentile_on_result_page(self):
        """Result page computes rank and percentile across submitted participants."""
        other = User.objects.create_user(
            username="top_scorer",
            password="ComplexPass123!@#",
            role=User.Role.STUDENT,
        )
        Participant.objects.create(user=other,
                                   exam=self.exam,
                                   is_submitted=True,
                                   score=6.0,
                                   attempt_number=1)
        p_self = Participant.objects.create(user=self.user,
                                            exam=self.exam,
                                            is_submitted=True,
                                            score=2.0,
                                            attempt_number=1)

        resp = self.client.get(
            reverse("exam:result_page",
                    kwargs={"participant_uuid": p_self.uuid}))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["rank"], 2)
        self.assertEqual(resp.context["total_participants"], 2)
        self.assertEqual(resp.context["percentile"], 0.0)

    def test_clear_saved_answer_via_save_answer_api(self):
        """Sending selected_option=None clears an existing answer so students avoid negative marks."""
        self.client.get(
            reverse("exam:start_exam", kwargs={"exam_uuid": self.exam.uuid}))
        participant = Participant.objects.get(user=self.user, exam=self.exam)
        save_url = reverse("exam:save_answer")

        # Save an answer
        self.client.post(
            save_url,
            data=json.dumps({
                "participant_id": str(participant.uuid),
                "question_id": self.q1.pk,
                "selected_option": self.opt1_q1.pk,
            }),
            content_type="application/json",
        )
        self.assertIsNotNone(
            ParticipantAnswer.objects.get(participant=participant,
                                          question=self.q1).selected_option)

        # Clear the answer
        clear_resp = self.client.post(
            save_url,
            data=json.dumps({
                "participant_id": str(participant.uuid),
                "question_id": self.q1.pk,
                "selected_option": None,
            }),
            content_type="application/json",
        )
        self.assertEqual(clear_resp.status_code, 200)
        self.assertEqual(clear_resp.json()["message"], "cleared")
        self.assertIsNone(
            ParticipantAnswer.objects.get(participant=participant,
                                          question=self.q1).selected_option)

    def test_deactivated_exam_redirects_gracefully_and_allows_started_submit(
            self):
        """Deactivating an exam redirects StartExamView to exam_list instead of 404, and lets started sessions submit."""
        # Start an active exam first
        start_resp = self.client.get(
            reverse("exam:start_exam", kwargs={"exam_uuid": self.exam.uuid}))
        self.assertEqual(start_resp.status_code, 200)
        participant = Participant.objects.get(user=self.user, exam=self.exam)

        # Admin makes the exam invisible (is_active=False)
        self.exam.is_active = False
        self.exam.save(update_fields=["is_active"])

        # Clicking Start Exam again redirects cleanly to exam_list with warning instead of 404
        revisit_resp = self.client.get(
            reverse("exam:start_exam", kwargs={"exam_uuid": self.exam.uuid}),
            follow=True,
        )
        self.assertEqual(revisit_resp.status_code, 200)
        self.assertRedirects(revisit_resp, reverse("exam:exam_list"))

        # GetQuestionView informs client with exam_inactive redirect
        q_resp = self.client.post(
            reverse("exam:get_question"),
            data=json.dumps({
                "participant_id": str(participant.uuid),
                "question_id": self.q1.pk
            }),
            content_type="application/json",
        )
        self.assertEqual(q_resp.status_code, 400)
        self.assertTrue(q_resp.json()["exam_inactive"])

        # Already-started session can still submit cleanly without 404 on result_page
        submit_resp = self.client.post(
            reverse("exam:submit_exam"),
            data=json.dumps({
                "participant_id": str(participant.uuid),
                "answers": {
                    str(self.q1.pk): self.opt1_q1.pk
                }
            }),
            content_type="application/json",
        )
        self.assertEqual(submit_resp.status_code, 200)
        participant.refresh_from_db()
        self.assertTrue(participant.is_submitted)
