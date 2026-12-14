"""Payments: export credits (pay per export) and the Premium subscription.

Stripe mode uses Stripe Checkout for purchases, webhooks for fulfilment and the
Stripe customer portal for managing the subscription. Demo mode (local
development only, refused in production) simulates purchases so the whole
flow can be tried without a Stripe account.

Fulfilment is idempotent: every purchase is recorded under its Checkout
Session id (unique), so a webhook and the success-page redirect can both try
to fulfil the same session and credits are granted exactly once.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import stripe
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import Settings
from .db import PREMIUM_STATUSES, Payment, User

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    kind: str  # "credits" | "subscription"
    price_cents: int
    credits: int = 0
    interval: str | None = None
    blurb: str = ""

    @property
    def price_display(self) -> str:
        dollars = self.price_cents / 100
        amount = f"${dollars:,.0f}" if self.price_cents % 100 == 0 else f"${dollars:,.2f}"
        return f"{amount}/{self.interval}" if self.interval else amount


PRODUCTS: dict[str, Product] = {
    p.id: p
    for p in (
        Product("export_1", "Single export", "credits", 299, credits=1,
                blurb="Unlock every format of one document."),
        Product("export_5", "5-export pack", "credits", 999, credits=5,
                blurb="Five documents. Save 33%."),
        Product("premium_monthly", "Premium", "subscription", 1200, interval="month",
                blurb="Unlimited exports and 20x the daily generations."),
    )
}


class BillingError(Exception):
    """A billing problem whose message is safe to show to the user."""


class WebhookError(Exception):
    pass


def _ts(value: Any) -> datetime | None:
    return datetime.fromtimestamp(int(value), tz=timezone.utc) if value else None


class Billing:
    def __init__(self, settings: Settings, stripe_client: stripe.StripeClient | None = None):
        self.settings = settings
        self.stripe = stripe_client
        if settings.payments_mode == "stripe" and self.stripe is None:
            self.stripe = stripe.StripeClient(settings.stripe_secret_key)

    @property
    def demo(self) -> bool:
        return self.settings.demo_payments

    # --- checkout -------------------------------------------------------------

    def checkout_url(self, db: Session, user: User, product: Product, return_to: str) -> str:
        if product.kind == "subscription" and user.is_premium:
            raise BillingError("You already have Premium.")
        if self.demo:
            return "/billing/demo-checkout?" + urlencode({"product": product.id, "return_to": return_to})

        params: dict[str, Any] = {
            "mode": "payment" if product.kind == "credits" else "subscription",
            "customer": self._ensure_customer(db, user),
            "client_reference_id": str(user.id),
            "line_items": [self._line_item(product)],
            "metadata": {"user_id": str(user.id), "product_id": product.id, "return_to": return_to[:400]},
            "success_url": f"{self.settings.base_url}/billing/success?session_id={{CHECKOUT_SESSION_ID}}",
            "cancel_url": f"{self.settings.base_url}/pricing?canceled=1",
            "allow_promotion_codes": True,
        }
        if product.kind == "subscription":
            params["subscription_data"] = {"metadata": {"user_id": str(user.id)}}
        try:
            session = self.stripe.v1.checkout.sessions.create(params=params)
        except stripe.StripeError as exc:
            log.error("Stripe checkout creation failed: %s", exc)
            raise BillingError("We couldn't start checkout. Please try again.") from exc
        return session.url

    def _line_item(self, product: Product) -> dict[str, Any]:
        if product.kind == "subscription" and self.settings.stripe_premium_price_id:
            return {"price": self.settings.stripe_premium_price_id, "quantity": 1}
        price_data: dict[str, Any] = {
            "currency": self.settings.currency,
            "unit_amount": product.price_cents,
            "product_data": {"name": f"AI Generator Studio - {product.name}"},
        }
        if product.interval:
            price_data["recurring"] = {"interval": product.interval}
        return {"price_data": price_data, "quantity": 1}

    def _ensure_customer(self, db: Session, user: User) -> str:
        if user.stripe_customer_id:
            return user.stripe_customer_id
        customer = self.stripe.v1.customers.create(
            params={"email": user.email, "metadata": {"user_id": str(user.id)}}
        )
        user.stripe_customer_id = customer.id
        db.commit()
        return customer.id

    def retrieve_session(self, session_id: str) -> dict[str, Any]:
        return self.stripe.v1.checkout.sessions.retrieve(session_id).to_dict()

    def portal_url(self, user: User, return_url: str) -> str:
        if not user.stripe_customer_id:
            raise BillingError("No billing account yet.")
        session = self.stripe.v1.billing_portal.sessions.create(
            params={"customer": user.stripe_customer_id, "return_url": return_url}
        )
        return session.url

    # --- fulfilment -----------------------------------------------------------

    def fulfill_checkout_session(self, db: Session, session: dict[str, Any]) -> Payment | None:
        """Grant what a completed Checkout Session paid for. Safe to call repeatedly."""
        meta = session.get("metadata") or {}
        product = PRODUCTS.get(meta.get("product_id", ""))
        try:
            user_id = int(meta.get("user_id") or session.get("client_reference_id") or 0)
        except ValueError:
            user_id = 0
        user = db.get(User, user_id) if user_id else None
        if product is None or user is None:
            log.warning("Checkout session %s has unknown product/user", session.get("id"))
            return None

        existing = db.scalar(select(Payment).where(Payment.external_id == session["id"]))
        if existing is not None:
            return existing

        if product.kind == "credits":
            if session.get("payment_status") != "paid":
                return None  # delayed payment methods finish via async_payment_succeeded
            user.export_credits = User.export_credits + product.credits
        else:
            if session.get("status") != "complete":
                return None
            sub = session.get("subscription")
            user.stripe_subscription_id = sub["id"] if isinstance(sub, dict) else sub
            user.subscription_status = "active"
        if session.get("customer") and not user.stripe_customer_id:
            customer = session["customer"]
            user.stripe_customer_id = customer["id"] if isinstance(customer, dict) else customer

        payment = Payment(
            user_id=user.id,
            provider="stripe",
            external_id=session["id"],
            product_id=product.id,
            kind=product.kind,
            amount_cents=session.get("amount_total") or product.price_cents,
            currency=session.get("currency") or self.settings.currency,
            credits_granted=product.credits,
        )
        db.add(payment)
        try:
            db.commit()
        except IntegrityError:
            # Another request fulfilled this session at the same moment.
            db.rollback()
            return db.scalar(select(Payment).where(Payment.external_id == session["id"]))
        db.refresh(user)
        log.info("Fulfilled %s for user %s (session %s)", product.id, user.id, session["id"])
        return payment

    def sync_subscription(self, db: Session, sub: dict[str, Any]) -> None:
        """Mirror a Stripe subscription's status onto the user."""
        user = db.scalar(select(User).where(User.stripe_subscription_id == sub["id"]))
        if user is None and sub.get("customer"):
            user = db.scalar(select(User).where(User.stripe_customer_id == sub["customer"]))
        if user is None:
            user_id = (sub.get("metadata") or {}).get("user_id")
            user = db.get(User, int(user_id)) if user_id and str(user_id).isdigit() else None
        if user is None:
            log.warning("No user for subscription %s", sub.get("id"))
            return
        status = sub.get("status") or "canceled"
        # Don't let a late event about an old subscription override a newer one.
        if user.stripe_subscription_id and user.stripe_subscription_id != sub["id"] and status not in PREMIUM_STATUSES:
            return
        user.stripe_subscription_id = sub["id"]
        user.subscription_status = status
        items = (sub.get("items") or {}).get("data") or [{}]
        user.premium_renews_at = _ts(sub.get("current_period_end") or items[0].get("current_period_end"))
        db.commit()

    # --- webhooks -------------------------------------------------------------

    def parse_webhook(self, payload: bytes, signature: str | None) -> dict[str, Any]:
        if not self.settings.stripe_webhook_secret or self.stripe is None:
            raise WebhookError("Webhooks are not configured")
        try:
            event = self.stripe.construct_event(payload, signature, self.settings.stripe_webhook_secret)
        except (ValueError, stripe.SignatureVerificationError) as exc:
            raise WebhookError("Invalid webhook signature") from exc
        return event.to_dict()

    def handle_event(self, db: Session, event: dict[str, Any]) -> None:
        kind = event.get("type", "")
        obj = event.get("data", {}).get("object", {})
        if kind in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
            self.fulfill_checkout_session(db, obj)
        elif kind in ("customer.subscription.created", "customer.subscription.updated",
                      "customer.subscription.deleted"):
            self.sync_subscription(db, obj)
        else:
            log.debug("Ignoring Stripe event %s", kind)

    # --- demo mode ------------------------------------------------------------

    def demo_purchase(self, db: Session, user: User, product: Product) -> Payment:
        if not self.demo:
            raise BillingError("Demo purchases are disabled.")
        if product.kind == "credits":
            user.export_credits = User.export_credits + product.credits
        else:
            user.subscription_status = "active"
            user.premium_renews_at = datetime.now(timezone.utc) + timedelta(days=30)
        payment = Payment(
            user_id=user.id, provider="demo", external_id=f"demo_{uuid.uuid4().hex}",
            product_id=product.id, kind=product.kind, amount_cents=product.price_cents,
            currency=self.settings.currency, credits_granted=product.credits,
        )
        db.add(payment)
        db.commit()
        db.refresh(user)
        return payment

    def demo_cancel(self, db: Session, user: User) -> None:
        if not self.demo:
            raise BillingError("Demo billing is disabled.")
        user.subscription_status = "canceled"
        user.premium_renews_at = None
        db.commit()
