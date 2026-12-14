"""Development server: ``python -m app`` (reloads on code changes, reads .env)."""

import os
from pathlib import Path

import uvicorn

if __name__ == "__main__":
    env_file = Path(".env")
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        reload=os.environ.get("APP_ENV", "development") == "development",
        env_file=str(env_file) if env_file.is_file() else None,
    )
