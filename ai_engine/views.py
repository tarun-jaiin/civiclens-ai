from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAdminUser, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from complaints.models import Complaint
from .insights import hotspots, model_card, model_monitoring
from .triage import run_triage


class TriageThrottle(UserRateThrottle):
    scope = "ai_triage"


def _coordinate(value, low, high):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if low <= number <= high else None


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@throttle_classes([TriageThrottle])
def predict_category(request):
    text = request.data.get("text") or request.data.get("description")
    title = request.data.get("title") or ""
    if not isinstance(text, str) or not text.strip():
        return Response({"detail": "Text is required."}, status=status.HTTP_400_BAD_REQUEST)
    if len(text) > 5000 or len(str(title)) > 200:
        return Response(
            {"detail": "Text must be 5000 characters or fewer."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    latitude = _coordinate(request.data.get("latitude"), -90, 90)
    longitude = _coordinate(request.data.get("longitude"), -180, 180)
    if latitude is None or longitude is None:
        latitude = longitude = None

    scope = Complaint.objects.all()
    if not request.user.is_staff:
        scope = scope.filter(user=request.user)
    result = run_triage(str(title), text, latitude, longitude, scope=scope)

    # Backwards-compatible response shape plus the richer triage payload.
    return Response(
        {
            "prediction": {
                "category": result["category"],
                "confidence": result["confidence"],
                "needs_human_review": result["needs_human_review"],
                "source": result["source"],
            },
            "priority": {
                "predicted_priority": result["priority"],
                "reasons": result["reasons"],
                "requires_human_review": result["needs_human_review"],
            },
            "similar_reports": result["duplicates"],
            "triage": result,
        }
    )


@api_view(["GET"])
@permission_classes([AllowAny])
def model_status(request):
    card = model_card()
    return Response(
        {
            "status": "ready",
            "model_version": card["version"],
            "algorithm": card["algorithm"],
            "trained_at": card["trained_at"],
            "llm_enabled": card["llm_enabled"],
            "metrics": {
                "evaluation": card["metrics"]["evaluation"],
                "macro_f1": card["metrics"]["macro_f1"],
                "accuracy": card["metrics"]["accuracy"],
            },
        }
    )


@api_view(["GET"])
@permission_classes([IsAdminUser])
def monitoring(request):
    return Response(
        {
            "monitoring": model_monitoring(),
            "hotspots": hotspots(Complaint.objects.all()),
        }
    )
