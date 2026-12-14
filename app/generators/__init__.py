"""Registry of generator tools. Add a new tool by writing a Generator subclass
and listing it here; the form, preview, exports and billing work automatically."""

from .base import ExportFile, Field, Generator
from .cover_letter import CoverLetterGenerator
from .logo import LogoGenerator
from .meal_plan import MealPlanGenerator
from .names import NameGenerator
from .resume import ResumeGenerator

GENERATORS: dict[str, Generator] = {
    g.id: g
    for g in (
        ResumeGenerator(),
        CoverLetterGenerator(),
        MealPlanGenerator(),
        NameGenerator(),
        LogoGenerator(),
    )
}


def get_generator(generator_id: str) -> Generator | None:
    return GENERATORS.get(generator_id)


__all__ = ["ExportFile", "Field", "GENERATORS", "Generator", "get_generator"]
