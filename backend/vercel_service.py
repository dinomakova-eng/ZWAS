"""Vercel service entrypoint that accepts routed and direct API paths."""

from fastapi import FastAPI

from app.main import app as backend_app


app = FastAPI(title="Wind Resource Assessment System API")
app.mount("/api", backend_app)
app.mount("/", backend_app)
