"""Claude client used by every generator.

Each generator declares a Pydantic output model. We ask Claude for JSON that
matches that model's schema (structured outputs via ``output_config.format``),
then validate the reply with Pydantic, so the rest of the app only ever sees
well-formed data.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Protocol, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# Thinking and the JSON answer share this budget. Streaming keeps a request
# this large clear of HTTP timeouts.
MAX_TOKENS = 32000
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class GenerationError(Exception):
    """A generation failed; ``str(exc)`` is safe to show to the user."""


class StructuredLLM(Protocol):
    def generate(self, *, system: str, prompt: str, output_model: type[T], user_id: int) -> T: ...


def anonymized_user_key(user_id: int, secret: str) -> str:
    """Opaque per-user id for the API's abuse monitoring (no email or PII)."""
    return hashlib.sha256(f"{secret}:{user_id}".encode()).hexdigest()[:32]


class AnthropicLLM:
    def __init__(
        self,
        *,
        model: str,
        effort: str,
        secret: str,
        client: anthropic.Anthropic | None = None,
    ):
        self.model = model
        self.effort = effort
        self._secret = secret
        # The client reads ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or an
        # `ant auth login` profile from the environment.
        self.client = client or anthropic.Anthropic(timeout=300.0, max_retries=2)

    def generate(self, *, system: str, prompt: str, output_model: type[T], user_id: int) -> T:
        try:
            with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={
                    "effort": self.effort,
                    "format": {
                        "type": "json_schema",
                        "schema": anthropic.transform_schema(output_model),
                    },
                },
                # If the model declines on policy grounds, the API retries the
                # same request on its default fallback model.
                betas=[FALLBACK_BETA],
                fallbacks="default",
                metadata={"user_id": anonymized_user_key(user_id, self._secret)},
            ) as stream:
                response = stream.get_final_message()
        except anthropic.RateLimitError as exc:
            log.warning("Claude rate limited: %s", exc)
            raise GenerationError("The AI service is busy right now. Please try again in a minute.") from exc
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            log.error("Claude credentials rejected: %s", exc)
            raise GenerationError("The AI service is not configured correctly. Please contact support.") from exc
        except anthropic.BadRequestError as exc:
            log.error("Claude rejected the request: %s", exc)
            raise GenerationError("The AI service could not process this request. Try shortening your inputs.") from exc
        except anthropic.APIStatusError as exc:
            log.error("Claude API error %s: %s", exc.status_code, exc)
            raise GenerationError("The AI service had a problem. Please try again.") from exc
        except anthropic.APIConnectionError as exc:
            log.error("Could not reach Claude: %s", exc)
            raise GenerationError("Could not reach the AI service. Please try again.") from exc
        except anthropic.APIError as exc:  # e.g. an error event mid-stream
            log.error("Claude stream error: %s", exc)
            raise GenerationError("The AI service had a problem. Please try again.") from exc

        request_id = getattr(response, "_request_id", None)
        if response.stop_reason == "refusal":
            log.info("Claude declined request %s: %s", request_id, response.stop_details)
            raise GenerationError(
                "The AI declined to generate this. Please rephrase your inputs and try again."
            )
        if response.stop_reason == "max_tokens":
            log.warning("Claude hit max_tokens on request %s", request_id)
            raise GenerationError("The result was too long. Try asking for fewer items.")

        text = next((b.text for b in response.content if b.type == "text"), None)
        if not text:
            log.error("Claude returned no text block (request %s, stop=%s)", request_id, response.stop_reason)
            raise GenerationError("The AI returned an empty result. Please try again.")
        try:
            return output_model.model_validate_json(text)
        except ValidationError as exc:
            log.error("Claude output failed validation (request %s): %s", request_id, exc)
            raise GenerationError("The AI returned an unexpected result. Please try again.") from exc
