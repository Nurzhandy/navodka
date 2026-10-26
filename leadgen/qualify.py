"""Решение «нужен ли бизнесу сайт» по адресам из карточки."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from leadgen.config import Rules
from leadgen.models import Lead, host_matches, host_of
from leadgen.site_audit import Audit

# какой тип «не-сайта» показываем, если их несколько: самый явный сигнал — первым
_PRIORITY = ("linkpage", "social", "messenger", "aggregator")


@dataclass
class Qualification:
    is_lead: bool
    site_type: str  # none | social | messenger | linkpage | aggregator | real | chain | bad_site | unchecked
    reason: str
    site: str = ""  # для bad_site: адрес проверенного сайта
    signals: tuple[str, ...] = ()  # для bad_site: проблемы сайта (site_audit)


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


def real_urls(lead: Lead, rules: Rules) -> list[str]:
    return [u for u in lead.urls if (c := classify_url(u, rules)) and c[0] == "real"]


def apply_audit(q: Qualification, lead: Lead, audits: dict[str, Audit], rules: Rules) -> Qualification:
    """Бизнес с настоящим сайтом — лид, только если все его сайты плохие."""
    if q.site_type != "real":
        return q
    results = [audits.get(u) or Audit(u, "unknown") for u in real_urls(lead, rules)]
    if any(a.verdict == "good" for a in results):
        return q
    if results and all(a.verdict == "bad" for a in results):
        first = results[0]
        return Qualification(True, "bad_site", "Плохой сайт: " + ", ".join(first.labels),
                             site=first.url, signals=first.signals)
    return Qualification(False, "unchecked", "Сайт не проверен")
