"""Phase 8: the app as it is served on Vercel, or anywhere that has no torch and no Chroma.

``build_serving_app`` builds the FastAPI app with its runtime ready: the index is read from files
(``serving/index``) and questions are embedded by the ONNX model (``serving/model``), so only the
libraries of ``requirements.txt`` are needed. Two settings take the serving value unless the
environment sets them: ``VECTOR_BACKEND=files``, and ``CLIENT_IP_HEADER=x-vercel-forwarded-for`` (a
header that Vercel's own proxy writes, which is what makes it safe to count visitors by).

``api/index.py`` is the one line that calls this; ``vercel.json`` sends ``/api/*`` to it, and the
page itself comes from ``public/`` through Vercel's CDN.
"""

from __future__ import annotations

from fastapi import FastAPI

from app.main import create_app
from app.runtime import build_runtime
from config.settings import Settings, get_settings

VERCEL_CLIENT_HEADER = "x-vercel-forwarded-for"


def serving_settings(settings: Settings | None = None) -> Settings:
    """The environment's settings, except that the two that decide how the serving path runs take
    their serving value when the environment has not set them."""
    settings = settings or get_settings()
    defaults = {"vector_backend": "files", "client_ip_header": VERCEL_CLIENT_HEADER}
    update = {
        name: value for name, value in defaults.items() if name not in settings.model_fields_set
    }
    return settings.model_copy(update=update)


def build_serving_app(settings: Settings | None = None) -> FastAPI:
    """The app, started: what is fatal and what only makes it unhealthy is decided by
    ``build_runtime`` as everywhere (a missing key or a bad model id stops it, with the reason in
    the log; no index starts it unhealthy, with a maintenance notice)."""
    settings = serving_settings(settings)
    return create_app(build_runtime(settings), settings=settings)
