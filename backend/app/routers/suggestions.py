"""Context-aware starter suggestions: meal period, weather, and past orders (bonus + G2)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.agent.context import (
    build_preference_memory,
    fetch_weather,
    local_time_context,
    weather_food_hint,
)
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.deps import get_current_user
from backend.app.models import User

router = APIRouter(prefix="/api", tags=["suggestions"])

_PERIOD_PROMPTS: dict[str, list[str]] = {
    "breakfast": ["Something light for breakfast under ₹200", "Idli or dosa that arrives in 30 minutes"],
    "lunch": ["A filling lunch under ₹350", "Quick thali or biryani within 35 minutes"],
    "evening snacks": ["Spicy evening snacks under ₹200", "Chaat or street food nearby"],
    "dinner": ["A comforting dinner under ₹400", "Top-rated biryani for dinner"],
    "late-night": ["Late-night food from places open now", "Something quick and filling under ₹300"],
}

_WEATHER_PROMPTS: dict[str, str] = {
    "rainy": "It's raining: something hot and comforting",
    "thunderstorms": "Stormy out: hot comfort food delivered fast",
}


@router.get("/suggestions")
async def get_suggestions(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return deterministic, profile-scoped starter prompts. Never contains dish data
    that did not come from the caller's own past orders."""
    settings = get_settings()
    meal_period, local_time = local_time_context(settings.clock_tz)
    weather = await fetch_weather(current_user.city) if settings.weather_enabled else None
    memory = build_preference_memory(session, current_user)

    prompts: list[str] = []
    if memory and memory.get("frequent_dishes"):
        prompts.append(f"Reorder my usual {memory['frequent_dishes'][0]['name']}")
    if weather:
        cond = weather.get("condition")
        temp = weather.get("temperature_c")
        if cond in _WEATHER_PROMPTS:
            prompts.append(_WEATHER_PROMPTS[cond])
        elif isinstance(temp, (int, float)) and temp >= 33:
            prompts.append(f"It's {temp}°C: something light and cool")
    prompts.extend(_PERIOD_PROMPTS.get(meal_period, []))
    if current_user.diet == "jain":
        prompts.append("Jain-friendly options near me")
    # Suggestions are in English (the default reply language); Hinglish input is
    # still understood, but is not offered as a default prompt.
    prompts.append("Something spicy under ₹300")
    seen: set[str] = set()
    unique = [p for p in prompts if not (p in seen or seen.add(p))]
    return {
        "meal_period": meal_period,
        "local_time": local_time,
        "weather": weather,
        "theme": weather_food_hint(weather, meal_period),
        "has_order_history": bool(memory),
        "favourite_cuisines": (memory or {}).get("favourite_cuisines", []),
        "prompts": unique[:4],
    }
