"""Serverless start-up tasks.

Vercel builds cannot reach the database to run migrations, so when
AUTO_MIGRATE is on, each new instance applies pending migrations (guarded by
a PostgreSQL advisory lock so concurrent cold starts do not race) and seeds
demo data once. Failures are logged and never stop the app from serving.
"""

import logging

from django.conf import settings
from django.core.management import call_command
from django.db import connection

logger = logging.getLogger(__name__)
LOCK_ID = 727_100_001


def run_startup_tasks():
    if not settings.AUTO_MIGRATE:
        return
    use_lock = connection.vendor == "postgresql"
    try:
        if use_lock:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_lock(%s)", [LOCK_ID])
        try:
            call_command("migrate", interactive=False, verbosity=0)
            if settings.DEMO_MODE:
                call_command("seed_demo", if_empty=True, verbosity=0)
        finally:
            if use_lock:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", [LOCK_ID])
    except Exception:
        logger.exception("Start-up migration or demo seeding failed.")
    finally:
        connection.close()
