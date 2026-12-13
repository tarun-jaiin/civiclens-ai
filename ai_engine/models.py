from django.db import models


class AIPrediction(models.Model):
    """One triage suggestion, kept so suggestions can be audited and compared
    with the final staff decision (the labelled feedback used for retraining)."""

    SOURCE_CHOICES = [
        ("LLM", "Large language model"),
        ("CLASSIFIER", "Local classifier"),
    ]

    complaint = models.ForeignKey(
        "complaints.Complaint",
        on_delete=models.CASCADE,
        related_name="ai_predictions",
        null=True,
        blank=True,
    )
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    model_version = models.CharField(max_length=80)
    input_text = models.TextField()
    predicted_category = models.CharField(max_length=30)
    predicted_priority = models.CharField(max_length=20)
    predicted_department = models.CharField(max_length=20, blank=True)
    confidence = models.FloatField()
    needs_human_review = models.BooleanField(default=False)
    summary = models.CharField(max_length=300, blank=True)
    rationale = models.TextField(blank=True)
    duplicate_candidates = models.JSONField(default=list, blank=True)
    latency_ms = models.PositiveIntegerField(default=0)
    final_category = models.CharField(max_length=30, blank=True)
    final_priority = models.CharField(max_length=20, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["source", "created_at"]),
            models.Index(fields=["reviewed_at"]),
        ]

    @property
    def category_accepted(self):
        if not self.final_category:
            return None
        return self.final_category == self.predicted_category

    def __str__(self):
        return f"{self.source} {self.predicted_category} ({self.confidence:.2f})"
