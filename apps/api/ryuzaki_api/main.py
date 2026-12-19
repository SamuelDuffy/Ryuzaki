"""ASGI entry point: `uv run uvicorn ryuzaki_api.main:app`."""

from .app import create_app

app = create_app()
