"""Единая модель лида и нормализация сырых карточек 2ГИС."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

log = logging.getLogger(__name__)

_WHATSAPP_HOSTS = ("wa.me", "api.whatsapp.com")
_MOBILE_PREFIXES = ("70", "74", "75", "76", "77")  # Казахстан; российские мобильные — +7 9xx


@dataclass
class Lead:
    place_id: str
    org_id: str | None
    name: str
    category: str
    city: str
    address: str
    phones: list[str]
    urls: list[str]
    socials: dict[str, str]
    whatsapp: str | None
    instagram: str | None
    rating: float | None
    reviews: int
    twogis_url: str
    branches: int | None = None  # chainBranchCount: сколько филиалов у организации
    advertised: bool = False  # isAdvertised: платит за рекламу в 2ГИС
    promo: str = ""  # promoText: рекламный текст карточки
    created: str = ""  # createdAt: когда карточка появилась в 2ГИС, «2025-09-01»
    followers: int | None = None  # Instagram: подписчики (только у фрилансеров из Instagram)
    bio: str = ""  # Instagram: шапка профиля


def host_of(url: str) -> str | None:
    url = (url or "").strip()
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return None
    for prefix in ("www.", "m."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    return host if "." in host else None


def host_matches(host: str | None, domain: str) -> bool:
    return host is not None and (host == domain or host.endswith("." + domain))


# код страны → (длина номера без кода, первые цифры мобильных)
GULF_MOBILE: dict[str, tuple[int, tuple[str, ...]]] = {
    "971": (9, ("5",)),  # ОАЭ: 05x xxx xxxx
    "974": (8, ("3", "5", "6", "7")),  # Катар
    "968": (8, ("7", "9")),  # Оман
    "973": (8, ("3", "6")),  # Бахрейн
    "966": (9, ("5",)),  # Саудовская Аравия
    "965": (8, ("5", "6", "9")),  # Кувейт
}


def gulf_mobile(digits: str) -> str | None:
    """Только цифры международного номера → он же, если это мобильный в стране залива."""
    digits = digits[2:] if digits.startswith("00") else digits
    for code, (length, prefixes) in GULF_MOBILE.items():
        rest = digits[len(code):]
        if digits.startswith(code) and len(rest) == length and rest.startswith(prefixes):
            return digits
    return None


def mobile_whatsapp(phone: str) -> str | None:
    digits = re.sub(r"\D", "", phone or "")
    if gulf := gulf_mobile(digits):
        return f"https://wa.me/{gulf}"
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    # мобильные коды КЗ: 70x, 74x, 75x, 76x, 77x; городские — 71x, 72x (727 Алматы, 7172 Астана)
    # мобильные России: +7 9xx; городские — 3xx, 4xx, 8xx (495 Москва, 812 Петербург)
    if len(digits) == 11 and digits[0] == "7" and (digits[1:3] in _MOBILE_PREFIXES or digits[1] == "9"):
        return f"https://wa.me/{digits}"
    return None


def _str(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _rating(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _as_list(value: Any) -> list[Any]:
    """Поле-список может прийти строкой или чем-то странным — не разбиваем строку на буквы."""
    if isinstance(value, str):
        return [value]
    return list(value) if isinstance(value, list | tuple) else []


def _socials(value: Any) -> dict[str, str]:
    if isinstance(value, dict):  # {"instagram": "https://..."}
        return {_str(k).lower(): _str(v) for k, v in value.items() if k and isinstance(v, str) and v}
    return {
        _str(p.get("type")).lower(): _str(p.get("url"))
        for p in _as_list(value)
        if isinstance(p, dict) and p.get("type") and p.get("url")
    }


def _unique(values: list[Any]) -> list[str]:
    out: list[str] = []
    for v in values:
        s = _str(v)
        if s and s not in out:
            out.append(s)
    return out


def normalize(raw: dict[str, Any]) -> Lead | None:
    place_id, name = _str(raw.get("placeId")), _str(raw.get("name"))
    if not place_id or not name:
        log.warning("Пропущена карточка без placeId или названия: %s", raw.get("name") or raw.get("placeId"))
        return None

    urls = _unique([*_as_list(raw.get("website")), *_as_list(raw.get("websites"))])
    phones = _unique(_as_list(raw.get("phones")) or _as_list(raw.get("phone")))
    socials = _socials(raw.get("socialProfiles"))

    instagram = socials.get("instagram") or next(
        (u for u in urls if host_matches(host_of(u), "instagram.com")), None
    )
    whatsapp = (
        socials.get("whatsapp")
        or next((u for u in urls if any(host_matches(host_of(u), h) for h in _WHATSAPP_HOSTS)), None)
        or next((w for w in map(mobile_whatsapp, phones) if w), None)
    )

    return Lead(
        place_id=place_id,
        org_id=_str(raw.get("organizationId")) or None,
        name=name,
        category=_str(raw.get("categoryPrimary")) or next(iter(_unique(_as_list(raw.get("categories")))), ""),
        city=_str(raw.get("city")),
        address=_str(raw.get("address")),
        phones=phones,
        urls=urls,
        socials=socials,
        whatsapp=whatsapp,
        instagram=instagram,
        rating=_rating(raw.get("rating")),
        reviews=_int(raw.get("reviewCount")),
        twogis_url=_str(raw.get("url")),
        branches=_int(raw.get("chainBranchCount")) or None,
        advertised=raw.get("isAdvertised") is True,
        promo=_str(raw.get("promoText")),
        created=_str(raw.get("createdAt"))[:10],
        followers=_int(raw.get("followersCount")) if raw.get("followersCount") is not None else None,
        bio=_str(raw.get("biography")),
    )
