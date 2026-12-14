"""HTTP routes: pages, generation, exports, billing and auth."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Annotated, Any, Iterator
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .auth import (
    LoginRequired,
    check_csrf,
    csrf_token,
    hash_password,
    login_session,
    logout_session,
    normalize_email,
    safe_next,
    session_user_id,
    validate_signup,
    verify_password,
)
from .billing import PRODUCTS, Billing, BillingError, WebhookError
from .db import Document, Payment, User
from .exporters import export_document, export_filename
from .generators import GENERATORS, Generator, get_generator
from .llm import GenerationError
from .service import (
    QuotaExceeded,
    can_export,
    check_quota,
    generation_limit,
    generations_used,
    mark_premium_unlock,
    record_usage,
    run_generation,
    unlock_with_credit,
)
from .svg import svg_data_uri

log = logging.getLogger(__name__)
router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["svg_uri"] = svg_data_uri
templates.env.filters["date"] = lambda d: d.strftime("%b %d, %Y").replace(" 0", " ") if d else ""

MAX_INSTRUCTION_CHARS = 1000


# --- dependencies & helpers --------------------------------------------------


def get_db(request: Request) -> Iterator[Session]:
    db = request.app.state.SessionLocal()
    try:
        yield db
    finally:
        db.close()


DB = Annotated[Session, Depends(get_db)]


def current_user(request: Request, db: DB) -> User | None:
    uid = session_user_id(request)
    user = db.get(User, uid) if uid else None
    if uid and user is None:
        logout_session(request)  # account was deleted
    request.state.user = user
    return user


def require_user(request: Request, user: Annotated[User | None, Depends(current_user)]) -> User:
    if user is None:
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        raise LoginRequired(target)
    return user


MaybeUser = Annotated[User | None, Depends(current_user)]
CurrentUser = Annotated[User, Depends(require_user)]


def flash(request: Request, message: str, kind: str = "info") -> None:
    request.session.setdefault("_flashes", []).append([kind, message])


def render(request: Request, name: str, context: dict[str, Any] | None = None, status_code: int = 200):
    settings = request.app.state.settings
    user = getattr(request.state, "user", None)
    ctx = {
        "user": user,
        "settings": settings,
        "generators": GENERATORS,
        "flashes": request.session.pop("_flashes", []),
        "csrf": csrf_token(request),
        "credits_left": user.export_credits if user else 0,
        "products": PRODUCTS,
    }
    ctx.update(context or {})
    return templates.TemplateResponse(request, name, ctx, status_code=status_code)


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


async def checked_form(request: Request):
    form = await request.form()
    check_csrf(request, form.get("csrf_token"))
    return form


def billing_of(request: Request) -> Billing:
    return request.app.state.billing


def load_document(db: Session, user: User, doc_id: int) -> tuple[Document, Generator]:
    doc = db.get(Document, doc_id)
    if doc is None or doc.user_id != user.id:
        raise HTTPException(404)
    gen = get_generator(doc.generator_id)
    if gen is None:
        raise HTTPException(404)
    return doc, gen


def auto_unlock_after_purchase(db: Session, user: User, return_to: str) -> bool:
    """A credit bought from a document's page unlocks that document right away."""
    match = re.fullmatch(r"/documents/(\d+)", return_to or "")
    if not match:
        return False
    doc = db.get(Document, int(match.group(1)))
    if doc is None or doc.user_id != user.id or doc.unlocked:
        return False
    if user.is_premium:
        mark_premium_unlock(db, user, doc)
        db.commit()
        return True
    return unlock_with_credit(db, user, doc)


# --- pages -------------------------------------------------------------------


@router.get("/")
def home(request: Request, user: MaybeUser):
    return render(request, "index.html")


@router.get("/healthz")
def healthz():
    return {"ok": True}


@router.get("/tools/{gen_id}")
def tool_form(request: Request, gen_id: str, user: MaybeUser, db: DB, from_doc: int | None = None):
    gen = get_generator(gen_id)
    if gen is None:
        raise HTTPException(404)
    values = {f.name: f.default for f in gen.fields}
    if from_doc and user:
        doc = db.get(Document, from_doc)
        if doc and doc.user_id == user.id and doc.generator_id == gen.id:
            values.update(doc.inputs)
    return render(request, "generator.html", {"gen": gen, "values": values, "errors": {}, **_quota_ctx(request, db, user)})


def _quota_ctx(request: Request, db: Session, user: User | None) -> dict[str, Any]:
    if user is None:
        return {"quota_used": 0, "quota_limit": request.app.state.settings.free_daily_generations}
    return {"quota_used": generations_used(db, user), "quota_limit": generation_limit(request.app.state.settings, user)}


@router.post("/tools/{gen_id}")
async def tool_submit(request: Request, gen_id: str, user: MaybeUser, db: DB):
    gen = get_generator(gen_id)
    if gen is None:
        raise HTTPException(404)
    form = await checked_form(request)
    if user is None:
        flash(request, "Create a free account to generate. Your answers are saved in this browser.")
        return redirect(f"/signup?next={quote('/tools/' + gen.id)}")

    inputs, errors = gen.parse_inputs(form)

    def again(error: str | None = None, status: int = 422):
        return render(request, "generator.html", {
            "gen": gen, "values": inputs,
            "errors": errors, "form_error": error, **_quota_ctx(request, db, user),
        }, status_code=status)

    if errors:
        return again("Please fix the highlighted fields.")
    try:
        check_quota(db, request.app.state.settings, user)
    except QuotaExceeded as exc:
        hint = "" if user.is_premium else " Upgrade to Premium for a higher limit."
        return again(f"You've used all {exc.limit} generations for the last 24 hours.{hint}", 429)

    try:
        output = await run_in_threadpool(run_generation, request.app.state.llm, gen, inputs, user.id)
    except GenerationError as exc:
        return again(str(exc), 502)

    doc = Document(
        user_id=user.id, generator_id=gen.id, title=gen.title(inputs, output)[:255],
        inputs_json=json.dumps(inputs), output_json=json.dumps(output),
    )
    db.add(doc)
    db.flush()
    record_usage(db, user, "generate", generator_id=gen.id, document_id=doc.id)
    db.commit()
    return redirect(f"/documents/{doc.id}?new=1")


@router.get("/documents")
def documents(request: Request, user: CurrentUser, db: DB):
    docs = db.scalars(
        select(Document).where(Document.user_id == user.id).order_by(Document.updated_at.desc())
    ).all()
    return render(request, "documents.html", {"docs": docs})


@router.get("/documents/{doc_id}")
def document_page(request: Request, doc_id: int, user: CurrentUser, db: DB):
    doc, gen = load_document(db, user, doc_id)
    inputs, output = doc.inputs, doc.output
    return render(request, "document.html", {
        "doc": doc, "gen": gen, "blocks": gen.blocks(inputs, output),
        "exportable": can_export(user, doc), **_quota_ctx(request, db, user),
    })


@router.post("/documents/{doc_id}/refine")
async def document_refine(request: Request, doc_id: int, user: CurrentUser, db: DB):
    form = await checked_form(request)
    doc, gen = load_document(db, user, doc_id)
    instruction = str(form.get("instruction") or "").strip()
    if not instruction:
        flash(request, "Describe what you'd like to change.", "error")
        return redirect(f"/documents/{doc.id}")
    if len(instruction) > MAX_INSTRUCTION_CHARS:
        flash(request, f"Keep refinement requests under {MAX_INSTRUCTION_CHARS} characters.", "error")
        return redirect(f"/documents/{doc.id}")
    try:
        check_quota(db, request.app.state.settings, user)
    except QuotaExceeded as exc:
        flash(request, f"You've used all {exc.limit} generations for the last 24 hours.", "error")
        return redirect(f"/documents/{doc.id}")

    inputs = doc.inputs
    try:
        output = await run_in_threadpool(
            run_generation, request.app.state.llm, gen, inputs, user.id,
            current=doc.output, instruction=instruction,
        )
    except GenerationError as exc:
        flash(request, str(exc), "error")
        return redirect(f"/documents/{doc.id}")

    doc.output_json = json.dumps(output)
    doc.title = gen.title(inputs, output)[:255]
    doc.revision += 1
    record_usage(db, user, "refine", generator_id=gen.id, document_id=doc.id)
    db.commit()
    if request.app.state.llm is None:
        flash(request, "Demo mode regenerates sample output. Connect Claude to apply your changes.")
    else:
        flash(request, "Updated with your changes.", "success")
    return redirect(f"/documents/{doc.id}")


@router.post("/documents/{doc_id}/unlock")
async def document_unlock(request: Request, doc_id: int, user: CurrentUser, db: DB):
    await checked_form(request)
    doc, gen = load_document(db, user, doc_id)
    if user.is_premium:
        mark_premium_unlock(db, user, doc)
        db.commit()
        flash(request, "Unlocked with Premium.", "success")
    elif unlock_with_credit(db, user, doc):
        flash(request, "Unlocked! Download any format, as often as you like.", "success")
    else:
        flash(request, "You're out of export credits. Pick a pack or go Premium.", "error")
        return redirect(f"/pricing?return_to={quote(f'/documents/{doc.id}')}")
    return redirect(f"/documents/{doc.id}")


@router.get("/documents/{doc_id}/export/{fmt}")
def document_export(request: Request, doc_id: int, fmt: str, user: CurrentUser, db: DB):
    doc, gen = load_document(db, user, doc_id)
    if fmt not in gen.export_formats:
        raise HTTPException(404)
    if not can_export(user, doc):
        flash(request, "Unlock this document to download it.", "error")
        return redirect(f"/documents/{doc.id}")
    file = export_document(gen, fmt, doc.inputs, doc.output, doc.title)
    mark_premium_unlock(db, user, doc)
    record_usage(db, user, "export", generator_id=gen.id, document_id=doc.id, detail=fmt)
    db.commit()
    filename = export_filename(doc.title, file.extension)
    return Response(
        file.content,
        media_type=file.media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/documents/{doc_id}/delete")
async def document_delete(request: Request, doc_id: int, user: CurrentUser, db: DB):
    await checked_form(request)
    doc, _ = load_document(db, user, doc_id)
    db.delete(doc)
    db.commit()
    flash(request, "Document deleted.")
    return redirect("/documents")


# --- billing -----------------------------------------------------------------


@router.get("/pricing")
def pricing(request: Request, user: MaybeUser, return_to: str | None = None, canceled: int = 0):
    if canceled:
        flash(request, "Checkout canceled. You haven't been charged.")
        return redirect("/pricing")
    return render(request, "pricing.html", {"return_to": safe_next(return_to, "")})


@router.post("/billing/checkout")
async def billing_checkout(request: Request, user: CurrentUser, db: DB):
    form = await checked_form(request)
    product = PRODUCTS.get(str(form.get("product_id")))
    if product is None:
        raise HTTPException(404)
    return_to = safe_next(str(form.get("return_to") or ""), "/account")
    try:
        url = billing_of(request).checkout_url(db, user, product, return_to)
    except BillingError as exc:
        flash(request, str(exc), "error")
        return redirect("/pricing")
    return redirect(url)


@router.get("/billing/success")
def billing_success(request: Request, user: CurrentUser, db: DB, session_id: str = ""):
    billing = billing_of(request)
    if billing.demo or not session_id.startswith("cs_"):
        return redirect("/account")
    try:
        session = billing.retrieve_session(session_id)
    except Exception:  # noqa: BLE001 - any Stripe failure: the webhook will still fulfil
        log.exception("Could not retrieve checkout session %s", session_id)
        flash(request, "Thanks! Your purchase will appear in a moment.")
        return redirect("/account")
    if session.get("client_reference_id") != str(user.id):
        raise HTTPException(404)
    payment = billing.fulfill_checkout_session(db, session)
    return_to = safe_next((session.get("metadata") or {}).get("return_to"), "/account")
    if payment is None:
        flash(request, "Thanks! Your payment is processing; we'll add it as soon as it clears.")
    elif auto_unlock_after_purchase(db, user, return_to):
        flash(request, "Payment received and your document is unlocked. Thank you!", "success")
    else:
        flash(request, "Payment received. Thank you!", "success")
    return redirect(return_to)


@router.post("/billing/webhook")
async def billing_webhook(request: Request, db: DB):
    billing = billing_of(request)
    payload = await request.body()
    try:
        event = billing.parse_webhook(payload, request.headers.get("stripe-signature"))
    except WebhookError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    billing.handle_event(db, event)
    return {"received": True}


@router.post("/billing/portal")
async def billing_portal(request: Request, user: CurrentUser):
    await checked_form(request)
    billing = billing_of(request)
    if billing.demo:
        return redirect("/account")
    try:
        url = billing.portal_url(user, f"{request.app.state.settings.base_url}/account")
    except BillingError as exc:
        flash(request, str(exc), "error")
        return redirect("/account")
    return redirect(url)


@router.get("/billing/demo-checkout")
def demo_checkout(request: Request, user: CurrentUser, product: str = "", return_to: str = ""):
    if not billing_of(request).demo or product not in PRODUCTS:
        raise HTTPException(404)
    return render(request, "demo_checkout.html", {
        "product": PRODUCTS[product], "return_to": safe_next(return_to, "/account"),
    })


@router.post("/billing/demo-checkout")
async def demo_checkout_submit(request: Request, user: CurrentUser, db: DB):
    form = await checked_form(request)
    billing = billing_of(request)
    product = PRODUCTS.get(str(form.get("product_id")))
    if not billing.demo or product is None:
        raise HTTPException(404)
    if product.kind == "subscription" and user.is_premium:
        flash(request, "You already have Premium.")
        return redirect("/account")
    billing.demo_purchase(db, user, product)
    return_to = safe_next(str(form.get("return_to") or ""), "/account")
    if product.kind == "subscription":
        message = "Premium is active."
    else:
        message = f"Added {product.credits} export credit{'s' if product.credits > 1 else ''}."
    if auto_unlock_after_purchase(db, user, return_to):
        message += " Your document is unlocked."
    flash(request, f"Demo purchase complete. {message}", "success")
    return redirect(return_to)


@router.post("/billing/demo-cancel")
async def demo_cancel(request: Request, user: CurrentUser, db: DB):
    await checked_form(request)
    billing = billing_of(request)
    if not billing.demo:
        raise HTTPException(404)
    billing.demo_cancel(db, user)
    flash(request, "Premium canceled (demo).")
    return redirect("/account")


@router.get("/account")
def account(request: Request, user: CurrentUser, db: DB):
    payments = db.scalars(
        select(Payment).where(Payment.user_id == user.id).order_by(Payment.created_at.desc()).limit(20)
    ).all()
    doc_count = db.scalar(select(func.count(Document.id)).where(Document.user_id == user.id)) or 0
    return render(request, "account.html", {
        "payments": payments, "doc_count": doc_count, **_quota_ctx(request, db, user),
    })


# --- auth --------------------------------------------------------------------


@router.get("/signup")
def signup_page(request: Request, user: MaybeUser, next: str = "/"):
    if user:
        return redirect(safe_next(next))
    return render(request, "signup.html", {"next": safe_next(next), "errors": {}, "email": ""})


@router.post("/signup")
async def signup(request: Request, db: DB):
    form = await checked_form(request)
    email = normalize_email(str(form.get("email") or ""))
    password = str(form.get("password") or "")
    next_url = safe_next(str(form.get("next") or "/"))
    errors = validate_signup(email, password)
    if not errors:
        user = User(email=email, password_hash=hash_password(password))
        db.add(user)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            errors["email"] = "An account with this email already exists. Log in instead."
        else:
            login_session(request, user.id)
            flash(request, "Welcome! Your account is ready.", "success")
            return redirect(next_url)
    return render(request, "signup.html", {"next": next_url, "errors": errors, "email": email}, status_code=422)


@router.get("/login")
def login_page(request: Request, user: MaybeUser, next: str = "/"):
    if user:
        return redirect(safe_next(next))
    return render(request, "login.html", {"next": safe_next(next), "error": None, "email": ""})


@router.post("/login")
async def login(request: Request, db: DB):
    form = await checked_form(request)
    email = normalize_email(str(form.get("email") or ""))
    password = str(form.get("password") or "")
    next_url = safe_next(str(form.get("next") or "/"))
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(password, user.password_hash):
        return render(request, "login.html", {
            "next": next_url, "error": "Email or password is incorrect.", "email": email,
        }, status_code=401)
    login_session(request, user.id)
    return redirect(next_url)


@router.post("/logout")
async def logout(request: Request):
    await checked_form(request)
    logout_session(request)
    return redirect("/")
