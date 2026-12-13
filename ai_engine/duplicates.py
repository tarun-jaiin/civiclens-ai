"""Hybrid duplicate detection: text similarity + distance + recency.

Two reports are likely the same incident when they describe similar things,
close together, around the same time. Scoring:

    score = 0.55 * text + 0.30 * proximity + 0.15 * recency

where proximity decays with distance (half-score at ~250 m) and recency decays
over ~2 weeks. Candidates below a minimum text similarity are never matched,
so unrelated reports at the same spot are not flagged. Without coordinates the
score is text-only.
"""

import math
from datetime import timedelta

from django.utils import timezone
from sklearn.feature_extraction.text import TfidfVectorizer

EARTH_RADIUS_M = 6_371_000
SEARCH_RADIUS_M = 1_500
LOOKBACK_DAYS = 45
MAX_CANDIDATES = 300
THRESHOLD = 0.42
# Being close by is not enough on its own: the text must also be related.
MIN_TEXT_SIMILARITY = 0.2


def haversine_m(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(math.radians, map(float, (lat1, lon1, lat2, lon2)))
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def _bounding_box(latitude, longitude, radius_m):
    delta_lat = math.degrees(radius_m / EARTH_RADIUS_M)
    delta_lon = math.degrees(radius_m / (EARTH_RADIUS_M * math.cos(math.radians(float(latitude)))))
    return (
        float(latitude) - delta_lat,
        float(latitude) + delta_lat,
        float(longitude) - delta_lon,
        float(longitude) + delta_lon,
    )


def candidate_queryset(queryset, latitude=None, longitude=None, exclude_id=None):
    since = timezone.now() - timedelta(days=LOOKBACK_DAYS)
    candidates = queryset.filter(created_at__gte=since).exclude(status="REJECTED")
    if exclude_id:
        candidates = candidates.exclude(pk=exclude_id)
    if latitude is not None and longitude is not None:
        min_lat, max_lat, min_lon, max_lon = _bounding_box(latitude, longitude, SEARCH_RADIUS_M)
        candidates = candidates.filter(
            latitude__gte=min_lat,
            latitude__lte=max_lat,
            longitude__gte=min_lon,
            longitude__lte=max_lon,
        )
    return candidates.order_by("-created_at")[:MAX_CANDIDATES]


def find_duplicates(text, candidates, latitude=None, longitude=None, now=None, limit=5):
    candidates = [item for item in candidates if (item.get("description") or "").strip()]
    if not candidates or not text.strip():
        return []
    now = now or timezone.now()

    vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
    documents = [f"{item.get('title', '')} {item['description']}" for item in candidates]
    matrix = vectorizer.fit_transform([text, *documents])
    text_scores = (matrix[0] @ matrix[1:].T).toarray().ravel()

    has_location = latitude is not None and longitude is not None
    results = []
    for item, text_score in zip(candidates, text_scores):
        if text_score < MIN_TEXT_SIMILARITY:
            continue
        distance = None
        if has_location and item.get("latitude") is not None and item.get("longitude") is not None:
            distance = haversine_m(latitude, longitude, item["latitude"], item["longitude"])
        age_days = max((now - item["created_at"]).total_seconds() / 86400, 0) if item.get("created_at") else 30
        recency = math.exp(-age_days / 14)

        if has_location:
            proximity = math.exp(-(distance if distance is not None else SEARCH_RADIUS_M * 2) / 360)
            score = 0.55 * text_score + 0.30 * proximity + 0.15 * recency
        else:
            score = 0.85 * text_score + 0.15 * recency
        if score >= THRESHOLD:
            results.append(
                {
                    "complaint_id": item["id"],
                    "title": item.get("title", ""),
                    "status": item.get("status", ""),
                    "score": round(float(score), 3),
                    "text_similarity": round(float(text_score), 3),
                    "distance_m": round(distance) if distance is not None else None,
                    "age_days": round(age_days, 1),
                }
            )
    results.sort(key=lambda result: result["score"], reverse=True)
    return results[:limit]
