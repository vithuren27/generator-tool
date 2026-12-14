# AI Generator Studio

A web app with AI generator tools that people pay to export:

| Tool | What you get | Exports |
| --- | --- | --- |
| **Resume Builder** | Rough notes become a polished, ATS-friendly resume (only your real facts) | PDF, Word, Markdown |
| **Cover Letter Writer** | A tailored letter for a specific job and company | PDF, Word, Markdown |
| **Meal Planner** | A 3/5/7-day plan respecting diet, allergies, calories and budget, plus a shopping list | PDF, shopping list CSV, Markdown |
| **Name Idea Generator** | Brandable names with taglines, rationale and domain ideas | PDF, CSV, Markdown |
| **Logo Idea Generator** | Distinct logo concepts with SVG mockups, palettes and type pairings | SVG files (ZIP), PDF, Markdown |

**Business model:** generating, previewing and refining are free (with a daily limit).
Downloading a file costs money: **pay per export** with credits ($2.99 each, or 5 for $9.99,
where one credit unlocks every format of one document), or **Premium** at $12/month for
unlimited exports and a higher daily limit.

Built with FastAPI, server-rendered Jinja templates, SQLAlchemy (SQLite by default),
Claude for generation and Stripe for payments.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m app            # http://127.0.0.1:8000
```

With no configuration the app runs in **demo mode**: generators return sample
output and purchases are simulated, so you can click through the whole product,
including checkout, unlocking and downloads, without any accounts. A banner shows
which demo modes are on.

### Connect Claude (real generations)

```bash
ant auth login   # or set ANTHROPIC_API_KEY
```

If you use `ant auth login` instead of an API key, also set `LLM_MODE=anthropic`,
because auto-detection only looks at environment variables. Generation uses
`claude-opus-5-5` at `medium` effort by default (`ANTHROPIC_MODEL`, `ANTHROPIC_EFFORT`).

How generation works (`app/llm.py`):

- Each generator declares a Pydantic output model. Claude gets that schema as a
  [structured output](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
  (`output_config.format`), and the reply is validated again with Pydantic, so the
  app only ever stores well-formed data.
- Requests stream (large outputs never hit HTTP timeouts) and opt into
  server-side refusal fallbacks (`fallbacks: "default"`).
- Refusals, truncation, rate limits and API errors become friendly messages, and
  the API `request-id` is logged.
- Only an opaque hash of the user id is sent as `metadata.user_id`. Resume contact
  details (name, email, phone) are never sent to the model; they're added when
  rendering.
- Logo SVGs are parsed and rebuilt from an allowlist (`app/svg.py`): no scripts,
  event handlers, external references or embedded content. They're also displayed
  through `<img>`, which never runs scripts.

### Connect Stripe (real payments)

1. Put `STRIPE_SECRET_KEY` (start with `sk_test_...`) in `.env`.
2. Forward webhooks locally with the Stripe CLI and copy the printed secret into
   `STRIPE_WEBHOOK_SECRET`:
   ```bash
   stripe listen --forward-to localhost:8000/billing/webhook
   ```
3. In production, add a webhook endpoint at `https://YOUR_DOMAIN/billing/webhook`
   for these events: `checkout.session.completed`,
   `checkout.session.async_payment_succeeded`, `customer.subscription.created`,
   `customer.subscription.updated`, `customer.subscription.deleted`.
4. Turn on the [customer portal](https://dashboard.stripe.com/settings/billing/portal)
   so Premium users can cancel and download invoices.

Prices are created inline at checkout, so no Stripe setup is required. To use a
Price you manage in the dashboard for Premium, set `STRIPE_PREMIUM_PRICE_ID`.

Purchases are fulfilled from the webhook *and* from the success redirect. Both are
idempotent (one `payments` row per Checkout Session, enforced by a unique key), so
credits are granted exactly once whichever arrives first. A credit bought from a
document's page unlocks that document immediately.

## Configuration

All settings are environment variables (a `.env` file is read by `python -m app`).
See [`.env.example`](.env.example).

| Variable | Default | Notes |
| --- | --- | --- |
| `APP_ENV` | `development` | `production` enforces a strong `SECRET_KEY`, real Stripe + webhook secret, real Claude, HTTPS-only cookies and HSTS |
| `SECRET_KEY` | dev value | Signs session cookies. 32+ random characters in production |
| `BASE_URL` | `http://localhost:8000` | Public URL used in Stripe redirect links |
| `DATABASE_URL` | `sqlite:///./data/app.db` | Any SQLAlchemy URL (install a driver, e.g. `psycopg`, for Postgres) |
| `LLM_MODE` | `auto` | `auto` uses Claude when `ANTHROPIC_API_KEY`/`ANTHROPIC_AUTH_TOKEN` is set |
| `ANTHROPIC_MODEL` / `ANTHROPIC_EFFORT` | `claude-opus-5-5` / `medium` | Effort: `low`…`max`; lower is faster and cheaper |
| `PAYMENTS_MODE` | `auto` | `auto` uses Stripe when `STRIPE_SECRET_KEY` is set |
| `STRIPE_WEBHOOK_SECRET` | none | Required for webhooks (and in production) |
| `FREE_DAILY_GENERATIONS` / `PREMIUM_DAILY_GENERATIONS` | `10` / `200` | Generations + refinements per rolling 24h |

Prices and packs live in `PRODUCTS` in [`app/billing.py`](app/billing.py).

## Project layout

```
app/
  main.py            app factory, security headers, error pages
  web.py             routes: tools, documents, exports, billing, auth
  config.py          settings + production safety checks
  db.py              users, documents, payments, usage events
  auth.py            scrypt passwords, sessions, CSRF, safe redirects
  llm.py             Claude client (structured outputs, streaming, fallbacks)
  service.py         quotas, generation, export entitlements
  billing.py         products, Stripe Checkout/webhooks/portal, demo payments
  blocks.py          tiny document model shared by preview and every exporter
  svg.py             SVG allowlist sanitizer
  generators/        one file per tool + registry
  exporters/         PDF (fpdf2), DOCX (python-docx), Markdown
  templates/, static/
tests/               61 tests: flows, Stripe webhooks, Claude client, sanitizer…
```

## Adding a generator

Create `app/generators/my_tool.py` with a `Generator` subclass and register it in
`app/generators/__init__.py`. You declare:

- `fields`: the form (validated server-side automatically)
- `output_model`: a Pydantic model, which becomes Claude's output schema
- `system_prompt` and `build_prompt()`
- `blocks()`: lay out the output (`Title`, `Section`, `Entry`, `Bullets`, `Table`, …)
- `demo_output()`: sample output for demo mode and tests
- optionally `custom_export()` for formats like CSV or ZIP

The form page, preview, refinement, PDF/DOCX/Markdown exports, paywall and quotas
all work without further code. `tests/test_units.py::test_generator_contract` checks
the new tool once you add sample inputs to `tests/conftest.py`.

## Tests

```bash
pytest
```

No network access or keys are needed. The Claude tests run the real Anthropic SDK
against a mocked HTTP transport, and the Stripe tests verify real webhook signatures.

## Deploying

```bash
docker build -t generator-studio .
docker run -p 8000:8000 --env-file .env -v studio-data:/srv/data generator-studio
```

Or run `uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --proxy-headers`
behind a TLS-terminating proxy. Before going live:

- Set `APP_ENV=production`, a random `SECRET_KEY`, `BASE_URL` and live Stripe keys.
- Use Postgres for anything beyond a single instance, and adopt Alembic migrations
  (tables are currently created with `create_all` on startup).
- Add rate limiting on `/login` and `/signup` at your proxy or with a middleware.
- Add a password reset flow and transactional email (not included yet).
- Review the generated content disclaimers for your market (e.g. the meal planner's
  allergy and medical notice).
