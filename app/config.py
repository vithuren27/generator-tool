"""Application settings, read once from environment variables.

Every setting has a development-friendly default so the app runs with no
configuration at all: without an Anthropic credential the generators return
sample output ("demo AI"), and without a Stripe key purchases are simulated
("demo payments"). Production refuses both demo modes and a default secret.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_SECRET = "dev-insecure-secret-change-me"

EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


class ConfigError(RuntimeError):
    pass


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    app_env: str = "development"
    secret_key: str = DEFAULT_SECRET
    database_url: str = "sqlite:///./data/app.db"
    base_url: str = "http://localhost:8000"

    # AI generation
    llm_mode: str = "demo"  # "anthropic" | "demo"
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: str = "medium"

    # Payments
    payments_mode: str = "demo"  # "stripe" | "demo"
    stripe_secret_key: str | None = None
    stripe_webhook_secret: str | None = None
    stripe_premium_price_id: str | None = None
    currency: str = "usd"

    # Quotas (AI generations + refinements per rolling 24 hours)
    free_daily_generations: int = 10
    premium_daily_generations: int = 200

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def demo_ai(self) -> bool:
        return self.llm_mode == "demo"

    @property
    def demo_payments(self) -> bool:
        return self.payments_mode == "demo"

    def validate(self) -> "Settings":
        if self.llm_mode not in ("anthropic", "demo"):
            raise ConfigError("LLM_MODE must be 'anthropic', 'demo' or 'auto'")
        if self.payments_mode not in ("stripe", "demo"):
            raise ConfigError("PAYMENTS_MODE must be 'stripe', 'demo' or 'auto'")
        if self.anthropic_effort not in EFFORT_LEVELS:
            raise ConfigError(f"ANTHROPIC_EFFORT must be one of {', '.join(EFFORT_LEVELS)}")
        if self.payments_mode == "stripe" and not self.stripe_secret_key:
            raise ConfigError("PAYMENTS_MODE=stripe requires STRIPE_SECRET_KEY")
        if self.is_production:
            if self.secret_key == DEFAULT_SECRET or len(self.secret_key) < 32:
                raise ConfigError("Set SECRET_KEY to a random string of 32+ characters in production")
            if self.demo_payments:
                raise ConfigError("Demo payments are disabled in production: set STRIPE_SECRET_KEY")
            if not self.stripe_webhook_secret:
                raise ConfigError("Set STRIPE_WEBHOOK_SECRET in production")
            if self.demo_ai:
                raise ConfigError("Demo AI is disabled in production: configure Anthropic credentials")
        return self


def load_settings() -> Settings:
    env = os.environ

    llm_mode = env.get("LLM_MODE", "auto").strip().lower()
    if llm_mode == "auto":
        has_key = bool(env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_AUTH_TOKEN"))
        llm_mode = "anthropic" if has_key else "demo"

    stripe_key = env.get("STRIPE_SECRET_KEY") or None
    payments_mode = env.get("PAYMENTS_MODE", "auto").strip().lower()
    if payments_mode == "auto":
        payments_mode = "stripe" if stripe_key else "demo"

    return Settings(
        app_env=env.get("APP_ENV", "development").strip().lower(),
        secret_key=env.get("SECRET_KEY", DEFAULT_SECRET),
        database_url=env.get("DATABASE_URL", "sqlite:///./data/app.db"),
        base_url=env.get("BASE_URL", "http://localhost:8000").rstrip("/"),
        llm_mode=llm_mode,
        anthropic_model=env.get("ANTHROPIC_MODEL", "claude-opus-5-5"),
        anthropic_effort=env.get("ANTHROPIC_EFFORT", "medium").strip().lower(),
        payments_mode=payments_mode,
        stripe_secret_key=stripe_key,
        stripe_webhook_secret=env.get("STRIPE_WEBHOOK_SECRET") or None,
        stripe_premium_price_id=env.get("STRIPE_PREMIUM_PRICE_ID") or None,
        currency=env.get("CURRENCY", "usd").strip().lower(),
        free_daily_generations=_int("FREE_DAILY_GENERATIONS", 10),
        premium_daily_generations=_int("PREMIUM_DAILY_GENERATIONS", 200),
    ).validate()
