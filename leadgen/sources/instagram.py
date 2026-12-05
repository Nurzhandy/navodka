"""Фрилансеры из Instagram: поиск профилей по профессии и городу (актор apify/instagram-search-scraper).

Профиль превращается в карточку того же вида, что из 2ГИС, чтобы дальше всё шло общим путём:
placeId «ig:<username>», ссылка из шапки — в website (wa.me станет WhatsApp), подписчики и шапка — отдельно.
"""

from __future__ import annotations

import math
from typing import Any

ACTOR_ID = "apify/instagram-search-scraper"
PRICE_PER_PROFILE_USD = 0.0026  # замерено: 30 профилей ≈ $0.076
MAX_PROFILES = 100  # дороже 2ГИС в 5 раз — держим поиск небольшим

# профессии, которые продают услуги бизнесу; «{город}» подставляется
PROFESSIONS = ("таргетолог", "smm специалист", "маркетолог", "создание сайтов", "мобилограф")


# в заливе профили ищем по-английски
PROFESSIONS_EN = ("media buyer", "smm specialist", "digital marketer", "web designer", "content creator")


def queries(city: str, professions: tuple[str, ...] = PROFESSIONS,
            professions_en: tuple[str, ...] = PROFESSIONS_EN) -> list[str]:
    """«профессия город» для поиска профилей; в заливе — по-английски."""
    from leadgen.region import gulf_city

    gulf = gulf_city(city)
    return [f"{p} {gulf or city}".strip() for p in (professions_en if gulf else professions)]


def per_query(limit: int, n: int = len(PROFESSIONS)) -> int:
    return max(1, math.ceil(limit / n))


def _int(value: Any) -> int | None:
    try:
        return int(str(value).replace(" ", ""))
    except (TypeError, ValueError):
        return None


def to_place(profile: dict[str, Any], city: str) -> dict[str, Any] | None:
    """Профиль Instagram → карточка в формате 2ГИС. None — профиль не найден, закрыт или без имени."""
    username = str(profile.get("username") or "").strip().lstrip("@")
    if not username or profile.get("error") or str(profile.get("private")).lower() == "true":
        return None
    url = str(profile.get("url") or f"https://www.instagram.com/{username}")
    external = str(profile.get("externalUrl") or "").strip()
    followers = _int(profile.get("followersCount"))
    return {
        "placeId": f"ig:{username}",
        "name": str(profile.get("fullName") or "").strip() or f"@{username}",
        "categoryPrimary": str(profile.get("businessCategoryName") or "").strip() or "Instagram",
        "city": city,
        "address": f"Instagram @{username}",
        "url": url,
        "website": [external] if external else [],
        "socialProfiles": [{"type": "instagram", "url": url}],
        "reviewCount": 0,
        "followersCount": followers,
        "biography": str(profile.get("biography") or ""),
        "searchQuery": profile.get("searchTerm"),
    }


def places_from_profiles(items: list[dict[str, Any]], city: str, limit: int) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        place = to_place(item, city)
        if place and place["placeId"] not in seen:
            seen.add(place["placeId"])
            out.append(place)
    return out[:limit]
