"""Карточки организаций 2ГИС через Apify-актор (apify-client 3.x)."""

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
    try:
        # max_items ограничивает оплату на стороне платформы, даже если актор проигнорирует maxItems
        run = client.actor(actor_id).call(run_input=run_input, max_items=limit)
        if run is None:
            raise SourceError("Apify: запуск не вернул результат")
        if run.status != "SUCCEEDED":
            raise SourceError(f"Apify: запуск завершился со статусом {run.status}")
        items = [i for i in client.dataset(run.default_dataset_id).iterate_items() if isinstance(i, dict)]
    except SourceError:
        raise
    except Exception as e:  # неверный токен, нет кредита, сеть — всё это ошибка источника
        raise SourceError(f"Apify: {e}") from e
    if any(_is_city_not_found(i) for i in items):
        raise SourceError(f"2ГИС: город «{city}» не найден")
    return items[:limit]
