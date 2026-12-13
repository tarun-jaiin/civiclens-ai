import json
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import joblib
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from complaints.models import Complaint, ComplaintHistory

from . import llm
from .classifier import LABELS, ComplaintClassifier, load_corpus, train_and_evaluate
from .duplicates import find_duplicates, haversine_m
from .models import AIPrediction
from .privacy import redact
from .triage import record_staff_decision, rule_priority, run_triage

NO_LLM = mock.patch("ai_engine.llm.is_enabled", return_value=False)


class ClassifierTests(SimpleTestCase):
    def test_labels_match_report_categories(self):
        self.assertEqual(set(LABELS), {key for key, _ in Complaint.CATEGORY_CHOICES})

    def test_corpus_is_balanced_and_uses_known_labels(self):
        rows = load_corpus()
        counts = {label: sum(1 for row_label, _ in rows if row_label == label) for label in LABELS}
        self.assertGreaterEqual(min(counts.values()), 15)

    def test_cross_validated_quality_gate(self):
        _, card = train_and_evaluate(load_corpus())
        self.assertEqual(card["labels"], LABELS)
        self.assertGreaterEqual(card["metrics"]["macro_f1"], 0.5)
        self.assertEqual(set(card["metrics"]["per_class"]), set(LABELS))

    def test_prediction_shape(self):
        prediction = ComplaintClassifier().predict("The street light outside my house is not working.")
        self.assertEqual(prediction["category"], "STREETLIGHT")
        self.assertIn(prediction["category"], LABELS)
        self.assertEqual(len(prediction["alternatives"]), 2)
        self.assertTrue(prediction["model_version"])

    def test_handles_romanised_hindi(self):
        prediction = ComplaintClassifier().predict("paani ki pipeline leak ho rahi hai")
        self.assertEqual(prediction["category"], "WATER_LEAKAGE")

    def test_stale_artifact_is_ignored_and_runtime_training_used(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact = Path(directory) / "artifact.joblib"
            joblib.dump({"model": None, "card": {"labels": LABELS, "sklearn_version": "0.0"}}, artifact)
            classifier = ComplaintClassifier(artifact_path=artifact, cache_path=Path(directory) / "cache.joblib")
            prediction = classifier.predict("Garbage has not been collected for a week.")
            self.assertTrue(classifier.card.get("trained_at_runtime"))
            self.assertTrue((Path(directory) / "cache.joblib").exists())
        self.assertIn(prediction["category"], LABELS)
        ComplaintClassifier._cache.pop(str(artifact), None)


class PrivacyAndRuleTests(SimpleTestCase):
    def test_redacts_personal_data(self):
        text, found = redact("Call +91 98765 43210 or mail a.b@example.com; car GJ01AB1234")
        self.assertNotIn("98765", text)
        self.assertNotIn("example.com", text)
        self.assertNotIn("GJ01AB1234", text)
        self.assertEqual(set(found), {"PHONE", "EMAIL", "VEHICLE_REG"})

    def test_critical_requires_immediate_hazard(self):
        priority, _ = rule_priority(
            "Pothole outside the school, children unsafe", "ROAD_DAMAGE", duplicate_count=3
        )
        self.assertEqual(priority, "HIGH")
        priority, reasons = rule_priority("Live wire hanging near the school gate", "PUBLIC_SAFETY")
        self.assertEqual(priority, "CRITICAL")
        self.assertTrue(any("hazard" in reason for reason in reasons))

    def test_routine_issue_is_low(self):
        priority, _ = rule_priority("Bench paint is fading in the garden", "OTHER")
        self.assertEqual(priority, "LOW")


class DuplicateDetectionTests(SimpleTestCase):
    def test_same_coordinates_count_as_closest(self):
        now = timezone.now()
        candidate = {"id": 9, "title": "Streetlight off", "description": "Street lamp is off at night",
                     "latitude": 23.03, "longitude": 72.566, "created_at": now}
        results = find_duplicates("Street lamp off at night", [candidate], 23.03, 72.566, now=now)
        self.assertEqual(results[0]["distance_m"], 0)
        self.assertGreater(results[0]["score"], 0.7)

    def test_haversine(self):
        self.assertAlmostEqual(haversine_m(23.03, 72.56, 23.04, 72.56), 1112, delta=5)

    def test_nearby_similar_report_ranks_above_far_one(self):
        now = timezone.now()
        candidates = [
            {"id": 1, "title": "Pothole at school gate", "description": "Deep pothole near the school gate",
             "latitude": 23.0301, "longitude": 72.5661, "created_at": now - timedelta(days=1)},
            {"id": 2, "title": "Pothole at school gate", "description": "Deep pothole near the school gate",
             "latitude": 23.0400, "longitude": 72.5800, "created_at": now - timedelta(days=1)},
            {"id": 3, "title": "Garbage", "description": "Bins overflowing at the market",
             "latitude": 23.0301, "longitude": 72.5661, "created_at": now},
        ]
        results = find_duplicates("Big pothole by the school gate", candidates, 23.0300, 72.5660, now=now)
        ids = [result["complaint_id"] for result in results]
        self.assertEqual(ids[0], 1)
        self.assertNotIn(3, ids)
        if 2 in ids:
            self.assertLess(results[ids.index(2)]["score"], results[0]["score"])


class LlmTests(SimpleTestCase):
    def _response(self, payload, stop_reason="end_turn"):
        return SimpleNamespace(
            stop_reason=stop_reason,
            model="claude-opus-5-5",
            content=[SimpleNamespace(type="text", text=json.dumps(payload))],
        )

    @mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_parses_structured_output_and_redacts_input(self):
        payload = {
            "category": "PUBLIC_SAFETY", "priority": "CRITICAL", "department": "GENERAL",
            "confidence": "high", "summary": "Live wire", "rationale": "Risk to life.", "language": "hi-en",
        }
        with mock.patch("anthropic.Anthropic") as client_class:
            create = client_class.return_value.beta.messages.create
            create.return_value = self._response(payload)
            result = llm.triage_with_llm("Wire", "Taar latak raha hai, call 9876543210")
        self.assertEqual(result["category"], "PUBLIC_SAFETY")
        self.assertEqual(result["confidence_score"], 0.9)
        sent = create.call_args.kwargs["messages"][0]["content"]
        self.assertNotIn("9876543210", sent)
        self.assertEqual(create.call_args.kwargs["output_config"]["format"]["type"], "json_schema")

    @mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"})
    def test_refusal_returns_none(self):
        with mock.patch("anthropic.Anthropic") as client_class:
            client_class.return_value.beta.messages.create.return_value = self._response({}, "refusal")
            self.assertIsNone(llm.triage_with_llm("t", "d"))

    @mock.patch.dict("os.environ", {}, clear=True)
    def test_disabled_without_key(self):
        self.assertFalse(llm.is_enabled())
        self.assertIsNone(llm.triage_with_llm("t", "d"))


class TriageTests(TestCase):
    def setUp(self):
        self.resident = User.objects.create_user("resident", password="Resident-Pass-123!")

    @NO_LLM
    def test_classifier_path_persists_prediction(self, _):
        result = run_triage("Signal broken", "Traffic signal at the junction is dark", scope=Complaint.objects.all())
        self.assertEqual(result["source"], "CLASSIFIER")
        self.assertEqual(result["category"], "TRAFFIC_SIGNALS")
        self.assertEqual(result["department"], "ROADS")
        prediction = AIPrediction.objects.get(pk=result["prediction_id"])
        self.assertEqual(prediction.predicted_category, "TRAFFIC_SIGNALS")

    def test_llm_path_used_when_available(self):
        llm_payload = {
            "category": "DRAINAGE", "priority": "HIGH", "department": "DRAINAGE", "confidence": "medium",
            "confidence_score": 0.7, "summary": "Sewage overflow", "rationale": "Health risk.",
            "language": "en", "model_version": "claude-opus-5-5", "redacted_fields": [],
        }
        with mock.patch("ai_engine.llm.triage_with_llm", return_value=llm_payload):
            result = run_triage("", "Sewage overflowing", persist=False)
        self.assertEqual(result["source"], "LLM")
        self.assertEqual(result["summary"], "Sewage overflow")

    def test_llm_failure_falls_back(self):
        with mock.patch("ai_engine.llm.triage_with_llm", return_value=None):
            result = run_triage("", "Garbage not collected for days", persist=False)
        self.assertEqual(result["source"], "CLASSIFIER")

    @NO_LLM
    def test_staff_decision_is_recorded_as_feedback(self, _):
        complaint = Complaint.objects.create(
            user=self.resident, title="Lamp", description="Street lamp is off", category="OTHER"
        )
        run_triage(complaint.title, complaint.description, complaint=complaint)
        complaint.category = "STREETLIGHT"
        complaint.save()
        prediction = record_staff_decision(complaint)
        self.assertEqual(prediction.final_category, "STREETLIGHT")
        self.assertTrue(prediction.category_accepted)


@mock.patch("ai_engine.llm.is_enabled", return_value=False)
class WorkflowTests(TestCase):
    def setUp(self):
        self.resident = User.objects.create_user("resident", password="Resident-Pass-123!")
        self.other_resident = User.objects.create_user("other", password="Other-Pass-123!")
        self.staff = User.objects.create_user("staff", password="Staff-Pass-123!", is_staff=True)

    def test_resident_submission_is_triaged_and_routed(self, _):
        self.client.force_login(self.resident)
        response = self.client.post(
            reverse("citizen-dashboard"),
            {
                "title": "Open manhole",
                "description": "Open manhole without cover on the main road near the bus stop",
                "category": "PUBLIC_SAFETY",
                "latitude": "23.030000",
                "longitude": "72.566000",
            },
        )
        self.assertEqual(response.status_code, 302)
        complaint = Complaint.objects.get()
        self.assertEqual(complaint.priority, "CRITICAL")
        self.assertEqual(complaint.department, "GENERAL")
        self.assertEqual(complaint.ai_predictions.count(), 1)
        self.assertTrue(complaint.history.filter(event_type="AI_TRIAGE").exists())

    def test_staff_category_change_records_feedback(self, _):
        complaint = Complaint.objects.create(
            user=self.resident, title="Water", description="No water since morning", category="OTHER"
        )
        run_triage(complaint.title, complaint.description, complaint=complaint)
        self.client.force_login(self.staff)
        detail_url = reverse("report-detail", args=[complaint.pk])
        response = self.client.post(
            reverse("complaint-status-update", args=[complaint.pk]),
            {"status": "UNDER_REVIEW", "category": "WATER_SUPPLY", "priority": "MEDIUM",
             "department": "WATER", "assigned_to": "", "next": detail_url},
        )
        self.assertRedirects(response, detail_url, fetch_redirect_response=False)
        complaint.refresh_from_db()
        self.assertEqual(complaint.category, "WATER_SUPPLY")
        self.assertTrue(ComplaintHistory.objects.filter(complaint=complaint, event_type="CATEGORY").exists())
        self.assertEqual(complaint.ai_predictions.first().final_category, "WATER_SUPPLY")

    def test_open_redirect_is_blocked(self, _):
        complaint = Complaint.objects.create(user=self.resident, title="x", description="y")
        self.client.force_login(self.staff)
        response = self.client.post(
            reverse("complaint-status-update", args=[complaint.pk]),
            {"status": "SUBMITTED", "priority": "MEDIUM", "department": "GENERAL", "next": "https://evil.example/"},
        )
        self.assertRedirects(response, reverse("admin-dashboard"), fetch_redirect_response=False)

    def test_prediction_api_only_matches_residents_own_reports(self, _):
        Complaint.objects.create(
            user=self.other_resident, title="Pothole", description="Deep pothole near the school gate",
            latitude="23.030000", longitude="72.566000",
        )
        client = APIClient()
        client.force_authenticate(self.resident)
        response = client.post(
            "/api/ai/predict/",
            {"text": "Deep pothole near the school gate", "latitude": 23.03, "longitude": 72.566},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["similar_reports"], [])
        self.assertEqual(response.data["prediction"]["category"], "ROAD_DAMAGE")

    def test_ai_workspace_and_monitoring_are_staff_only(self, _):
        self.client.force_login(self.resident)
        self.assertRedirects(self.client.get(reverse("ai-assistant")), reverse("citizen-dashboard"), fetch_redirect_response=False)
        client = APIClient()
        client.force_authenticate(self.resident)
        self.assertEqual(client.get("/api/ai/monitoring/").status_code, 403)

        self.client.force_login(self.staff)
        response = self.client.post(reverse("ai-assistant"), {"description": "Streetlight flickering all night"})
        self.assertContains(response, "Streetlight")
        self.assertContains(response, "MODEL CARD")

    def test_public_model_status(self, _):
        response = APIClient().get("/api/ai/status/")
        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(response.data["metrics"]["macro_f1"], 0.5)


@mock.patch("ai_engine.llm.is_enabled", return_value=False)
class DemoModeTests(TestCase):
    def test_seed_demo_is_idempotent(self, _):
        call_command("seed_demo", verbosity=0)
        count = Complaint.objects.count()
        self.assertGreater(count, 20)
        call_command("seed_demo", if_empty=True, verbosity=0)
        self.assertEqual(Complaint.objects.count(), count)
        self.assertFalse(User.objects.get(username="demo_staff").has_usable_password())
        self.assertTrue(AIPrediction.objects.exclude(final_category="").exists())

    @override_settings(DEMO_MODE=True)
    def test_demo_login_creates_private_visitor(self, _):
        call_command("seed_demo", verbosity=0)
        response = self.client.post(reverse("demo-login", args=["resident"]))
        self.assertRedirects(response, reverse("citizen-dashboard"), fetch_redirect_response=False)
        self.assertTrue(User.objects.filter(username__startswith="visitor_").exists())
        response = self.client.post(reverse("demo-login", args=["staff"]))
        self.assertRedirects(response, reverse("admin-dashboard"), fetch_redirect_response=False)

    @override_settings(DEMO_MODE=False)
    def test_demo_login_disabled(self, _):
        response = self.client.post(reverse("demo-login", args=["staff"]))
        self.assertRedirects(response, reverse("homepage"), fetch_redirect_response=False)
        self.assertNotIn("_auth_user_id", self.client.session)
