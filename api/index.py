"""Точка входа Vercel: всё приложение — одна Python-функция (FastAPI)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from web.app import create_app  # noqa: E402

app = create_app()
