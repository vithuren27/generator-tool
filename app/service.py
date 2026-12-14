"""Business rules: running generations, quotas and export entitlements."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .config import Settings
from .db import Document, UsageEvent, User
from .generators import Generator
from .llm import StructuredLLM

AI_EVENT_KINDS = ("generate", "refine")


class QuotaExceeded(Exception):
    def __init__(self, limit: int):
        super().__init__(f"Daily limit of {limit} generations reached")
        self.limit = limit


# --- usage & quotas -----------------------------------------------------------


def record_usage(db: Session, user: User, kind: str, *, generator_id: str | None = None,
                 document_id: int | None = None, detail: str | None = None) -> None:
    db.add(UsageEvent(user_id=user.id, kind=kind, generator_id=generator_id,
                      document_id=document_id, detail=detail))


def generation_limit(settings: Settings, user: User) -> int:
    return settings.premium_daily_generations if user.is_premium else settings.free_daily_generations


def generations_used(db: Session, user: User) -> int:
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    return db.scalar(
        select(func.count(UsageEvent.id)).where(
            UsageEvent.user_id == user.id,
            UsageEvent.kind.in_(AI_EVENT_KINDS),
            UsageEvent.created_at >= since,
        )
    ) or 0


def check_quota(db: Session, settings: Settings, user: User) -> None:
    limit = generation_limit(settings, user)
    if generations_used(db, user) >= limit:
        raise QuotaExceeded(limit)


# --- generation ---------------------------------------------------------------


def run_generation(
    llm: StructuredLLM | None,
    gen: Generator,
    inputs: dict[str, Any],
    user_id: int,
    *,
    current: dict[str, Any] | None = None,
    instruction: str | None = None,
) -> dict[str, Any]:
    """Return validated, normalized output. With no LLM configured, return demo output."""
    if llm is None:
        return gen.demo_output(inputs)
    if instruction and current is not None:
        prompt = gen.refine_prompt(inputs, current, instruction)
    else:
        prompt = gen.build_prompt(inputs)
    result = llm.generate(system=gen.system_prompt, prompt=prompt, output_model=gen.output_model, user_id=user_id)
    return gen.normalize_output(result)


# --- exports ------------------------------------------------------------------


def can_export(user: User, doc: Document) -> bool:
    return doc.unlocked or user.is_premium


def unlock_with_credit(db: Session, user: User, doc: Document) -> bool:
    """Spend one export credit to unlock all formats of ``doc``. Returns success."""
    if doc.unlocked:
        return True
    # Atomic decrement: never goes below zero, even with concurrent requests.
    result = db.execute(
        update(User)
        .where(User.id == user.id, User.export_credits > 0)
        .values(export_credits=User.export_credits - 1)
    )
    if result.rowcount != 1:
        db.rollback()
        return False
    doc.unlocked = True
    doc.unlocked_via = "credit"
    record_usage(db, user, "unlock", generator_id=doc.generator_id, document_id=doc.id)
    db.commit()
    db.refresh(user)
    return True


def mark_premium_unlock(db: Session, user: User, doc: Document) -> None:
    """Exports made while premium stay downloadable after the plan ends."""
    if user.is_premium and not doc.unlocked:
        doc.unlocked = True
        doc.unlocked_via = "premium"
