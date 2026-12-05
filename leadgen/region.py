"""Страны Персидского залива: города, язык сообщений и перевод поисковых запросов для 2ГИС.

2ГИС (в арабских странах — Urbi, домен 2gis.ae) отдаёт карточки в ОАЭ, Катаре, Омане и Бахрейне —
проверено пробными запусками актора в декабре 2026. Эр-Рияд, Джидда, Кувейт и Багдад город находят,
но мест в них нет; Сана, Амман и Эрбиль не находятся вовсе — их в списке нет.

В заливе 2ГИС ищет по-английски («dentist»), а не по-русски, поэтому русские ниши и запросы
сегментов переводятся. Сообщения бизнесу здесь — на английском или арабском.
"""

from __future__ import annotations

from typing import Any

from leadgen.models import host_matches, host_of

# город для 2ГИС (по-английски) → страна; первое имя в списке — как показываем в подсказке
GULF_CITIES: dict[str, tuple[str, tuple[str, ...]]] = {
    "Dubai": ("ОАЭ", ("дубай", "دبي")),
    "Abu Dhabi": ("ОАЭ", ("абу-даби", "абу даби", "أبوظبي", "أبو ظبي")),
    "Sharjah": ("ОАЭ", ("шарджа", "الشارقة")),
    "Ajman": ("ОАЭ", ("аджман", "عجمان")),
    "Al Ain": ("ОАЭ", ("аль-айн", "аль айн", "العين")),
    "Ras Al Khaimah": ("ОАЭ", ("рас-эль-хайма", "рас эль хайма", "رأس الخيمة")),
    "Fujairah": ("ОАЭ", ("фуджейра", "الفجيرة")),
    "Umm Al Quwain": ("ОАЭ", ("умм-эль-кайвайн", "أم القيوين")),
    "Doha": ("Катар", ("доха", "الدوحة", "qatar", "катар")),
    "Muscat": ("Оман", ("маскат", "مسقط")),
    "Manama": ("Бахрейн", ("манама", "المنامة", "bahrain", "бахрейн")),
}

_ALIASES: dict[str, str] = {}
for _city, (_country, _names) in GULF_CITIES.items():
    for _n in (_city, *_names):
        _ALIASES[" ".join(_n.lower().replace("ё", "е").split())] = _city

LANGS = ("en", "ar")  # переведённые языки сообщений для бизнеса в заливе
# в 2ГИС Дубая много русскоязычных клиентов и владельцев (отзывы там в основном по-русски) — русский тоже можно
GULF_LANGS = (*LANGS, "ru")


def _key(city: str) -> str:
    return " ".join((city or "").lower().replace("ё", "е").replace("—", "-").split())


def gulf_city(city: str) -> str | None:
    """«Дубай», «dubai», «دبي» → «Dubai»; не город залива — None."""
    return _ALIASES.get(_key(city))


def search_city(city: str) -> str:
    """Название, которое 2ГИС точно поймёт: города залива — по-английски, остальные как ввели."""
    return gulf_city(city) or (city or "").strip()


def is_gulf_lead(lead: dict[str, Any]) -> bool:
    """Лид из залива: карточка на 2gis.ae или город залива (у старых лидов ссылки может не быть)."""
    if host_matches(host_of(str(lead.get("twogis_url") or "")), "2gis.ae"):
        return True
    return gulf_city(str(lead.get("city") or "")) is not None


def message_langs(lead: dict[str, Any]) -> tuple[str, ...]:
    """На каких языках можно писать этому бизнесу шаблоном; первый — по умолчанию."""
    return GULF_LANGS if is_gulf_lead(lead) else ("ru",)


def pick_lang(lead: dict[str, Any], wanted: str | None) -> str:
    langs = message_langs(lead)
    return wanted if wanted in langs else langs[0]


# --- запросы для 2ГИС в заливе ---

QUERIES_EN: dict[str, tuple[str, ...]] = {
    # ниши из подсказки
    "стоматология": ("dental clinic",),
    "стоматологии": ("dental clinic",),
    "салон красоты": ("beauty salon",),
    "автосервис": ("car service",),
    "кофейня": ("coffee shop",),
    "ресторан": ("restaurant",),
    "фитнес-клуб": ("fitness club",),
    "ветеринарная клиника": ("veterinary clinic",),
    "барбершоп": ("barbershop",),
    "детский центр": ("kids center",),
    "мебель на заказ": ("custom furniture",),
    "клиника": ("clinic",),
    "кафе": ("cafe",),
    "отель": ("hotel",),
    "юрист": ("lawyer",),
    "химчистка": ("dry cleaning",),
    "цветы": ("flower shop",),
    "пекарня": ("bakery",),
    "спа": ("spa",),
    "йога": ("yoga studio",),
    "автомойка": ("car wash",),
    "недвижимость": ("real estate agency",),
    # запросы готовых сегментов (leadgen/segments.py)
    "рекламное агентство": ("advertising agency",),
    "маркетинговое агентство": ("marketing agency",),
    "агентство недвижимости": ("real estate agency",),
    "туристическое агентство": ("travel agency",),
    "бренд одежды": ("clothing brand",),
    "шоурум одежды": ("fashion showroom",),
    "дизайнер одежды": ("fashion designer",),
    "магазин одежды": ("clothing store",),
    "образовательный центр": ("education center",),
    "курсы английского языка": ("english courses",),
    "школа программирования": ("coding school",),
    "онлайн-школа": ("online courses",),
    "подготовка к ент": ("training center",),  # ЕНТ — казахстанский экзамен; в заливе — учебные центры
    "разработка сайтов": ("web development",),
    "веб-студия": ("web design",),
    "smm агентство": ("social media agency",),
    "таргетолог": ("digital marketing",),
}


def translate_query(query: str) -> str:
    """Русский запрос → английский для 2ГИС в заливе; неизвестный оставляем (можно ввести по-английски)."""
    found = QUERIES_EN.get(_key(query))
    return found[0] if found else query.strip()


def queries_for(queries: list[str], city: str) -> list[str]:
    """Запросы для города: в заливе — переведённые, без повторов; в остальных городах — как есть."""
    if gulf_city(city) is None:
        return list(queries)
    out: list[str] = []
    for q in queries:
        t = translate_query(q)
        if t not in out:
            out.append(t)
    return out


# --- Россия: тексты на русском, как в Казахстане; отличается только страна в подсказке для AI ---

RUSSIAN_CITIES = ("москва", "санкт-петербург", "петербург", "спб", "новосибирск", "екатеринбург", "казань",
                  "нижний новгород", "красноярск", "челябинск", "самара", "уфа", "ростов-на-дону", "краснодар",
                  "омск", "воронеж", "пермь", "волгоград", "сочи", "тюмень")


def is_russia_lead(lead: dict[str, Any]) -> bool:
    """Карточка на 2gis.ru или российский город."""
    if host_matches(host_of(str(lead.get("twogis_url") or "")), "2gis.ru"):
        return True
    return _key(str(lead.get("city") or "")) in RUSSIAN_CITIES
