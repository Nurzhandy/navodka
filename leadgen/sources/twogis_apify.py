"""Карточки организаций 2ГИС через Apify-актор."""

from __future__ import annotations

from typing import Any


class SourceError(Exception):
    pass


def _is_city_not_found(item: dict[str, Any]) -> bool:
    # TODO(пробный запуск): уточнить форму строки-ошибки актора. По документации
    # актора — строка с маркером CITY_NOT_FOUND; ищем его в любом строковом поле.
    return any(isinstance(v, str) and "CITY_NOT_FOUND" in v for v in item.values())


def fetch_places(client: Any, actor_id: str, city: str, niche: str, limit: int) -> list[dict[str, Any]]:
    run_input = {"searchQueries": [niche], "city": city, "maxItems": limit, "locale": "ru_RU"}
    run = client.actor(actor_id).call(run_input=run_input)
    if run is None:
        raise SourceError("Apify: запуск не вернул результат")
    if run.get("status") != "SUCCEEDED":
        raise SourceError(f"Apify: запуск завершился со статусом {run.get('status')}")
    items = list(client.dataset(run["defaultDatasetId"]).iterate_items())
    if any(_is_city_not_found(i) for i in items):
        raise SourceError(f"2ГИС: город «{city}» не найден")
    return items
