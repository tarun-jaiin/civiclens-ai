"""URL configuration for config project."""

from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path
from rest_framework.renderers import JSONOpenAPIRenderer
from rest_framework.schemas import get_schema_view

from analytics import views as analytics_views
from analytics.health import health_check

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", analytics_views.homepage, name="homepage"),
    path("login/", analytics_views.login_view, name="web-login"),
    path("logout/", analytics_views.logout_view, name="logout"),
    path("demo/<str:role>/", analytics_views.demo_login, name="demo-login"),
    path("register/", analytics_views.register_view, name="resident-register"),
    path("citizen/", analytics_views.citizen_dashboard, name="citizen-dashboard"),
    path("complaint/<int:pk>/", analytics_views.complaint_detail, name="report-detail"),
    path(
        "complaint/<int:pk>/status/",
        analytics_views.update_complaint_status,
        name="complaint-status-update",
    ),
    path(
        "complaint/<int:pk>/feedback/",
        analytics_views.submit_resolution_feedback,
        name="complaint-feedback",
    ),
    path("dashboard/", analytics_views.admin_dashboard, name="admin-dashboard"),
    path("assistant/", analytics_views.knowledge_assistant, name="ai-assistant"),
    path("healthz/", health_check, name="health-check"),
    path(
        "api/schema/",
        get_schema_view(
            title="CivicLens AI API",
            description="CivicLens reporting and operations API",
            renderer_classes=[JSONOpenAPIRenderer],
        ),
        name="openapi-schema",
    ),
    path("api/auth/", include("accounts.urls")),
    path("api/complaints/", include("complaints.urls")),
    path("api/analytics/", include("analytics.urls")),
    path("api/ai/", include("ai_engine.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
