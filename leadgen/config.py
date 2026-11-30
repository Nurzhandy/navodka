"""Настройки из .env и правила из rules.yaml."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml
from dotenv import load_dotenv


class ConfigError(Exception):
    pass


# поле Settings → (переменная окружения, значение по умолчанию)
_ENV = {
    "apify_token": ("APIFY_TOKEN", ""),
    "actor_id": ("APIFY_ACTOR_ID", "dami_studio/2gis-places-scraper"),
    "service_account_file": ("GOOGLE_SERVICE_ACCOUNT_FILE", "credentials.json"),
    "sheet_id": ("GOOGLE_SHEET_ID", ""),
    "default_limit": ("DEFAULT_LIMIT", "200"),
    "max_places_per_run": ("MAX_PLACES_PER_RUN", "2000"),
    "price_per_1000": ("PRICE_PER_1000", "0.5"),
}


@dataclass
class Settings:
    apify_token: str
    actor_id: str
    service_account_file: str
    sheet_id: str
    default_limit: int
    max_places_per_run: int
    price_per_1000: float

    def require(self, *names: str) -> None:
        missing = [_ENV[n][0] for n in names if not getattr(self, n)]
        if missing:
            raise ConfigError("Не заданы в .env: " + ", ".join(missing))


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    if env is None:
        load_dotenv(Path.cwd() / ".env")  # только из папки запуска, без поиска вверх
        env = os.environ
    values = {}
    for f in fields(Settings):
        var, default = _ENV[f.name]
        raw = (env.get(var) or default).strip()
        try:
            values[f.name] = {"int": int, "float": float}.get(str(f.type), str)(raw)
        except ValueError:
            raise ConfigError(f"{var}: ожидалось число, получено «{raw}»") from None
    return Settings(**values)


def _audit_points() -> dict[str, int]:
    return {"dead": 20, "no_mobile": 20, "no_https": 10, "old_copyright": 5}


@dataclass
class AuditRules:
    timeout: float = 10
    workers: int = 16
    old_copyright_years: int = 3
    points: dict[str, int] = field(default_factory=_audit_points)


def _audit(data: dict) -> AuditRules:
    d = AuditRules()
    try:
        a = AuditRules(
            timeout=float(data.get("timeout", d.timeout)),
            workers=int(data.get("workers", d.workers)),
            old_copyright_years=int(data.get("old_copyright_years", d.old_copyright_years)),
            points={**d.points, **{k: int(v) for k, v in (data.get("points") or {}).items()}},
        )
    except (TypeError, ValueError, AttributeError):
        raise ConfigError("rules.yaml, audit: timeout, workers, old_copyright_years и points — числа") from None
    if a.timeout <= 0 or a.workers < 1 or a.old_copyright_years < 1:
        raise ConfigError("rules.yaml, audit: timeout > 0, workers и old_copyright_years ≥ 1")
    return a


def _pain_points() -> list[tuple[int, int]]:
    return [(2, 25), (1, 15)]


@dataclass
class ReviewRules:
    """Отзывы 2ГИС: сколько читать и сколько баллов давать за доказанную боль."""

    enabled: bool = True
    actor_id: str = "dami_studio/2gis-reviews-scraper"
    per_place: int = 25  # самые свежие отзывы с текстом
    max_places: int = 100  # отзывы читаем только у лучших лидов поиска
    base_weight: float = 0.75  # балл без отзывов × вес …
    pain_points: list[tuple[int, int]] = field(default_factory=_pain_points)  # … + [минимум находок, баллы]
    unanswered_negative_points: int = 5
    max_points: int = 25


def _reviews(data: dict) -> ReviewRules:
    d = ReviewRules()
    try:
        r = ReviewRules(
            enabled=bool(data.get("enabled", d.enabled)),
            actor_id=str(data.get("actor_id", d.actor_id)),
            per_place=int(data.get("per_place", d.per_place)),
            max_places=int(data.get("max_places", d.max_places)),
            base_weight=float(data.get("base_weight", d.base_weight)),
            pain_points=[(int(a), int(b)) for a, b in data.get("pain_points", d.pain_points)],
            unanswered_negative_points=int(data.get("unanswered_negative_points", d.unanswered_negative_points)),
            max_points=int(data.get("max_points", d.max_points)),
        )
    except (TypeError, ValueError, AttributeError):
        raise ConfigError("rules.yaml, reviews: числа и список пар [минимум, баллы] в pain_points") from None
    if r.per_place < 1 or r.max_places < 0 or not 0 < r.base_weight <= 1:
        raise ConfigError("rules.yaml, reviews: per_place ≥ 1, max_places ≥ 0, 0 < base_weight ≤ 1")
    r.pain_points.sort(reverse=True)
    return r


@dataclass
class Rules:
    domains: dict[str, dict[str, str]]
    reviews_points: list[tuple[int, int]]
    rating_points: list[tuple[float, int]]
    readiness_points: dict[str, int]
    contact_points: dict[str, int]
    max_branches: int
    audit: AuditRules = field(default_factory=AuditRules)
    reviews: ReviewRules = field(default_factory=ReviewRules)


def load_rules(path: str | Path = "rules.yaml") -> Rules:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return Rules(
        domains={t: {d.lower(): name for d, name in ds.items()} for t, ds in data["domains"].items()},
        reviews_points=[(int(a), int(b)) for a, b in data["reviews_points"]],
        rating_points=[(float(a), int(b)) for a, b in data["rating_points"]],
        readiness_points=dict(data["readiness_points"]),
        contact_points=dict(data["contact_points"]),
        max_branches=int(data["max_branches"]),
        audit=_audit(data.get("audit") or {}),  # старый rules.yaml без секции — значения по умолчанию
        reviews=_reviews(data.get("reviews") or {}),
    )
