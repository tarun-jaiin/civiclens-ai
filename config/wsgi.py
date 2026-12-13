"""WSGI config for config project."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_wsgi_application()

from config.bootstrap import run_startup_tasks  # noqa: E402  (needs Django set up)

run_startup_tasks()
