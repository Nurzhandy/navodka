"""Карточки организаций 2ГИС через Apify-актор (apify-client 3.x)."""

from __future__ import annotations

from typing import Any


class SourceError(Exception):
    pass


# Актор кладёт в датасет служебные строки: {"_diagnostic": true, "errorCode": "CITY_NOT_FOUND" | "NO_RESULTS", ...}
def _diagnostic_code(item: dict[str, Any]) -> str | None:
    return str(item.get("errorCode") or "") if item.get("_diagnostic") else None


def fetch_places(client: Any, actor_id: str, city: str, niche: str, limit: int) -> list[dict[str, Any]]:
    # locale не передаём: с "ru_RU" актор не находит казахстанские места (проверено пробным запуском)
    from leadgen.region import queries_for, search_city

    city = search_city(city)  # «Дубай» → «Dubai»: в заливе 2ГИС понимает английские названия
    run_input = {"searchQueries": queries_for([niche], city), "city": city, "maxItems": limit}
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
    return places_from_items(items, city, limit)


def places_from_items(items: list[dict[str, Any]], city: str, limit: int) -> list[dict[str, Any]]:
    """Датасет актора → карточки мест: служебные строки убираем, «город не найден» — понятная ошибка."""
    codes = [_diagnostic_code(i) for i in items]
    if "CITY_NOT_FOUND" in codes:
        raise SourceError(f"2ГИС: город «{city}» не найден (попробуй написание вроде «Алматы» или «Almaty»)")
    return [i for i, code in zip(items, codes) if code is None][:limit]
