import os
from typing import Literal
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from tools.ngo_tools import load_ngos, validate_allocations


class FoodAnalysis(BaseModel):
    dish_summary: str
    food_category: Literal[
        "cooked_meals", "veg", "non_veg", "packaged", "grains", "bakery", "sweets"
    ]
    estimated_meals: int = Field(ge=1)
    safety_notes: str
    normalized_language: str


class ProposedAllocation(BaseModel):
    ngo_id: str
    meals_allocated: int = Field(ge=1)
    rationale: str


class DispatchRecommendation(BaseModel):
    analysis: FoodAnalysis
    allocations: list[ProposedAllocation]
    logistics_plan: str
    impact_summary: str


def run_foodloop_pipeline(
    description: str,
    pickup_locality: str,
    meals_hint: int,
    language_mode: str,
    image_bytes: bytes | None = None,
    image_mime: str | None = None,
    model_name: str = "gemini-3.5-flash-lite",
) -> dict:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing. Add it to your .env file.")

    client = genai.Client(api_key=api_key)
    ngos = load_ngos()
    trace: list[dict[str, str]] = []

    trace.append(
        {
            "stage": "1. Analysis Agent",
            "status": "completed",
            "detail": f"Input ({language_mode}): {description[:120]}",
        }
    )

    prompt = f"""
You are FoodLoop AI's multi-agent coordinator for Pune surplus food rescue.
Perform these 5 stages internally and return structured JSON matching DispatchRecommendation:
1. Analysis: interpret the food description (and image if provided), classify food_category, estimate meals (anchor near {meals_hint} if stated), note safety.
2. Matching: match ONLY eligible Pune NGOs from the list below where verified=True, is_open_today=True, remaining_capacity_meals > 0, and the chosen food_category is present in accepted_types. Prefer NGOs with capacity_stale=False when possible.
3. Allocation: propose meals_allocated per NGO without exceeding remaining_capacity_meals or total meals.
4. Logistics: concise pickup/handoff plan from {pickup_locality}.
5. Impact: concise community & waste-diversion summary.

Available NGOs (simulated demo): {ngos}
User description: {description}
Pickup locality: {pickup_locality}
"""

    contents: list = [prompt]
    if image_bytes and image_mime:
        contents.append(types.Part.from_bytes(data=image_bytes, mime_type=image_mime))

    response = client.models.generate_content(
        model=model_name,
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=DispatchRecommendation,
            temperature=0.2,
        ),
    )

    rec = DispatchRecommendation.model_validate_json(response.text)
    trace.append(
        {
            "stage": "2. Matching & 3. Allocation Agents",
            "status": "recommended",
            "detail": (
                f"Category={rec.analysis.food_category}, "
                f"Est. Meals={rec.analysis.estimated_meals}, "
                f"Targets={len(rec.allocations)}"
            ),
        }
    )

    # Python deterministic guardrail
    proposed_dicts = [a.model_dump() for a in rec.allocations]
    validation = validate_allocations(
        pickup_locality=pickup_locality,
        meals_count=max(meals_hint, rec.analysis.estimated_meals),
        food_category=rec.analysis.food_category,
        allocations=proposed_dicts,
    )
    trace.append(
        {
            "stage": "4. Python Validator (Guardrail)",
            "status": "passed" if validation["valid"] else "flagged",
            "detail": (
                f"Allocated={validation['total_allocated']}, "
                f"CO2={validation['co2_saved_kg']} kg, "
                f"Issues={len(validation['issues'])}, "
                f"Warnings={len(validation.get('warnings', []))}"
            ),
        }
    )
    trace.append(
        {
            "stage": "5. Logistics & Impact + Human Gate",
            "status": "awaiting_approval",
            "detail": rec.logistics_plan,
        }
    )

    return {
        "recommendation": rec.model_dump(),
        "validation": validation,
        "trace": trace,
    }