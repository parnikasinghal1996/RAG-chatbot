"""Vercel entry point: the serving app (see app/serving.py and vercel.json)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # the project root

from app.serving import build_serving_app  # noqa: E402

app = build_serving_app()
