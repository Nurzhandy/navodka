"""Балл 0–100: насколько горячий лид. Веса — в rules.yaml."""

from __future__ import annotations

from leadgen.config import Rules
from leadgen.models import Lead
from leadgen.qualify import Qualification


def _by_threshold(value: float | None, table: list[tuple[int, int]] | list[tuple[float, int]]) -> int:
    if value is None:
        return 0
    return next((pts for minimum, pts in table if value >= minimum), 0)


def score(lead: Lead, q: Qualification, rules: Rules) -> int:
    activity = _by_threshold(lead.reviews, rules.reviews_points)
    quality = _by_threshold(lead.rating, rules.rating_points)

    if q.site_type == "bad_site":  # сайт уже есть — насколько он плохой
        readiness = max((rules.audit.points.get(s, 0) for s in q.signals), default=0)
    else:
        readiness = rules.readiness_points.get(q.site_type, 0)
        if not readiness and (lead.socials or lead.instagram):
            readiness = rules.readiness_points["socials_in_card"]

    if lead.whatsapp:
        contact = rules.contact_points["whatsapp"]
    elif lead.phones:
        contact = rules.contact_points["phone"]
    else:
        contact = 0

    return max(0, min(100, activity + quality + readiness + contact))
