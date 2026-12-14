"""End-to-end flows through the web app (demo AI, demo payments)."""

from __future__ import annotations

import io
import zipfile
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import Document, User
from app.main import create_app

from .conftest import SAMPLE_INPUTS, Browser


def get_user(app, email="user@example.com") -> User:
    with app.state.SessionLocal() as db:
        return db.scalar(select(User).where(User.email == email))


# --- auth -----------------------------------------------------------------------


def test_signup_login_logout(browser):
    browser.signup("a@example.com", "password123")
    assert "a@example.com" in browser.client.get("/account").text
    browser.post("/logout", token_page="/account")
    assert browser.client.get("/account", follow_redirects=False).status_code == 303

    bad = browser.post("/login", {"email": "a@example.com", "password": "wrong-password"}, token_page="/login")
    assert bad.status_code == 401
    good = browser.post("/login", {"email": "A@Example.com ", "password": "password123", "next": "/documents"},
                        token_page="/login")
    assert good.status_code == 303 and good.headers["location"] == "/documents"


def test_signup_validation_and_duplicates(browser):
    r = browser.post("/signup", {"email": "not-an-email", "password": "short"}, token_page="/signup")
    assert r.status_code == 422
    assert "valid email" in r.text and "at least 8" in r.text
    browser.signup("dup@example.com")
    browser.post("/logout", token_page="/account")
    r = browser.post("/signup", {"email": "dup@example.com", "password": "password123"}, token_page="/signup")
    assert r.status_code == 422 and "already exists" in r.text


def test_post_without_csrf_token_is_rejected(browser):
    r = browser.client.post("/signup", data={"email": "x@example.com", "password": "password123"})
    assert r.status_code == 400
    assert get_user(browser.client.app, "x@example.com") is None


def test_open_redirects_are_blocked(browser):
    r = browser.post("/signup", {"email": "r@example.com", "password": "password123", "next": "//evil.example"},
                     token_page="/signup")
    assert r.headers["location"] == "/"


def test_pages_require_login(browser):
    for path in ("/documents", "/account", "/documents/1"):
        r = browser.client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login?next=")


# --- generation -------------------------------------------------------------------


@pytest.mark.parametrize("gen_id", list(SAMPLE_INPUTS))
def test_every_generator_creates_a_previewable_document(user_browser, gen_id):
    doc_id = user_browser.generate(gen_id)
    page = user_browser.client.get(f"/documents/{doc_id}")
    assert page.status_code == 200
    assert "paper-locked" in page.text and "paper-ribbon" in page.text
    assert "Export for $2.99" in page.text  # a new user has no credits yet
    assert "/export/" not in page.text


def test_anonymous_submit_redirects_to_signup(browser):
    r = browser.post("/tools/names", SAMPLE_INPUTS["names"], token_page="/tools/names")
    assert r.status_code == 303 and r.headers["location"].startswith("/signup?next=")


def test_validation_errors_rerender_form_with_values(user_browser):
    data = {**SAMPLE_INPUTS["resume"], "full_name": "", "style": "Not an option"}
    r = user_browser.post("/tools/resume", data, token_page="/tools/resume")
    assert r.status_code == 422
    assert "This field is required." in r.text and "Choose one of the options." in r.text
    assert "Acme Corp" in r.text  # other answers are kept


def test_daily_quota(tmp_path):
    from .conftest import make_settings

    app = create_app(make_settings(tmp_path, free_daily_generations=2), llm=None)
    with TestClient(app) as client:
        b = Browser(client)
        b.signup()
        b.generate("names")
        doc_id = b.generate("names")
        r = b.post("/tools/names", SAMPLE_INPUTS["names"], token_page="/tools/names")
        assert r.status_code == 429 and "Upgrade to Premium" in r.text
        refine = b.post(f"/documents/{doc_id}/refine", {"instruction": "shorter"}, token_page=f"/documents/{doc_id}")
        assert refine.status_code == 303
        assert "used all 2 generations" in client.get(f"/documents/{doc_id}").text


def test_documents_are_private(browser):
    browser.signup("owner@example.com")
    doc_id = browser.generate("names")
    browser.post("/logout", token_page="/account")
    browser.signup("other@example.com")
    assert browser.client.get(f"/documents/{doc_id}").status_code == 404
    assert browser.client.get(f"/documents/{doc_id}/export/pdf").status_code == 404
    r = browser.post(f"/documents/{doc_id}/delete", token_page="/account")
    assert r.status_code == 404


def test_refine_and_edit_answers(user_browser):
    doc_id = user_browser.generate("cover_letter")
    r = user_browser.post(f"/documents/{doc_id}/refine", {"instruction": "Make it shorter"},
                          token_page=f"/documents/{doc_id}")
    assert r.status_code == 303
    page = user_browser.client.get(f"/documents/{doc_id}").text
    assert "revision 2" in page
    form = user_browser.client.get(f"/tools/cover_letter?from_doc={doc_id}").text
    assert "Northwind" in form


def test_delete_document(user_browser):
    doc_id = user_browser.generate("names")
    r = user_browser.post(f"/documents/{doc_id}/delete", token_page=f"/documents/{doc_id}")
    assert r.status_code == 303
    assert user_browser.client.get(f"/documents/{doc_id}").status_code == 404


# --- exports & payments --------------------------------------------------------------


def test_export_is_locked_until_paid(user_browser):
    doc_id = user_browser.generate("resume")
    r = user_browser.client.get(f"/documents/{doc_id}/export/pdf", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/documents/{doc_id}"

    # No credits yet: unlocking sends you to pricing, keeping your place.
    r = user_browser.post(f"/documents/{doc_id}/unlock", token_page=f"/documents/{doc_id}")
    assert r.headers["location"].startswith("/pricing?return_to=")


def test_pay_per_export_flow(user_browser):
    app = user_browser.client.app
    doc_id = user_browser.generate("resume")
    other_id = user_browser.generate("names")

    # Buy a 5-pack through demo checkout from the pricing page.
    r = user_browser.post("/billing/checkout", {"product_id": "export_5", "return_to": "/account"})
    assert r.headers["location"].startswith("/billing/demo-checkout?")
    r = user_browser.post("/billing/demo-checkout", {"product_id": "export_5", "return_to": "/account"})
    assert r.status_code == 303
    assert get_user(app).export_credits == 5

    r = user_browser.post(f"/documents/{doc_id}/unlock", token_page=f"/documents/{doc_id}")
    assert r.headers["location"] == f"/documents/{doc_id}"
    assert get_user(app).export_credits == 4

    # Unlocking again is free; every format downloads, repeatedly.
    user_browser.post(f"/documents/{doc_id}/unlock", token_page=f"/documents/{doc_id}")
    assert get_user(app).export_credits == 4
    for fmt, magic in (("pdf", b"%PDF"), ("docx", b"PK"), ("md", b"# Jordan Rivera")):
        for _ in range(2):
            r = user_browser.client.get(f"/documents/{doc_id}/export/{fmt}")
            assert r.status_code == 200 and r.content.startswith(magic)
            assert "attachment" in r.headers["content-disposition"]

    # The other document is still locked.
    assert user_browser.client.get(f"/documents/{other_id}/export/pdf", follow_redirects=False).status_code == 303


def test_buying_from_a_document_unlocks_it(user_browser):
    app = user_browser.client.app
    doc_id = user_browser.generate("logo")
    r = user_browser.post("/billing/demo-checkout", {"product_id": "export_1", "return_to": f"/documents/{doc_id}"})
    assert r.headers["location"] == f"/documents/{doc_id}"
    assert get_user(app).export_credits == 0
    with app.state.SessionLocal() as db:
        assert db.get(Document, doc_id).unlocked
    r = user_browser.client.get(f"/documents/{doc_id}/export/zip")
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "brief.md" in names and sum(n.endswith(".svg") for n in names) == 3


def test_premium_unlimited_exports_and_cancel(user_browser):
    app = user_browser.client.app
    doc_id = user_browser.generate("meal_plan")
    user_browser.post("/billing/demo-checkout", {"product_id": "premium_monthly", "return_to": "/account"})
    assert get_user(app).is_premium

    r = user_browser.client.get(f"/documents/{doc_id}/export/csv")
    assert r.status_code == 200 and r.content.decode("utf-8-sig").startswith("Category,Item,Quantity")

    # Buying Premium twice is refused.
    r = user_browser.post("/billing/checkout", {"product_id": "premium_monthly"})
    assert r.headers["location"] == "/pricing"

    # After cancelling, documents exported while premium stay unlocked; new ones don't.
    new_id = user_browser.generate("names")
    user_browser.post("/billing/demo-cancel", token_page="/account")
    assert not get_user(app).is_premium
    assert user_browser.client.get(f"/documents/{doc_id}/export/pdf").status_code == 200
    assert user_browser.client.get(f"/documents/{new_id}/export/pdf", follow_redirects=False).status_code == 303


def test_unknown_export_format_is_404(user_browser):
    doc_id = user_browser.generate("names")
    user_browser.post("/billing/demo-checkout", {"product_id": "premium_monthly"})
    assert user_browser.client.get(f"/documents/{doc_id}/export/docx").status_code == 404


def test_demo_checkout_disabled_with_stripe(tmp_path):
    from .conftest import make_settings

    settings = replace(make_settings(tmp_path), payments_mode="stripe", stripe_secret_key="sk_test_x",
                       stripe_webhook_secret="whsec_x")
    app = create_app(settings, llm=None, stripe_client=object())
    with TestClient(app) as client:
        b = Browser(client)
        b.signup()
        assert client.get("/billing/demo-checkout?product=export_1").status_code == 404
        r = b.post("/billing/demo-checkout", {"product_id": "export_5"})
        assert r.status_code == 404
        assert get_user(app).export_credits == 0


def test_security_headers(browser):
    r = browser.client.get("/")
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
