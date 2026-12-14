from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel
from pydantic import Field as PField

from ..blocks import Contact, Paragraph, Title
from .base import Field, Generator, tagged

LENGTHS = {
    "Short (about 200 words)": "about 200 words, 3 paragraphs",
    "Standard (about 300 words)": "about 300 words, 3-4 paragraphs",
    "Detailed (about 400 words)": "about 400 words, 4-5 paragraphs",
}


class CoverLetterOutput(BaseModel):
    salutation: str = PField(description="e.g. 'Dear Ms. Patel,' or 'Dear Hiring Team,'")
    paragraphs: list[str] = PField(description="Body paragraphs of the letter, in order")
    closing: str = PField(description="Sign-off line such as 'Sincerely,' or 'Best regards,'")


class CoverLetterGenerator(Generator):
    id = "cover_letter"
    name = "Cover Letter Writer"
    tagline = "A tailored letter for each application, in your voice."
    description = (
        "Tell us about the role and your background. Get a specific, confident cover "
        "letter that connects your real experience to what the employer needs."
    )
    icon = "letter"
    output_model = CoverLetterOutput
    export_formats = ("pdf", "docx", "md")
    submit_label = "Write my letter"

    fields = (
        Field("full_name", "Your name", required=True, max_length=100, half=True),
        Field("contact", "Email / phone", max_length=200, half=True, placeholder="you@example.com · 555 0100"),
        Field("job_title", "Job title", required=True, max_length=120, half=True, placeholder="Marketing Manager"),
        Field("company", "Company", required=True, max_length=120, half=True, placeholder="Northwind"),
        Field("hiring_manager", "Hiring manager (optional)", max_length=100, half=True, placeholder="Ms. Patel"),
        Field("tone", "Tone", kind="select", half=True,
              options=("Professional", "Warm & enthusiastic", "Confident & direct", "Formal"), default="Professional"),
        Field("background", "Your background", kind="textarea", required=True, max_length=6000, rows=6,
              help="Relevant experience, achievements and why you want this job. Notes are fine."),
        Field("job_description", "Job posting", kind="textarea", max_length=6000, rows=5,
              help="Paste the ad so the letter speaks to what they're looking for."),
        Field("length", "Length", kind="select", options=tuple(LENGTHS), default="Standard (about 300 words)"),
    )

    system_prompt = """You are an expert career writer who writes cover letters that get interviews.

Rules:
- Use only facts the candidate gave you. Never invent achievements, employers, metrics or credentials.
- Open with a specific hook about the role or company. Never open with "I am writing to apply".
- Connect two or three concrete experiences from the background to what the job needs.
- Close with a confident, friendly call to action.
- Never output placeholders such as [Company] or [Your Name]. If a detail is unknown, write around it.
- Write only the salutation, the body paragraphs and the closing line. The contact header, date and signature are added separately.
- If a hiring manager is named, address them; otherwise use "Dear Hiring Team,".
- Follow the requested tone and length."""

    def build_prompt(self, inputs: dict[str, Any]) -> str:
        return (
            f"Write a cover letter. Tone: {inputs['tone']}. Length: {LENGTHS[inputs['length']]}.\n\n"
            + tagged("candidate_name", inputs["full_name"])
            + tagged("job_title", inputs["job_title"])
            + tagged("company", inputs["company"])
            + tagged("hiring_manager", inputs.get("hiring_manager"))
            + tagged("candidate_background", inputs["background"])
            + tagged("job_posting", inputs.get("job_description"))
        )

    def normalize_output(self, output: BaseModel) -> dict[str, Any]:
        data = output.model_dump()
        data["date"] = date.today().strftime("%B %d, %Y").replace(" 0", " ")
        return data

    def title(self, inputs: dict[str, Any], output: dict[str, Any]) -> str:
        return f"Cover letter - {inputs['job_title']} at {inputs['company']}"

    def blocks(self, inputs: dict[str, Any], output: dict[str, Any]):
        blocks: list = [Title(inputs["full_name"])]
        if inputs.get("contact"):
            blocks.append(Contact([inputs["contact"]]))
        if output.get("date"):
            blocks.append(Paragraph(output["date"], "muted"))
        recipient = "\n".join(p for p in (inputs.get("hiring_manager"), inputs["company"]) if p)
        blocks.append(Paragraph(recipient))
        blocks.append(Paragraph(output["salutation"]))
        blocks += [Paragraph(p) for p in output["paragraphs"]]
        blocks.append(Paragraph(f"{output['closing']}\n{inputs['full_name']}"))
        return blocks

    def demo_output(self, inputs: dict[str, Any]) -> dict[str, Any]:
        manager = inputs.get("hiring_manager")
        highlights = [s.strip() for s in inputs["background"].replace("\n", ". ").split(".") if s.strip()][:2]
        middle = " ".join(h[0].upper() + h[1:] + "." for h in highlights)
        return {
            "salutation": f"Dear {manager}," if manager else "Dear Hiring Team,",
            "paragraphs": [
                f"{inputs['company']}'s work is exactly the kind I want to contribute to, and the "
                f"{inputs['job_title']} role is a natural next step for me.",
                f"{middle} Those experiences taught me to move quickly, communicate clearly and stay "
                "focused on outcomes that matter to the team.",
                f"I'd welcome the chance to discuss how I can help {inputs['company']} reach its goals. "
                "(Demo output: connect Claude for a fully tailored letter.)",
            ],
            "closing": "Sincerely,",
            "date": date.today().strftime("%B %d, %Y").replace(" 0", " "),
        }
