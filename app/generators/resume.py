from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel
from pydantic import Field as PField

from ..blocks import Bullets, Contact, Entry, Paragraph, Section, Title
from .base import Field, Generator, tagged


class Role(BaseModel):
    title: str = PField(description="Job title")
    company: str
    location: str = PField(description="City/region, or an empty string if not given")
    dates: str = PField(description="e.g. 'Mar 2021 - Present', or an empty string if not given")
    bullets: list[str] = PField(description="Achievement bullets, strongest first")


class Education(BaseModel):
    credential: str = PField(description="Degree, diploma or certificate")
    institution: str
    dates: str = PField(description="Dates or graduation year, or an empty string if not given")
    details: str = PField(description="Honors, focus or coursework in one line, or an empty string")


class ResumeOutput(BaseModel):
    headline: str = PField(description="Professional headline shown under the name")
    summary: str = PField(description="2-3 sentence professional summary, no first person")
    experience: list[Role]
    skills: list[str]
    education: list[Education]
    extras: list[str] = PField(
        description="Certifications, projects, awards or languages, one line each; empty list if none"
    )


class ResumeGenerator(Generator):
    id = "resume"
    name = "Resume Builder"
    tagline = "Turn rough notes into a polished, ATS-friendly resume."
    description = (
        "Paste your work history in any format. You get a clean, tailored resume that "
        "uses only your real experience, ready to download as PDF or Word."
    )
    icon = "resume"
    output_model = ResumeOutput
    export_formats = ("pdf", "docx", "md")
    submit_label = "Build my resume"

    fields = (
        Field("full_name", "Full name", required=True, max_length=100, half=True, placeholder="Jordan Rivera"),
        Field("target_role", "Target role", required=True, max_length=120, half=True,
              placeholder="e.g. Senior Product Designer"),
        Field("email", "Email", kind="email", max_length=200, half=True),
        Field("phone", "Phone", max_length=40, half=True),
        Field("location", "Location", max_length=100, half=True, placeholder="City, Country"),
        Field("links", "Links", max_length=300, half=True, placeholder="LinkedIn, portfolio, GitHub"),
        Field("experience", "Work experience", kind="textarea", required=True, max_length=8000, rows=9,
              placeholder="Acme Corp - Product Designer, 2021-now\n- redesigned onboarding, signups up 18%\n- led design system...",
              help="Roles, companies, dates and what you did. Rough notes are fine; real numbers make it stronger."),
        Field("education", "Education", kind="textarea", max_length=2000, rows=3,
              placeholder="BA Graphic Design, State University, 2016"),
        Field("skills", "Skills", kind="textarea", max_length=1500, rows=2,
              placeholder="Figma, user research, prototyping, HTML/CSS"),
        Field("job_description", "Job posting (optional)", kind="textarea", max_length=6000, rows=4,
              help="Paste a job ad to tailor the resume to it."),
        Field("style", "Style", kind="select", options=("Professional", "Modern & concise", "Executive", "Creative"),
              default="Professional"),
    )

    system_prompt = """You are an expert resume writer and career coach. You turn a person's rough notes into a polished, ATS-friendly resume.

Rules:
- Use only facts the user gave you. Never invent employers, job titles, dates, degrees, certifications, tools or metrics. If the notes have no number for an achievement, describe the impact without one.
- You may rephrase, merge, reorder and tighten. Start bullets with strong action verbs: past tense for past roles, present tense for a current role.
- Write 3-5 bullets for recent roles and fewer for older ones. Each bullet is one sentence of at most about 30 words.
- The summary is 2-3 sentences aimed at the target role, written without "I".
- List 6-14 skills, most relevant first, and only skills the notes support.
- If a job posting is supplied, emphasize the experience that overlaps with it and use its terminology where it is truthful.
- When the notes don't say something (a location, a date), use an empty string instead of guessing.
- Order experience and education most recent first.
- Match the requested style: "Modern & concise" means shorter bullets; "Executive" emphasizes leadership, scope and outcomes; "Creative" allows a warmer voice in the summary."""

    def build_prompt(self, inputs: dict[str, Any]) -> str:
        return (
            f"Write a resume for this person, targeting the role below. Style: {inputs['style']}.\n\n"
            + tagged("target_role", inputs["target_role"])
            + tagged("work_experience_notes", inputs["experience"])
            + tagged("education_notes", inputs.get("education"))
            + tagged("skills_notes", inputs.get("skills"))
            + tagged("job_posting", inputs.get("job_description"))
        )

    def title(self, inputs: dict[str, Any], output: dict[str, Any]) -> str:
        return f"{inputs['full_name']} - {inputs['target_role']} resume"

    def blocks(self, inputs: dict[str, Any], output: dict[str, Any]):
        contact = [inputs.get(k, "") for k in ("email", "phone", "location", "links")]
        blocks: list = [
            Title(inputs["full_name"], output.get("headline", "")),
            Contact([c for c in contact if c]),
        ]
        if output.get("summary"):
            blocks += [Section("Summary"), Paragraph(output["summary"])]
        if output.get("experience"):
            blocks.append(Section("Experience"))
            for role in output["experience"]:
                subtitle = ", ".join(p for p in (role["company"], role["location"]) if p)
                blocks.append(Entry(role["title"], subtitle, role["dates"]))
                if role["bullets"]:
                    blocks.append(Bullets(role["bullets"]))
        if output.get("skills"):
            blocks += [Section("Skills"), Paragraph(" · ".join(output["skills"]))]
        if output.get("education"):
            blocks.append(Section("Education"))
            for edu in output["education"]:
                blocks.append(Entry(edu["credential"], edu["institution"], edu["dates"]))
                if edu["details"]:
                    blocks.append(Paragraph(edu["details"], "muted"))
        if output.get("extras"):
            blocks += [Section("Additional"), Bullets(output["extras"])]
        return blocks

    def demo_output(self, inputs: dict[str, Any]) -> dict[str, Any]:
        lines = [ln.strip(" -•*\t") for ln in inputs["experience"].splitlines()]
        lines = [ln for ln in lines if ln]
        header = lines[0] if lines else "Most recent role"
        bullets = [ln[0].upper() + ln[1:].rstrip(".") + "." for ln in lines[1:6]] or [
            "Delivered key projects end to end, partnering closely with cross-functional teams.",
            "Improved team processes and documentation, reducing turnaround time.",
        ]
        years = re.findall(r"(?:19|20)\d{2}", header)
        dates = f"{years[0]} - {'Present' if len(years) < 2 else years[1]}" if years else ""
        company = re.split(r"[-–—,|]", header)[0].strip() or "Most recent company"
        skills = [s.strip() for s in re.split(r"[,\n;]", inputs.get("skills") or "") if s.strip()]
        education = []
        for ln in (inputs.get("education") or "").splitlines():
            if ln.strip():
                parts = [p.strip() for p in ln.split(",")]
                education.append({
                    "credential": parts[0],
                    "institution": parts[1] if len(parts) > 1 else "",
                    "dates": parts[2] if len(parts) > 2 else "",
                    "details": "",
                })
        return {
            "headline": inputs["target_role"],
            "summary": (
                f"{inputs['target_role']} with a track record of shipping high-impact work and "
                "collaborating across teams. Brings clear communication, strong ownership and a focus "
                "on measurable results. (Demo output: connect Claude for tailored writing.)"
            ),
            "experience": [{
                "title": inputs["target_role"],
                "company": company,
                "location": inputs.get("location", ""),
                "dates": dates,
                "bullets": bullets,
            }],
            "skills": skills[:14] or ["Communication", "Project management", "Problem solving", "Collaboration"],
            "education": education,
            "extras": [],
        }
