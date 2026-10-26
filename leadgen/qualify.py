"""Решение «нужен ли бизнесу сайт» по адресам из карточки."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from leadgen.config import Rules
from leadgen.models import Lead, host_matches, host_of

# какой тип «не-сайта» показываем, если их несколько: самый явный сигнал — первым
_PRIORITY = ("linkpage", "social", "messenger", "aggregator")


@dataclass
class Qualification:
    is_lead: bool
    site_type: str  # none | social | messenger | linkpage | aggregator | real | chain
    reason: str


def classify_url(url: str, rules: Rules) -> tuple[str, str] | None:
    host = host_of(url)
    if host is None:
        return None
    for site_type in _PRIORITY:
        for domain, label in rules.domains.get(site_type, {}).items():
            if host_matches(host, domain):
                return site_type, label
    return "real", host


def branch_counts(leads: list[Lead]) -> Counter[str]:
    return Counter(lead.org_id for lead in leads if lead.org_id)


def qualify(lead: Lead, branches: Counter[str], rules: Rules) -> Qualification:
    in_run = branches[lead.org_id] if lead.org_id else 0
    if max(in_run, lead.branches or 0) > rules.max_branches:
        return Qualification(False, "chain", "Сеть")

    found = [c for c in (classify_url(u, rules) for u in lead.urls) if c]
    if any(site_type == "real" for site_type, _ in found):
        return Qualification(False, "real", "Сайт есть")

    for site_type in _PRIORITY:
        label = next((lbl for t, lbl in found if t == site_type), None)
        if label is None:
            continue
        if site_type == "aggregator":
            return Qualification(True, site_type, "Только карточка на агрегаторе")
        return Qualification(True, site_type, f"Вместо сайта {label}")
    return Qualification(True, "none", "Нет сайта")
