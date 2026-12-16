"""Vercel entrypoint."""
from app.main import create_app

app = create_app(start_scheduler=False)
