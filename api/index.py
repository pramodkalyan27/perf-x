"""Vercel Python serverless entrypoint exposing the FastAPI application."""

from api.main import app

__all__ = ["app"]
