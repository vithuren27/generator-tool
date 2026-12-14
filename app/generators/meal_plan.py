from __future__ import annotations

import csv
import io
from typing import Any

from pydantic import BaseModel
from pydantic import Field as PField

from ..blocks import Bullets, Entry, Notice, Paragraph, Section, Table, Title
from .base import ExportFile, Field, Generator, tagged

MEAL_PATTERNS = {
    "Breakfast, lunch & dinner": ["Breakfast", "Lunch", "Dinner"],
    "Lunch & dinner": ["Lunch", "Dinner"],
    "Breakfast, lunch, dinner & a snack": ["Breakfast", "Lunch", "Dinner", "Snack"],
}
CATEGORIES = ["Produce", "Protein", "Dairy & eggs", "Grains & bakery", "Pantry", "Frozen", "Other"]


class Meal(BaseModel):
    meal_type: str = PField(description="Breakfast, Lunch, Dinner or Snack")
    name: str
    description: str = PField(description="One appetizing sentence")
    prep_minutes: int = PField(description="Total hands-on plus cooking time in minutes")
    calories: int = PField(description="Estimated calories per serving")
    ingredients: list[str] = PField(description="Ingredients with quantities for the whole household")


class Day(BaseModel):
    label: str = PField(description="'Day 1', 'Day 2', ...")
    meals: list[Meal]


class ShoppingItem(BaseModel):
    item: str
    quantity: str = PField(description="Total quantity for the whole plan, e.g. '2 lb' or '6'")
    category: str = PField(description="One of: " + ", ".join(CATEGORIES))


class MealPlanOutput(BaseModel):
    overview: str = PField(description="2-3 sentences on how the plan meets the user's goals")
    days: list[Day]
    shopping_list: list[ShoppingItem]
    prep_tips: list[str] = PField(description="3-6 batch-prep or time-saving tips")


# Small recipe bank for demo mode: (name, description, minutes, kcal, ingredients, tags)
_DEMO_MEALS = {
    "Breakfast": [
        ("Greek yogurt parfait", "Creamy yogurt layered with berries and crunchy oats.", 5, 320,
         ["2 cups Greek yogurt", "1 cup mixed berries", "1/2 cup rolled oats", "1 tbsp honey"], {"vegetarian"}),
        ("Veggie scramble", "Fluffy eggs with spinach, tomato and herbs.", 15, 350,
         ["4 eggs", "2 cups spinach", "1 tomato", "1 tbsp olive oil"], {"vegetarian", "keto", "gluten-free"}),
        ("Overnight oats", "Make-ahead oats with banana and cinnamon.", 5, 380,
         ["1 cup rolled oats", "1 cup oat milk", "1 banana", "1 tsp cinnamon"], {"vegan", "vegetarian"}),
    ],
    "Lunch": [
        ("Chickpea quinoa bowl", "Lemony quinoa with chickpeas, cucumber and herbs.", 20, 520,
         ["1 cup quinoa", "1 can chickpeas", "1 cucumber", "1 lemon", "1/4 cup parsley"], {"vegan", "vegetarian", "gluten-free"}),
        ("Chicken & avocado wrap", "Whole-wheat wraps with grilled chicken and crunchy slaw.", 15, 560,
         ["2 whole-wheat wraps", "8 oz chicken breast", "1 avocado", "2 cups shredded cabbage"], set()),
        ("Tomato lentil soup", "A hearty, warming soup that keeps well.", 35, 430,
         ["1 cup red lentils", "1 can crushed tomatoes", "1 onion", "2 carrots", "4 cups vegetable stock"], {"vegan", "vegetarian", "gluten-free"}),
    ],
    "Dinner": [
        ("Sheet-pan salmon & vegetables", "Roasted salmon with broccoli and baby potatoes.", 30, 610,
         ["2 salmon fillets", "1 head broccoli", "1 lb baby potatoes", "2 tbsp olive oil"], {"pescatarian", "gluten-free"}),
        ("Black bean tacos", "Smoky beans, pickled onion and lime crema.", 25, 540,
         ["1 can black beans", "6 corn tortillas", "1 red onion", "1 lime", "1/2 cup sour cream"], {"vegetarian", "gluten-free"}),
        ("Tofu veggie stir-fry", "Crispy tofu with peppers and snap peas over rice.", 25, 560,
         ["14 oz firm tofu", "2 bell peppers", "2 cups snap peas", "1 cup jasmine rice", "3 tbsp soy sauce"], {"vegan", "vegetarian"}),
        ("Lemon herb chicken", "Juicy chicken thighs with green beans.", 35, 590,
         ["4 chicken thighs", "1 lb green beans", "1 lemon", "2 cloves garlic"], {"gluten-free", "keto"}),
    ],
    "Snack": [
        ("Apple & peanut butter", "Crisp apple slices with peanut butter.", 3, 210,
         ["1 apple", "2 tbsp peanut butter"], {"vegan", "vegetarian", "gluten-free"}),
        ("Hummus & veggies", "Carrot and cucumber sticks with hummus.", 5, 180,
         ["1/2 cup hummus", "2 carrots", "1 cucumber"], {"vegan", "vegetarian", "gluten-free"}),
    ],
}


class MealPlanGenerator(Generator):
    id = "meal_plan"
    name = "Meal Planner"
    tagline = "A week of meals plus a ready-to-shop grocery list."
    description = (
        "Set your diet, allergies, calorie goal and budget. Get a varied plan with "
        "quick recipes, a consolidated shopping list and prep tips."
    )
    icon = "meal"
    output_model = MealPlanOutput
    export_formats = ("pdf", "csv", "md")
    format_labels = {"csv": "Shopping list (CSV)"}
    submit_label = "Plan my meals"

    fields = (
        Field("days", "Days", kind="select", options=("3", "5", "7"), default="7", half=True),
        Field("meals", "Meals per day", kind="select", options=tuple(MEAL_PATTERNS),
              default="Breakfast, lunch & dinner", half=True),
        Field("diet", "Diet", kind="select", half=True, default="No preference",
              options=("No preference", "Vegetarian", "Vegan", "Pescatarian", "Mediterranean",
                       "High-protein", "Keto / low-carb", "Gluten-free")),
        Field("servings", "People to feed", kind="number", default="2", min_value=1, max_value=12, half=True),
        Field("calories", "Calories per person per day (optional)", kind="number", min_value=1000,
              max_value=5000, half=True, placeholder="e.g. 2000"),
        Field("cook_time", "Max cooking time", kind="select", half=True, default="45 minutes",
              options=("20 minutes", "45 minutes", "No limit")),
        Field("budget", "Budget", kind="select", half=True, default="Moderate",
              options=("Budget-friendly", "Moderate", "No limit")),
        Field("cuisines", "Favorite cuisines", max_length=200, half=True, placeholder="Mexican, Thai, Italian"),
        Field("avoid", "Allergies & foods to avoid", max_length=400,
              placeholder="e.g. peanuts, shellfish, mushrooms",
              help="These are excluded from every recipe. Always double-check labels."),
    )

    system_prompt = """You are a meal planner with a registered dietitian's knowledge and a practical home cook's sense of what people will actually make.

Rules:
- Strictly exclude every allergen and food the user lists, including foods derived from them (for example, "nuts" also rules out almond milk and pesto made with pine nuts).
- Follow the diet type exactly.
- If there is a calorie target, keep each day's total per serving within about 10% of it.
- Every recipe must fit within the maximum cooking time.
- Reuse ingredients across days to cut waste and cost, and respect the budget.
- Ingredient quantities are for the whole household; calories are per serving.
- Vary the meals: don't repeat a dinner more than twice in a week.
- Label days "Day 1", "Day 2", and so on.
- The shopping list combines every ingredient into one row per item with the total quantity, in these categories: Produce, Protein, Dairy & eggs, Grains & bakery, Pantry, Frozen, Other."""

    def build_prompt(self, inputs: dict[str, Any]) -> str:
        meals = MEAL_PATTERNS[inputs["meals"]]
        return (
            f"Create a {inputs['days']}-day meal plan with these meals each day: {', '.join(meals)}.\n"
            f"Diet: {inputs['diet']}. People: {inputs.get('servings') or 2}. "
            f"Max cooking time: {inputs['cook_time']}. Budget: {inputs['budget']}.\n"
            + (f"Calorie target: {inputs['calories']} kcal per person per day.\n" if inputs.get("calories") else "")
            + "\n"
            + tagged("favorite_cuisines", inputs.get("cuisines"))
            + tagged("must_avoid", inputs.get("avoid"))
        )

    def title(self, inputs: dict[str, Any], output: dict[str, Any]) -> str:
        diet = "" if inputs["diet"] == "No preference" else f" {inputs['diet'].lower()}"
        return f"{inputs['days']}-day{diet} meal plan"

    def blocks(self, inputs: dict[str, Any], output: dict[str, Any]):
        subtitle_bits = [inputs["diet"] if inputs["diet"] != "No preference" else "",
                         f"{inputs.get('servings') or 2} people",
                         f"~{inputs['calories']} kcal/day" if inputs.get("calories") else ""]
        blocks: list = [
            Title(self.title(inputs, output).capitalize(), " · ".join(b for b in subtitle_bits if b)),
            Paragraph(output["overview"]),
        ]
        for day in output["days"]:
            blocks.append(Section(day["label"]))
            for meal in day["meals"]:
                blocks.append(Entry(f"{meal['meal_type']}: {meal['name']}", "",
                                    f"{meal['prep_minutes']} min · ~{meal['calories']} kcal"))
                blocks.append(Paragraph(meal["description"], "muted"))
                blocks.append(Paragraph("Ingredients: " + ", ".join(meal["ingredients"]), "small"))
        if output["shopping_list"]:
            blocks.append(Section("Shopping list"))
            blocks.append(Table(["Item", "Quantity", "Category"],
                                [[i["item"], i["quantity"], i["category"]] for i in self._sorted_list(output)]))
        if output["prep_tips"]:
            blocks += [Section("Prep tips"), Bullets(output["prep_tips"])]
        blocks.append(Notice("Calories are estimates. Check every label for allergens; this plan is not medical advice."))
        return blocks

    @staticmethod
    def _sorted_list(output: dict[str, Any]) -> list[dict[str, str]]:
        order = {c: i for i, c in enumerate(CATEGORIES)}
        return sorted(output["shopping_list"], key=lambda i: (order.get(i["category"], 99), i["item"].lower()))

    def custom_export(self, fmt, inputs, output, title):
        if fmt != "csv":
            return None
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Category", "Item", "Quantity"])
        for item in self._sorted_list(output):
            writer.writerow([item["category"], item["item"], item["quantity"]])
        return ExportFile(buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", "csv")

    def demo_output(self, inputs: dict[str, Any]) -> dict[str, Any]:
        diet = inputs["diet"].lower()
        want = {"vegetarian": "vegetarian", "vegan": "vegan", "pescatarian": "pescatarian",
                "keto / low-carb": "keto", "gluten-free": "gluten-free"}.get(diet)
        avoid = [w.strip().lower() for w in (inputs.get("avoid") or "").split(",") if w.strip()]

        def allowed(recipe) -> bool:
            name, _, _, _, ingredients, tags = recipe
            text = (name + " " + " ".join(ingredients)).lower()
            if any(a in text for a in avoid):
                return False
            if want == "pescatarian":
                return bool(tags & {"pescatarian", "vegetarian", "vegan"})
            return want is None or want in tags

        days = []
        shopping: dict[str, int] = {}
        for d in range(int(inputs["days"])):
            meals = []
            for meal_type in MEAL_PATTERNS[inputs["meals"]]:
                options = [r for r in _DEMO_MEALS[meal_type] if allowed(r)] or _DEMO_MEALS[meal_type][:1]
                name, desc, minutes, kcal, ingredients, _ = options[d % len(options)]
                meals.append({"meal_type": meal_type, "name": name, "description": desc,
                              "prep_minutes": minutes, "calories": kcal, "ingredients": ingredients})
                for ing in ingredients:
                    item = ing.split(" ", 2)[-1]
                    shopping[item] = shopping.get(item, 0) + 1
            days.append({"label": f"Day {d + 1}", "meals": meals})
        return {
            "overview": (f"A {inputs['days']}-day plan built around simple, repeatable recipes "
                         "with plenty of overlap in ingredients. (Demo output: connect Claude for a "
                         "fully personalized plan.)"),
            "days": days,
            "shopping_list": [{"item": item, "quantity": f"{n} portion{'s' if n > 1 else ''}", "category": "Other"}
                              for item, n in sorted(shopping.items())],
            "prep_tips": ["Cook grains in a big batch on day one.", "Wash and chop vegetables as soon as you shop.",
                          "Double dinner recipes and pack leftovers for lunch."],
        }
