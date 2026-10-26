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


@dataclass
class Rules:
    domains: dict[str, dict[str, str]]
    reviews_points: list[tuple[int, int]]
    rating_points: list[tuple[float, int]]
    readiness_points: dict[str, int]
    contact_points: dict[str, int]
    max_branches: int
    audit: AuditRules = field(default_factory=AuditRules)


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
    )
