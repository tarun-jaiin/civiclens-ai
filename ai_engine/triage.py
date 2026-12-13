"""Triage orchestration: LLM first, local classifier as fallback, then
priority rules, department routing and duplicate detection. Every run is
logged as an AIPrediction so staff decisions can later be compared with it."""

import logging
import time

from django.utils import timezone

from . import llm
from .classifier import REVIEW_THRESHOLD, ComplaintClassifier
from .duplicates import candidate_queryset, find_duplicates
from .models import AIPrediction

logger = logging.getLogger(__name__)

CATEGORY_DEPARTMENT = {
    "ROAD_DAMAGE": "ROADS",
    "GARBAGE": "WASTE",
    "WATER_LEAKAGE": "WATER",
    "WATER_SUPPLY": "WATER",
    "STREETLIGHT": "LIGHTING",
    "TRAFFIC_SIGNALS": "ROADS",
    "DRAINAGE": "DRAINAGE",
    "PUBLIC_SAFETY": "GENERAL",
    "OTHER": "GENERAL",
}
PRIORITY_ORDER = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]

CRITICAL_TERMS = [
    "live wire", "electrocut", "open manhole", "gas leak", "gas smell", "collapse",
    "sparking", "fire", "bijli ka taar", "accident", "injured",
]
HIGH_TERMS = [
    "unsafe", "danger", "flood", "overflow", "sewage", "contaminat", "school",
    "hospital", "children", "elderly", "blocked", "night", "women", "sick", "fallen",
]
SAFETY_SENSITIVE = {"PUBLIC_SAFETY", "TRAFFIC_SIGNALS", "DRAINAGE", "WATER_LEAKAGE", "ROAD_DAMAGE"}


def rule_priority(text, category, duplicate_count=0):
    lowered = text.lower()
    reasons = []
    score = 0
    critical_hits = [term for term in CRITICAL_TERMS if term in lowered]
    high_hits = [term for term in HIGH_TERMS if term in lowered]
    if critical_hits:
        score += 3
        reasons.append(f"Immediate-hazard terms: {', '.join(critical_hits[:3])}.")
    if high_hits:
        score += 1 + (len(high_hits) > 1)
        reasons.append(f"Risk or vulnerable-group terms: {', '.join(high_hits[:3])}.")
    if category in SAFETY_SENSITIVE:
        score += 1
        reasons.append("Category is safety-sensitive.")
    if duplicate_count >= 2:
        score += 1
        reasons.append(f"{duplicate_count} similar reports nearby increase urgency.")
    if score >= 4 and critical_hits:
        priority = "CRITICAL"
    elif score >= 2:
        priority = "HIGH"
    elif score >= 1:
        priority = "MEDIUM"
    else:
        priority = "LOW"
    if not reasons:
        reasons.append("No risk signals detected; routine handling.")
    return priority, reasons


def _bump(priority):
    index = PRIORITY_ORDER.index(priority)
    return PRIORITY_ORDER[min(index + 1, len(PRIORITY_ORDER) - 1)]


def run_triage(title, description, latitude=None, longitude=None, scope=None, complaint=None, persist=True, use_llm=True):
    """Return a triage dict. ``scope`` is the Complaint queryset the caller may
    see, used for duplicate search (residents only see their own reports)."""
    started = time.perf_counter()
    text = f"{title or ''}. {description or ''}".strip(". ")

    duplicates = []
    if scope is not None:
        candidates = list(
            candidate_queryset(
                scope, latitude, longitude, exclude_id=getattr(complaint, "pk", None)
            ).values("id", "title", "description", "status", "latitude", "longitude", "created_at")
        )
        duplicates = find_duplicates(text, candidates, latitude, longitude)

    llm_result = llm.triage_with_llm(title or "", description or "") if use_llm else None
    if llm_result:
        source = "LLM"
        category = llm_result["category"]
        priority = llm_result["priority"]
        department = llm_result["department"]
        confidence = llm_result["confidence_score"]
        model_version = llm_result["model_version"]
        summary = llm_result["summary"]
        reasons = [llm_result["rationale"]]
        alternatives = []
    else:
        source = "CLASSIFIER"
        prediction = ComplaintClassifier().predict(text)
        category = prediction["category"]
        confidence = prediction["confidence"]
        model_version = prediction["model_version"]
        alternatives = prediction["alternatives"]
        priority, reasons = rule_priority(text, category, len(duplicates))
        department = CATEGORY_DEPARTMENT[category]
        summary = ""

    if source == "LLM" and len(duplicates) >= 3 and priority != "CRITICAL":
        priority = _bump(priority)
        reasons.append(f"Raised one level: {len(duplicates)} similar reports nearby.")

    review_threshold = 0.6 if source == "LLM" else REVIEW_THRESHOLD
    needs_review = confidence < review_threshold or priority == "CRITICAL"
    latency_ms = int((time.perf_counter() - started) * 1000)
    result = {
        "source": source,
        "model_version": model_version,
        "category": category,
        "confidence": round(confidence, 4),
        "alternatives": alternatives,
        "priority": priority,
        "department": department,
        "reasons": reasons,
        "summary": summary,
        "needs_human_review": needs_review,
        "duplicates": duplicates,
        "latency_ms": latency_ms,
    }
    if persist:
        prediction_record = AIPrediction.objects.create(
            complaint=complaint,
            source=source,
            model_version=model_version[:80],
            input_text=text[:5000],
            predicted_category=category,
            predicted_priority=priority,
            predicted_department=department,
            confidence=confidence,
            needs_human_review=needs_review,
            summary=summary[:300],
            rationale=" ".join(reasons),
            duplicate_candidates=duplicates,
            latency_ms=latency_ms,
        )
        result["prediction_id"] = prediction_record.pk
    logger.info(
        "triage source=%s category=%s priority=%s confidence=%.2f duplicates=%d latency_ms=%d",
        source, category, priority, confidence, len(duplicates), latency_ms,
    )
    return result


def record_staff_decision(complaint):
    """Store the staff-confirmed category and priority on the latest
    prediction for this report. These become training labels."""
    prediction = complaint.ai_predictions.order_by("-created_at").first()
    if prediction is None:
        return None
    prediction.final_category = complaint.category
    prediction.final_priority = complaint.priority
    prediction.reviewed_at = timezone.now()
    prediction.save(update_fields=["final_category", "final_priority", "reviewed_at"])
    return prediction
