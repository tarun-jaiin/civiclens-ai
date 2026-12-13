"""Model monitoring and operational insight queries for the AI workspace."""

from collections import Counter, defaultdict
from datetime import timedelta

from django.db.models import Avg, Count, Q
from django.utils import timezone

from . import llm
from .classifier import LABELS, ComplaintClassifier
from .models import AIPrediction

HOTSPOT_CELL_DEGREES = 0.006  # roughly 650 m grid cells


def model_monitoring(days=30):
    since = timezone.now() - timedelta(days=days)
    recent = AIPrediction.objects.filter(created_at__gte=since)
    totals = recent.aggregate(
        total=Count("id"),
        avg_latency=Avg("latency_ms"),
        avg_confidence=Avg("confidence"),
        flagged=Count("id", filter=Q(needs_human_review=True)),
    )
    by_source = dict(recent.values_list("source").annotate(n=Count("id")))

    reviewed = AIPrediction.objects.exclude(final_category="")
    reviewed_total = reviewed.count()
    agreed = sum(
        1 for predicted, final in reviewed.values_list("predicted_category", "final_category")
        if predicted == final
    )
    corrections = Counter(
        (predicted, final)
        for predicted, final in reviewed.values_list("predicted_category", "final_category")
        if predicted != final
    ).most_common(5)

    total = totals["total"] or 0
    return {
        "window_days": days,
        "total_predictions": total,
        "llm_predictions": by_source.get("LLM", 0),
        "classifier_predictions": by_source.get("CLASSIFIER", 0),
        "avg_latency_ms": round(totals["avg_latency"] or 0),
        "avg_confidence": round((totals["avg_confidence"] or 0) * 100),
        "review_rate": round(100 * (totals["flagged"] or 0) / total) if total else 0,
        "reviewed_total": reviewed_total,
        "agreement_rate": round(100 * agreed / reviewed_total) if reviewed_total else None,
        "top_corrections": [
            {"from": predicted, "to": final, "count": count}
            for (predicted, final), count in corrections
        ],
    }


def model_card():
    card = dict(ComplaintClassifier().card)
    metrics = card.get("metrics", {})
    card["per_class_rows"] = [
        {"label": label, **metrics.get("per_class", {}).get(label, {})} for label in LABELS
    ]
    card["llm_enabled"] = llm.is_enabled()
    card["llm_model"] = llm.model_name() if llm.is_enabled() else None
    return card


def hotspots(queryset, limit=5):
    """Group open reports into ~650 m grid cells and return the busiest cells."""
    cells = defaultdict(list)
    open_reports = queryset.exclude(status__in=["RESOLVED", "REJECTED"]).exclude(
        latitude__isnull=True
    ).values("id", "title", "category", "latitude", "longitude")
    for report in open_reports:
        key = (
            int(float(report["latitude"]) // HOTSPOT_CELL_DEGREES),
            int(float(report["longitude"]) // HOTSPOT_CELL_DEGREES),
        )
        cells[key].append(report)
    ranked = sorted(cells.values(), key=len, reverse=True)
    results = []
    for reports in ranked[:limit]:
        if len(reports) < 2:
            break
        categories = Counter(report["category"] for report in reports)
        results.append(
            {
                "count": len(reports),
                "latitude": round(sum(float(r["latitude"]) for r in reports) / len(reports), 5),
                "longitude": round(sum(float(r["longitude"]) for r in reports) / len(reports), 5),
                "top_category": categories.most_common(1)[0][0],
                "report_ids": [report["id"] for report in reports],
            }
        )
    return results
