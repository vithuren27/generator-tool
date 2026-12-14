"""Stripe mode: checkout creation, signed webhooks, idempotent fulfilment, subscriptions."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
import stripe
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import Payment, User
from app.main import create_app

from .conftest import Browser, make_settings

WEBHOOK_SECRET = "whsec_test_secret"


class FakeStripe:
    """Records API calls; verifies webhook signatures with the real SDK."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.sessions: dict[str, dict] = {}
        self._real = stripe.StripeClient("sk_test_dummy")
        fake = self

        class Sessions:
            def create(self, params):
                fake.calls.append(("checkout.create", params))
                return SimpleNamespace(id="cs_test_1", url="https://checkout.stripe.com/c/pay/cs_test_1")

            def retrieve(self, session_id):
                fake.calls.append(("checkout.retrieve", {"id": session_id}))
                return stripe.StripeObject.construct_from(fake.sessions[session_id], "sk_test_dummy")

        class Customers:
            def create(self, params):
                fake.calls.append(("customers.create", params))
                return SimpleNamespace(id="cus_test_1")

        class Portal:
            def create(self, params):
                fake.calls.append(("portal.create", params))
                return SimpleNamespace(url="https://billing.stripe.com/p/session/test")

        self.v1 = SimpleNamespace(
            checkout=SimpleNamespace(sessions=Sessions()),
            customers=Customers(),
            billing_portal=SimpleNamespace(sessions=Portal()),
        )

    def construct_event(self, payload, sig_header, secret):
        return self._real.construct_event(payload, sig_header, secret)


def signed(event: dict, secret: str = WEBHOOK_SECRET) -> tuple[bytes, str]:
    payload = json.dumps(event)
    ts = int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.{payload}".encode(), hashlib.sha256).hexdigest()
    return payload.encode(), f"t={ts},v1={sig}"


def event(kind: str, obj: dict) -> dict:
    return {"id": f"evt_{kind}", "object": "event", "type": kind, "data": {"object": obj}}


def paid_session(user_id: int, product_id: str = "export_5", session_id: str = "cs_test_1", **extra) -> dict:
    base = {
        "id": session_id, "object": "checkout.session", "mode": "payment", "status": "complete",
        "payment_status": "paid", "client_reference_id": str(user_id), "customer": "cus_test_1",
        "amount_total": 999, "currency": "usd",
        "metadata": {"user_id": str(user_id), "product_id": product_id, "return_to": "/account"},
    }
    base.update(extra)
    return base


@pytest.fixture
def fake_stripe():
    return FakeStripe()


@pytest.fixture
def stripe_app(tmp_path, fake_stripe):
    settings = replace(make_settings(tmp_path), payments_mode="stripe", stripe_secret_key="sk_test_dummy",
                       stripe_webhook_secret=WEBHOOK_SECRET)
    return create_app(settings, llm=None, stripe_client=fake_stripe)


@pytest.fixture
def sb(stripe_app):
    with TestClient(stripe_app) as client:
        b = Browser(client)
        b.signup()
        yield b


def user_of(app) -> User:
    with app.state.SessionLocal() as db:
        return db.scalar(select(User))


def payment_count(app) -> int:
    with app.state.SessionLocal() as db:
        return db.scalar(select(func.count(Payment.id)))


def post_webhook(client, evt, secret=WEBHOOK_SECRET):
    payload, sig = signed(evt, secret)
    return client.post("/billing/webhook", content=payload,
                       headers={"stripe-signature": sig, "content-type": "application/json"})


def test_checkout_session_parameters(sb, fake_stripe):
    r = sb.post("/billing/checkout", {"product_id": "export_5", "return_to": "/documents/9"})
    assert r.status_code == 303 and r.headers["location"].startswith("https://checkout.stripe.com/")

    kind, customer = fake_stripe.calls[0]
    assert kind == "customers.create" and customer["email"] == "user@example.com"
    kind, params = fake_stripe.calls[1]
    assert kind == "checkout.create"
    assert params["mode"] == "payment"
    assert params["customer"] == "cus_test_1"
    assert params["line_items"][0]["price_data"]["unit_amount"] == 999
    assert params["metadata"]["product_id"] == "export_5"
    assert params["metadata"]["return_to"] == "/documents/9"
    assert params["success_url"].endswith("/billing/success?session_id={CHECKOUT_SESSION_ID}")

    sb.post("/billing/checkout", {"product_id": "premium_monthly"})
    _, params = fake_stripe.calls[-1]
    assert params["mode"] == "subscription"
    assert params["line_items"][0]["price_data"]["recurring"] == {"interval": "month"}
    assert sum(1 for k, _ in fake_stripe.calls if k == "customers.create") == 1  # customer reused


def test_webhook_grants_credits_exactly_once(sb, stripe_app):
    uid = user_of(stripe_app).id
    evt = event("checkout.session.completed", paid_session(uid))
    assert post_webhook(sb.client, evt).status_code == 200
    assert post_webhook(sb.client, evt).status_code == 200  # Stripe retries happen
    assert user_of(stripe_app).export_credits == 5
    assert payment_count(stripe_app) == 1


def test_webhook_rejects_bad_signatures(sb, stripe_app):
    uid = user_of(stripe_app).id
    evt = event("checkout.session.completed", paid_session(uid))
    assert post_webhook(sb.client, evt, secret="whsec_wrong").status_code == 400
    r = sb.client.post("/billing/webhook", content=json.dumps(evt).encode())
    assert r.status_code == 400
    assert user_of(stripe_app).export_credits == 0


def test_unpaid_session_waits_for_async_payment(sb, stripe_app):
    uid = user_of(stripe_app).id
    pending = paid_session(uid, payment_status="unpaid")
    post_webhook(sb.client, event("checkout.session.completed", pending))
    assert user_of(stripe_app).export_credits == 0
    post_webhook(sb.client, event("checkout.session.async_payment_succeeded", {**pending, "payment_status": "paid"}))
    assert user_of(stripe_app).export_credits == 5


def test_success_page_fulfils_and_unlocks_document(sb, stripe_app, fake_stripe):
    uid = user_of(stripe_app).id
    doc_id = sb.generate("names")
    session = paid_session(uid, "export_1", "cs_test_doc", amount_total=299)
    session["metadata"]["return_to"] = f"/documents/{doc_id}"
    fake_stripe.sessions["cs_test_doc"] = session

    r = sb.client.get("/billing/success?session_id=cs_test_doc", follow_redirects=False)
    assert r.headers["location"] == f"/documents/{doc_id}"
    assert sb.client.get(f"/documents/{doc_id}/export/pdf").status_code == 200
    assert user_of(stripe_app).export_credits == 0  # the credit went to the document

    # The webhook arriving afterwards doesn't grant the credit a second time.
    post_webhook(sb.client, event("checkout.session.completed", session))
    assert user_of(stripe_app).export_credits == 0
    assert payment_count(stripe_app) == 1


def test_success_page_rejects_other_users_sessions(sb, fake_stripe):
    fake_stripe.sessions["cs_test_other"] = paid_session(999, session_id="cs_test_other")
    assert sb.client.get("/billing/success?session_id=cs_test_other").status_code == 404


def test_subscription_lifecycle(sb, stripe_app):
    uid = user_of(stripe_app).id
    checkout = {
        "id": "cs_test_sub", "object": "checkout.session", "mode": "subscription", "status": "complete",
        "payment_status": "paid", "client_reference_id": str(uid), "customer": "cus_test_1",
        "subscription": "sub_123", "amount_total": 1200, "currency": "usd",
        "metadata": {"user_id": str(uid), "product_id": "premium_monthly", "return_to": "/account"},
    }
    post_webhook(sb.client, event("checkout.session.completed", checkout))
    user = user_of(stripe_app)
    assert user.is_premium and user.stripe_subscription_id == "sub_123"

    renews = int(time.time()) + 30 * 86400
    sub = {"id": "sub_123", "object": "subscription", "customer": "cus_test_1", "status": "past_due",
           "items": {"object": "list", "data": [{"id": "si_1", "current_period_end": renews}]}}
    post_webhook(sb.client, event("customer.subscription.updated", sub))
    user = user_of(stripe_app)
    assert user.is_premium  # keeps access while Stripe retries the card
    assert user.premium_renews_at is not None

    post_webhook(sb.client, event("customer.subscription.deleted", {**sub, "status": "canceled"}))
    assert not user_of(stripe_app).is_premium

    # A stale event about an old subscription can't revoke a newer one.
    post_webhook(sb.client, event("customer.subscription.updated", {**sub, "id": "sub_new", "status": "active"}))
    post_webhook(sb.client, event("customer.subscription.deleted", {**sub, "status": "canceled"}))
    assert user_of(stripe_app).is_premium


def test_billing_portal(sb, stripe_app, fake_stripe):
    sb.post("/billing/checkout", {"product_id": "export_1"})  # creates the Stripe customer
    r = sb.post("/billing/portal", token_page="/account")
    assert r.headers["location"].startswith("https://billing.stripe.com/")
    _, params = fake_stripe.calls[-1]
    assert params == {"customer": "cus_test_1", "return_url": "http://testserver/account"}
