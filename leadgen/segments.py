"""Готовые сегменты вместо одной ниши: несколько запросов в 2ГИС сразу и фильтр по рубрикам.

Сегмент выбирается словом в поле «ниша» (например «бренды одежды»). Наводка ищет по всем его запросам,
делит лимит мест поровну между ними и выкидывает тех, кто под сегмент не подходит:
государственные школы, кадровые и страховые «агентства», секонд-хенды.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from leadgen import region


@dataclass(frozen=True)
class Segment:
    label: str
    queries: tuple[str, ...]
    exclude: str  # регулярка по названию и рубрикам: такие места не лиды
    include: str = ""  # если задана — место должно ей соответствовать (поиск 2ГИС по таким запросам шумный)


_STATE = (r"\bкгу\b|\bгу\b|\bгкп\b|\bгккп\b|\bргп\b|государствен|акимат"
          r"|government|ministry|municipality|حكومي|وزارة|بلدية")  # залив: карточки по-английски и по-арабски

AGENCIES = Segment(
    "агентства",
    ("рекламное агентство", "маркетинговое агентство", "агентство недвижимости", "туристическое агентство"),
    _STATE + r"|кадров|рекрут|страхов|коллектор|ритуал|похорон|брачн|охран|нотари|юридическ|банк"
    # рекламные «агентства», которые на деле печатают и делают вывески, — не покупатели видео
    r"|полиграф|рекламных конструкций|наружн\w* реклам|световая реклама|печатн|оценк\w* собственн|картограф|2гис"
    r"|recruit|staffing|manpower|insurance|printing|signage|\bsigns\b|typing cent|pro services|legal|lawyer"
    r"|توظيف|تأمين|طباعة|لافتات",
)
CLOTHING = Segment(
    "бренды одежды",
    ("бренд одежды", "шоурум одежды", "дизайнер одежды", "магазин одежды"),
    _STATE + r"|секонд|second|комисси|ремонт одежды|химчист|спецодежд|униформ|рынок|базар|оптов"
    r"|thrift|tailor|alteration|laundry|dry clean|uniform|wholesale|souq|خياط|مغسلة|جملة",
)
SCHOOLS = Segment(
    "современные школы",
    ("образовательный центр", "курсы английского языка", "школа программирования", "онлайн-школа",
     "подготовка к ЕНТ"),
    _STATE + r"|общеобразовательн|школа-гимназия|школа-лицей|детск\w* сад|ясли|колледж|университет|"
    r"институт|автошкол|№\s*\d|школа\s+\d"
    # «учебные центры» салонов красоты и курсы охраны труда — не то
    r"|ногт|маникюр|барбер|парикмахер|косметик|студия красоты|охран|рабочим профессиям|спортивн\w* секци"
    r"|nursery|kindergarten|college|university|institute|driving|public school|nail|beauty|safety"
    r"|حضانة|جامعة|كلية|قيادة",
)
# Кто продаёт услуги малому бизнесу и кому нужны клиенты: веб-студии, SMM, маркетинг, таргет, видео.
# Фрилансеров в 2ГИС мало — они попадают сюда, когда зарегистрированы как ИП или частный специалист.
DIGITAL_RUBRICS = (
    r"разработка и продвижение сайтов|реклама в интернете|реклама в сми|рекламн\w* (агентств|компани)|маркетинг|"
    r"автоматизация бизнес|разработка мобильных|программное обеспечение|pr и связи|дизайн рекламы|"
    r"видеосъемк|видеопродакшн|smm|digital|веб-студи|web|таргет|агентств|media|медиа"
    r"|advertising|marketing|software|\bit\b|design|production|seo|social|agency|تسويق|إعلان|دعاية|برمجيات|تصميم|مواقع"
)
DIGITAL = Segment(
    "digital-агентства и фрилансеры",
    ("разработка сайтов", "веб-студия", "SMM агентство", "маркетинговое агентство", "таргетолог"),
    _STATE + r"|полиграф|печат|оценк\w* собственн|картограф|2гис|исследовательск|институт|социологич|"
    r"ремонт компьютер|бухгалтер|школ|детск\w* сад|research|социальн|damu|"
    r"недвижим|туристич|турагент|кадров|рекрут|страхов|брачн|ритуал"  # «агентства», которые бизнесу не продают
    r"|printing|research|real estate|travel|tour|recruit|insurance|computer repair|accounting|school"
    r"|طباعة|عقار|سفر|سياحة",
    include=DIGITAL_RUBRICS,
)
ALL = Segment(
    "агентства, бренды одежды и школы",
    AGENCIES.queries + CLOTHING.queries + SCHOOLS.queries,
    "",  # фильтр — у того сегмента, по чьему запросу место найдено, см. allowed()
)

# не 2ГИС: профили фрилансеров ищутся в Instagram (leadgen/sources/instagram.py), поиск только под «парсер клиентов»
INSTAGRAM_FREELANCERS = "фрилансеры в instagram"

SEGMENTS: dict[str, Segment] = {s.label: s for s in (AGENCIES, CLOTHING, SCHOOLS, ALL, DIGITAL)}
_PARTS = {ALL.label: (AGENCIES, CLOTHING, SCHOOLS)}


def is_instagram(niche: str) -> bool:
    """Фрилансеры из Instagram — только под «парсер клиентов»."""
    return " ".join(niche.lower().split()) == INSTAGRAM_FREELANCERS


# --- эксперты в Instagram: нутрициологи, тренеры, преподаватели музыки ---

@dataclass(frozen=True)
class Sphere:
    key: str
    label: str  # как в поле «ниша»: «эксперты: психология»
    title: str  # в форме после «в сфере …» — родительный падеж
    queries: tuple[str, ...]  # поиск профилей в Instagram, к каждому добавляется город
    queries_en: tuple[str, ...]  # то же в городах залива
    match: str  # регулярка по имени, нику, шапке и категории: эксперт именно этой сферы
    aliases: tuple[str, ...] = ()  # старые названия сфер — поиски, начатые до переименования


EXPERTS = "эксперты"
# Ниши инфобизнеса, которые не пересекаются: у каждой свои эксперты, свои продукты и своя аудитория.
SPHERES: dict[str, Sphere] = {s.key: s for s in (
    Sphere("nutrition", "питание", "питания и похудения",
           ("нутрициолог", "диетолог", "коуч по питанию"), ("nutritionist", "dietitian", "nutrition coach"),
           r"нутрици|диетолог|питани|похуд|\bпп\b|рацион|nutri|diet|weight loss|тамақтан", ("диета",)),
    Sphere("fitness", "фитнес и спорт", "фитнеса и спорта",
           ("фитнес тренер", "персональный тренер", "онлайн тренер", "тренер по йоге"),
           ("fitness coach", "personal trainer", "online coach", "yoga teacher"),
           r"фитнес|тренер|тренировк|пилатес|стретчинг|йога|бокс|единоборств|спорт|"
           r"fitness|trainer|coach|workout|pilates|yoga|boxing|sport|жаттықтыр", ("фитнес", "спорт")),
    Sphere("psychology", "психология", "психологии и отношений",
           ("психолог", "семейный психолог", "психотерапевт"), ("psychologist", "family therapist", "psychotherapist"),
           r"психолог|психотерап|гештальт|кпт|травм|отношени|тревог|самооценк|psycholog|therap|counsel|психология"),
    Sphere("coaching", "коучинг", "коучинга и личной эффективности",
           ("коуч", "лайф коуч", "бизнес коуч", "наставник"), ("life coach", "business coach", "mentor"),
           r"коуч|наставни|ментор|лайф|продуктивн|эффективн|мышлени|предназначени|coach|mentor|mindset"),
    Sphere("beauty", "красота", "красоты (обучение мастеров)",
           ("обучение косметологов", "обучение бровистов", "обучение маникюру", "обучение визажу"),
           ("beauty academy", "brow training", "nail training", "makeup course"),
           r"обучени|курс|академи|наставни|ученик|модел|косметолог|бров|ресниц|маникюр|ногт|визаж|"
           r"academy|training|course|brow|lash|nail|makeup|beauty"),
    Sphere("languages", "иностранные языки", "иностранных языков",
           ("репетитор английского", "преподаватель английского", "курсы корейского", "репетитор китайского"),
           ("english tutor", "arabic tutor", "language teacher"),
           r"английск|англ\b|english|ielts|toefl|корейск|китайск|немецк|турецк|арабск|испанск|французск|"
           r"репетитор|преподаватель язык|tutor|language|ағылшын"),
    Sphere("music", "музыка", "музыки и вокала",
           ("уроки вокала", "уроки гитары", "уроки фортепиано", "преподаватель музыки"),
           ("vocal coach", "guitar teacher", "piano teacher", "music teacher"),
           r"вокал|гитар|фортепиано|пианино|скрипк|барабан|укулеле|музык|vocal|singing|guitar|piano|violin|music",
           ("гитара", "скрипка")),
    Sphere("finance", "финансы", "финансов и инвестиций",
           ("финансовый консультант", "инвестиции обучение", "финансовая грамотность"),
           ("financial advisor", "investment coach", "personal finance"),
           r"финанс|инвест|капитал|бюджет|пассивн\w* доход|акци|трейд|крипт|finance|invest|wealth|trading"),
    Sphere("esoteric", "астрология и эзотерика", "астрологии и эзотерики",
           ("астролог", "нумеролог", "таролог", "дизайн человека"),
           ("astrologer", "numerologist", "tarot reader"),
           r"астролог|нумеролог|таро|эзотер|дизайн человека|натальн|энергопрактик|astrolog|numerolog|tarot|esoter"),
    Sphere("parenting", "дети и родители", "детского развития и родительства",
           ("логопед", "детский психолог", "нейропсихолог", "подготовка к школе"),
           ("speech therapist", "child psychologist", "early learning"),
           r"логопед|нейропсихолог|детск|ребен|ребён|мам|родител|подготовк\w* к школе|развити|"
           r"speech|child|kids|parent|montessori"),
)}
EXPERT_SERVICES = ("launch", "site", "chatbot", "booking", "smm", "aivideo")  # без отзывов и рекламы 2ГИС


def expert_sphere(niche: str) -> Sphere | None:
    """«эксперты: фитнес» → сфера «фитнес»; не эксперты — None."""
    text = " ".join(niche.lower().replace("ё", "е").split())
    if not text.startswith(EXPERTS):
        return None
    rest = text[len(EXPERTS):].strip(" :—-,")
    return next((sp for sp in SPHERES.values() if rest in (sp.label, sp.key, *sp.aliases)), None)


def is_expert(niche: str) -> bool:
    return expert_sphere(niche) is not None


def uses_instagram(niche: str) -> bool:
    """Ищем не в 2ГИС, а в Instagram: фрилансеры и эксперты."""
    return is_instagram(niche) or is_expert(niche)


def expert_ok(sphere: Sphere, raw: dict[str, Any]) -> bool:
    """Профиль — эксперт этой сферы, а не случайный аккаунт с похожим именем."""
    text = " ".join(str(raw.get(k) or "") for k in ("name", "biography", "categoryPrimary", "address"))
    return bool(re.search(sphere.match, text.lower().replace("ё", "е")))


def find(niche: str) -> Segment | None:
    return SEGMENTS.get(" ".join(niche.lower().split()))


def queries(niche: str, city: str = "") -> list[str]:
    """Запросы в 2ГИС; в городах залива — по-английски (см. leadgen/region.py)."""
    segment = find(niche)
    return region.queries_for(list(segment.queries) if segment else [niche], city)


def per_query(niche: str, limit: int, city: str = "") -> int | None:
    """Делим лимит между запросами, чтобы первый запрос не съел все места."""
    return math.ceil(limit / len(queries(niche, city))) if find(niche) else None


def _text(raw: dict[str, Any]) -> str:
    # только название и главная рубрика: побочные рубрики у 2ГИС слишком широкие
    # (у агентства недвижимости среди них бывают «юридические услуги»)
    parts = [raw.get("name"), raw.get("categoryPrimary")]
    return " ".join(str(p) for p in parts if p).lower().replace("ё", "е")


def _segment_ok(segment: Segment, text: str) -> bool:
    if segment.include and not re.search(segment.include, text):
        return False
    return not (segment.exclude and re.search(segment.exclude, text))


def allowed(niche: str, raw: dict[str, Any]) -> bool:
    segment = find(niche)
    if segment is None:
        return True
    text = _text(raw)
    parts = _PARTS.get(segment.label)
    if parts is None:
        return _segment_ok(segment, text)
    # смешанный сегмент: оставляем, если место проходит фильтр хотя бы одного «своего» сегмента
    query = str(raw.get("searchQuery") or raw.get("query") or "").lower()
    own = [p for p in parts if query in p.queries or query in map(region.translate_query, p.queries)]
    return any(_segment_ok(p, text) for p in own) if own else all(_segment_ok(p, text) for p in parts)


def is_digital(name: str, category: str) -> bool:
    """Продаёт ли место маркетинговые и IT-услуги бизнесу — то есть может ли купить парсер клиентов."""
    return _segment_ok(DIGITAL, f"{name} {category}".lower().replace("ё", "е"))


def keep(niche: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [raw for raw in items if allowed(niche, raw)]
