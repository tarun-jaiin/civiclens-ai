from django.contrib import admin

from .models import AIPrediction


@admin.register(AIPrediction)
class AIPredictionAdmin(admin.ModelAdmin):
    list_display = (
        "created_at", "source", "predicted_category", "final_category",
        "predicted_priority", "confidence", "latency_ms", "complaint",
    )
    list_filter = ("source", "predicted_category", "needs_human_review")
    search_fields = ("input_text", "model_version")
    readonly_fields = [field.name for field in AIPrediction._meta.fields]
