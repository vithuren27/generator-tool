from __future__ import annotations

import re
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

SAMPLE_INPUTS = {
    "resume": {
        "full_name": "Jordan Rivera", "target_role": "Senior Product Designer", "email": "jordan@example.com",
        "phone": "555 0100", "location": "Austin, TX", "links": "",
        "experience": "Acme Corp - Product Designer, 2021-2025\n- redesigned onboarding, signups up 18%\n- built a design system",
        "education": "BA Graphic Design, State University, 2016", "skills": "Figma, research, prototyping",
        "job_description": "", "style": "Professional",
    },
    "cover_letter": {
        "full_name": "Jordan Rivera", "contact": "jordan@example.com", "job_title": "Design Lead",
        "company": "Northwind", "hiring_manager": "", "tone": "Professional",
        "background": "Led an onboarding redesign that grew signups 18%. Built a design system.",
        "job_description": "", "length": "Standard (about 300 words)",
    },
    "meal_plan": {
        "days": "3", "meals": "Breakfast, lunch & dinner", "diet": "Vegan", "servings": "2", "calories": "",
        "cook_time": "45 minutes", "budget": "Moderate", "cuisines": "", "avoid": "peanut",
    },
    "names": {
        "subject": "Business or brand", "style": "Playful", "description": "Dog-walking service for busy city owners",
        "keywords": "paws, stroll", "avoid": "", "count": "10",
    },
    "logo": {
        "brand_name": "Brightly", "industry": "Coffee", "description": "", "personality": "Modern",
        "count": "3", "colors": "", "symbols": "",
    },
}


def make_settings(tmp_path, **overrides) -> Settings:
    base = Settings(
        app_env="test",
        secret_key="test-secret-key-that-is-long-enough-123",
        database_url=f"sqlite:///{tmp_path}/test.db",
        base_url="http://testserver",
        llm_mode="demo",
        payments_mode="demo",
    )
    return replace(base, **overrides).validate()


def csrf_from(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no CSRF token on page"
    return match.group(1)


class Browser:
    """A TestClient that knows how to fetch the CSRF token for form posts."""

    def __init__(self, client: TestClient):
        self.client = client

    def token(self, path: str = "/pricing") -> str:
        return csrf_from(self.client.get(path).text)

    def post(self, path: str, data: dict | None = None, token_page: str = "/pricing", **kwargs):
        payload = {"csrf_token": self.token(token_page), **(data or {})}
        return self.client.post(path, data=payload, follow_redirects=False, **kwargs)

    def signup(self, email: str = "user@example.com", password: str = "correct-horse-battery"):
        r = self.post("/signup", {"email": email, "password": password, "next": "/"}, token_page="/signup")
        assert r.status_code == 303, r.text
        return r

    def generate(self, gen_id: str, inputs: dict | None = None) -> int:
        r = self.post(f"/tools/{gen_id}", inputs or SAMPLE_INPUTS[gen_id], token_page=f"/tools/{gen_id}")
        assert r.status_code == 303, r.text
        match = re.match(r"/documents/(\d+)", r.headers["location"])
        assert match
        return int(match.group(1))


@pytest.fixture
def settings(tmp_path):
    return make_settings(tmp_path)


@pytest.fixture
def app(settings):
    return create_app(settings, llm=None)


@pytest.fixture
def browser(app):
    with TestClient(app) as client:
        yield Browser(client)


@pytest.fixture
def user_browser(browser):
    browser.signup()
    return browser
