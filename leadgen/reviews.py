"""Боль клиентов из отзывов 2ГИС: «не дозвониться», «не отвечают в WhatsApp», «не смог записаться»…

Правила, а не нейросеть: бесплатно, предсказуемо, и каждую находку можно показать цитатой.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from leadgen.config import ReviewRules

_W = r"[^\s.!?]*"  # окончание слова
_GAP = r"(?:\S+\s+){0,4}?"  # до четырёх слов между частями фразы
_CHAT = (r"(?:what\s*s?\s*app|ватс?ап+\w*|вотсап+\w*|вацап+\w*|директ\w*|direct"
         r"|в\s+сообщени\w*|в\s+чат\w*|телеграм\w*)")

# вид боли → (что показать, шаблоны). Шаблоны применяются к тексту в нижнем регистре, ё → е.
PAIN_KINDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "unreachable": ("не дозвониться", (
        rf"не\s+(?:мог{_W}\s+|смог{_W}\s+|возможно\s+|реально\s+|удалось\s+)?дозвон",
        rf"дозвон{_W}\s+(?:невозможно|нереально|не\s+могу|не\s+смог)",
        r"(?:невозможно|нереально|сложно|трудно)\s+(?:\S+\s+)?дозвон",
        rf"(?:трубк{_W}\s+(?:\S+\s+)?не\s+(?:бер|подним))|(?:не\s+(?:бер|подним){_W}\s+трубк)",
        rf"телефон{_W}\s+(?:\S+\s+)?(?:выключен|недоступ|не\s+отвеча|молч)",
        rf"не\s+отвеча{_W}\s+(?:\S+\s+)?на\s+звонк",
        r"никто\s+не\s+(?:отвеча|бер|подним)",
        rf"(?:не\s+перезвонил|обещал{_W}\s+перезвонить)",
        r"телефон(?:ды)?\s+(?:көтермейді|алмайды|көтермеді|алмады)",
        # залив: английский и арабский
        r"(?:can t|cannot|can not|couldn t|could not|unable to|impossible to|never)\s+(?:\S+\s+){0,2}?"
        r"(?:reach|get through|get hold|contact)",
        r"(?:no one|nobody|noone)\s+(?:\S+\s+){0,2}?(?:answer|answers|answered|pick|picks|picked)",
        r"(?:don t|doesn t|didn t|do not|does not|did not|never|not)\s+(?:\S+\s+)?"
        r"(?:answer|answering|pick up|picking up)"
        r"\s+(?:\S+\s+){0,2}?(?:phone|phones|call|calls)",
        r"(?:phone|calls?)\s+(?:\S+\s+){0,3}?(?:unanswered|not answered|never answered|voicemail|switched off)",
        r"(?:never|didn t|did not)\s+call(?:ed)?\s+(?:me\s+|us\s+)?back|promised\s+to\s+call\s+(?:me\s+|us\s+)?back",
        r"(?:لا|ما|لم)\s+(?:\S+\s+)?(?:يرد|يردون|يردو|ردو|رد)\s+(?:\S+\s+){0,2}?(?:علي\s+)?"
        r"(?:الهاتف|التلفون|التليفون|الاتصال|الاتصالات|الجوال|المكالمه|المكالمات|التلفونات)",
        r"(?:محد|ماحد|لا\s+احد)\s+يرد",
        r"(?:صعب|مستحيل)\s+(?:\S+\s+)?(?:التواصل|الوصول|الاتصال)",
        r"(?:الهاتف|التلفون|الجوال|الرقم)\s+(?:\S+\s+)?(?:مغلق|مقفل|لا\s+يعمل|خارج\s+الخدمه)",
    )),
    "messenger": ("не отвечают в WhatsApp и соцсетях", (
        rf"{_CHAT}\s+{_GAP}(?:не\s+отвеч|не\s+ответ|игнор|молч|прочита{_W}\s+и\s+не)",
        rf"(?:не\s+отвеч{_W}|не\s+ответил{_W}|игнорир{_W})\s+{_GAP}{_CHAT}",
        rf"(?:написал{_W}|пишу|писал{_W})\s+{_GAP}(?:ответа\s+нет|без\s+ответа|никто\s+не\s+ответ|не\s+ответил)",
        # «писал им много раз, звонил почти 15 раз, они так и не ответили»
        rf"(?:писал{_W}|звонил{_W}|обращал{_W})\s+(?:\S+\s+){{0,10}}?так\s+и\s+не\s+(?:ответил|перезвонил)",
        r"(?:хабарлама|ватсап|whatsapp)\w*\s+(?:\S+\s+){0,3}?жауап\s+(?:бермейді|бермеді|жоқ)",
        # «три раза обращалась по ватсапу» — раз пришлось повторять, значит не ответили
        # «много раз обращался» без канала — это постоянный клиент, а не жалоба
        rf"(?:два|три|несколько|много|\d+)\s+раз{_W}\s+(?:\S+\s+){{0,2}}?(?:писал|обращал|звонил|напомина){_W}"
        rf"\s+(?:\S+\s+)?(?:по\s+|в\s+)?{_CHAT}",
        # «игнорят и не отвечают», «игнорируют сообщения» — но не «игнорируют критику»
        r"\bигнор\w*\s+(?:\S+\s+){0,3}?(?:не\s+отвеч|сообщени|звонк|вопрос|запрос|письм)",
        r"(?:whatsapp|instagram|dm|dms|message|messages|email|emails|chat)\s+(?:\S+\s+){0,4}?"
        r"(?:no reply|no response|no answer|ignored|never replied|never responded|didn t reply|did not reply"
        r"|didn t respond|did not respond|left on read)",
        r"(?:no reply|no response|never replied|never responded|didn t reply|didn t respond|did not reply"
        r"|did not respond|ignored)\s+(?:\S+\s+){0,4}?(?:whatsapp|message|messages|dm|dms|email|emails|texts?)",
        r"(?:messaged|texted|wrote|emailed)\s+(?:\S+\s+){0,6}?(?:no reply|no response|no answer"
        r"|never (?:replied|responded|heard back)|still waiting for (?:a\s+)?(?:reply|response))",
        r"(?:واتساب|واتس|الواتس|الواتساب|الرسائل|رساله|رسايل|الرسايل|الانستقرام|انستغرام)\s+(?:\S+\s+){0,4}?"
        r"(?:لا\s+يرد|لم\s+يرد|ما\s+رد|ما\s+يرد|ما\s+يردون|بدون\s+رد|ولا\s+رد|تجاهل)",
        r"(?:لا|لم|ما)\s+(?:يرد|يردون|يردو|ردو|رد)\s+(?:\S+\s+){0,2}?(?:علي\s+)?"
        r"(?:الواتس|الواتساب|واتساب|الرسائل|رسالتي|رسائلي|الرسايل)",
    )),
    "booking": ("сложно записаться", (
        rf"не\s+(?:смог{_W}|могу|могли|получилось|удалось)\s+(?:\S+\s+)?запис",
        rf"запис{_W}\s+(?:\S+\s+){{0,6}}?(?:невозможно|нереально|сложно|проблематично|целая\s+проблема)",
        r"(?:нет|отсутствует)\s+онлайн[\s-]*запис",
        rf"онлайн[\s-]*запис{_W}\s+(?:\S+\s+)?(?:не\s+работ|нет|не\s+было)",
        rf"записал{_W}\s+(?:нас\s+|меня\s+)?не\s+(?:на\s+(?:то|тот|ту|другое)|к\s+(?:тому|той|другому))",
        rf"(?:отмен{_W}|перенес{_W}|перенос{_W})\s+(?:\S+\s+){{0,2}}?запис",
        rf"запис{_W}\s+(?:\S+\s+){{0,3}}?(?:отменил|отменя|перенесл|перенос)",
        rf"(?:два|две|три|2|3|несколько)\s+(?:\S+\s+)?(?:клиент|пациент){_W}\s+на\s+(?:одно|то\s+же|одно\s+и\s+то\s+же)",
        r"зачем\s+записыва",
        rf"(?:перепутал{_W}|забыл{_W}|потерял{_W})\s+(?:\S+\s+){{0,2}}?(?:запис|время\s+приема)",
        r"(?:меня|нас)\s+не\s+было\s+в\s+(?:списке|записи)",
        r"жазыл(?:а\s+алмадым|у\s+мүмкін\s+емес)",
        r"(?:couldn t|could not|can t|cannot|unable to|impossible to)\s+(?:\S+\s+){0,2}?"
        r"(?:book|make an appointment|get an appointment|schedule|reserve|get a reservation)",
        r"(?:no|without)\s+online\s+(?:booking|reservation|appointment)",
        r"(?:cancel+ed|rescheduled|lost|forgot|mixed up)\s+(?:\S+\s+){0,3}?(?:appointment|booking|reservation)",
        r"(?:appointment|booking|reservation)\s+(?:\S+\s+){0,3}?(?:cancel+ed|not\s+(?:found|in\s+the\s+system)|lost"
        r"|mixed up)",
        r"double\s+booked|overbooked",
        r"(?:ما|لم|لا)\s+(?:قدرت|استطعت|استطيع|اقدر|نقدر|قدرنا)\s+(?:\S+\s+)?(?:احجز|الحجز|حجز|نحجز)",
        r"(?:الغاء|الغو|الغوا)\s+(?:\S+\s+){0,2}?(?:الحجز|الموعد|موعدي|حجزي)",
        r"(?:الحجز|الموعد|موعدي|حجزي)\s+(?:\S+\s+){0,3}?(?:الغي|تم\s+الغاء|مو\s+موجود|غير\s+موجود)",
        r"(?:لا\s+يوجد|ما\s+في|مافي)\s+حجز\s+(?:اونلاين|الكتروني)",
    )),
    "waiting": ("долгое ожидание", (
        rf"(?:прождал{_W}|ждал{_W}|ожидал{_W}|просидел{_W})\s+(?:\S+\s+){{0,3}}?(?:час|минут|ответ)",
        r"долго\s+(?:\S+\s+)?(?:отвеча|ждать|жда|ожида)",
        rf"ответил{_W}\s+(?:\S+\s+)?через\s+(?:\S+\s+)?(?:день|дня|дней|сутки|недел)",
        r"сағат\s+(?:\S+\s+){0,2}?күттім",
        rf"задержк{_W}\s+(?:\S+\s+){{0,3}}?(?:час|минут)",
        rf"подожд{_W}\s+(?:\S+\s+){{0,2}}?(?:минут|час)",
        rf"(?:полчаса|час{_W}|\d+\s+минут{_W})\s+(?:\S+\s+){{0,2}}?(?:жд|ожида|просидел|сидел)",
        r"приходится\s+(?:\S+\s+)?(?:ждать|ожидать)",
        r"(?:прием|приема)\s+(?:\S+\s+){0,2}?(?:с\s+)?задержк",
        r"(?:waited|waiting)\s+(?:\S+\s+){0,3}?(?:for\s+)?(?:over\s+|more\s+than\s+|almost\s+|nearly\s+)?"
        r"(?:an?\s+|\d+\s+)?(?:hour|hours|minutes|mins|ages|forever)",
        r"(?:long|endless|ridiculous)\s+(?:\S+\s+)?(?:wait|waiting|queue)",
        r"(?:took|takes)\s+(?:\S+\s+){0,2}?(?:hours|days|forever|ages)\s+to\s+(?:respond|reply|answer)",
        r"(?:delay|delayed|late)\s+(?:\S+\s+){0,3}?(?:\d+\s+)?(?:hour|hours|minutes|mins)",
        r"(?:انتظرت|انتظرنا|ننتظر|انتظار|الانتظار)\s+(?:\S+\s+){0,3}?(?:ساعه|ساعات|ساعتين|دقيقه|دقائق)",
        r"(?:انتظار|الانتظار)\s+(?:\S+\s+)?(?:طويل|طويله)",
        r"تاخير\s+(?:\S+\s+){0,2}?(?:ساعه|دقيقه|دقائق|في\s+الموعد)",
    )),
    "info": ("неактуальная информация о бизнесе", (
        rf"(?:цен{_W}|прайс{_W}|телефон{_W}|номер{_W}|график{_W}|адрес{_W}|информаци{_W}|режим{_W}|время\s+работы)"
        rf"\s+(?:\S+\s+){{0,2}}?(?:неактуальн|не\s+актуальн|устарел|не\s+соответств|не\s+совпада|другие|другой|другая)",
        r"нигде\s+(?:\S+\s+)?нет\s+(?:цен|прайс|информаци)",
        r"не\s+знают\s+(?:\S+\s+){0,2}?(?:цен|стоимост|прайс)",
        rf"не\s+(?:уведомил|предупредил|сказал|сообщил){_W}\s+(?:\S+\s+){{0,4}}?(?:платн|стоимост|цен)",
        rf"(?:пришл{_W}|приехал{_W}|подошл{_W})\s+(?:\S+\s+){{0,6}}?(?:закрыт|не\s+работа)",
        r"(?:price|prices|phone|number|hours|address|information|info|location|menu)\s+(?:\S+\s+){0,4}?"
        r"(?:outdated|out of date|wrong|incorrect|not updated|not accurate|inaccurate)",
        r"(?:wrong|incorrect|outdated)\s+(?:\S+\s+)?(?:phone|number|address|hours|location|information|prices?)",
        r"(?:came|arrived|went|showed up)\s+(?:\S+\s+){0,6}?(?:closed|not open)",
        r"(?:didn t|did not|never)\s+(?:tell|inform|mention|warn)\s+(?:\S+\s+){0,4}?(?:price|cost|fee|charge|extra)",
        r"(?:الاسعار|السعر|الرقم|العنوان|المعلومات|الدوام|اوقات\s+العمل|اوقات\s+الدوام)\s+(?:\S+\s+){0,3}?"
        r"(?:غلط|خطا|خاطئ|غير\s+صحيح|قديم|غير\s+محدث|مختلف)",
        r"(?:جيت|وصلت|رحت|ذهبت)\s+(?:\S+\s+){0,6}?(?:مسكر|مغلق|مقفل)",
    )),
}

_AR_MARKS = re.compile(r"[\u064B-\u0652\u0670\u0640]")  # огласовки и татвиль
_AR_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})


def _ar(text: str) -> str:
    """Арабский к одному написанию: «إلغاء الحجز» и «الغاء الحجز» — одна фраза."""
    return _AR_MARKS.sub("", text).translate(_AR_LETTERS)


def _compile(pattern: str) -> re.Pattern[str]:
    # «не» — отдельным словом: иначе «мне сказали» читается как «не сказали», «мне дозвонились» — как «не дозвон…»
    return re.compile(re.sub(r"(?<![а-яa-z])не\\s", r"\\bне\\s", _ar(pattern)))


_COMPILED = {k: (label, [_compile(p) for p in pats]) for k, (label, pats) in PAIN_KINDS.items()}
_SENTENCES = re.compile(r"[^.!?؟\n]+[.!?؟]?")
QUOTE_MAX = 180


@dataclass
class Review:
    text: str
    rating: int | None
    date: str  # ISO, может быть пустой
    answered: bool
    url: str


@dataclass
class Pain:
    kind: str
    label: str
    quote: str
    rating: int | None
    date: str
    url: str


@dataclass
class ReviewInsight:
    checked: int = 0  # сколько отзывов с текстом прочитали
    pains: list[Pain] = field(default_factory=list)  # не больше одной находки на отзыв
    negative: int = 0
    unanswered_negative: int = 0
    last_review: str = ""
    unanswered: list[Pain] = field(default_factory=list)  # негатив без ответа владельца — цитатами

    def kinds(self) -> Counter[str]:
        return Counter(p.kind for p in self.pains)

    def summary(self) -> str:
        """«не дозвониться (2), сложно записаться» — для таблицы."""
        parts = [f"{PAIN_KINDS[k][0]} ({n})" if n > 1 else PAIN_KINDS[k][0] for k, n in self.kinds().most_common()]
        if self.unanswered_negative:
            n = self.unanswered_negative
            parts.append(f"{n} {_plural(n, 'негативный отзыв', 'негативных отзыва', 'негативных отзывов')} без ответа")
        return ", ".join(parts)


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


_PUNCT = re.compile(r"[^\w\s]")


def _norm(text: str) -> str:
    """Нижний регистр, ё → е, пунктуация → пробел: «в WhatsApp, мне не ответили» читается как одна фраза."""
    return " ".join(_PUNCT.sub(" ", _ar(text.lower().replace("ё", "е"))).split())


def parse_review(raw: dict[str, Any]) -> Review | None:
    """Строка актора dami_studio/2gis-reviews-scraper → Review. Служебные строки и отзывы без текста — None."""
    if raw.get("_diagnostic"):
        return None
    text = str(raw.get("text") or "").strip()
    if not text:
        return None
    try:
        rating = int(raw["rating"]) if raw.get("rating") is not None else None
    except (TypeError, ValueError):
        rating = None
    return Review(
        text=text,
        rating=rating,
        date=str(raw.get("dateCreated") or ""),
        answered=bool(str(raw.get("officialAnswerText") or "").strip()),
        url=str(raw.get("reviewUrl") or raw.get("placeUrl") or ""),
    )


def _quote(text: str, match_text: str) -> str:
    """Предложение, где нашлась боль, — коротко и без переписывания."""
    norm_match = _norm(match_text)
    for sentence in _SENTENCES.findall(text):
        if norm_match[:12] in _norm(sentence):
            s = sentence.strip()
            return s if len(s) <= QUOTE_MAX else s[: QUOTE_MAX - 1].rstrip() + "…"
    s = " ".join(text.split())
    return s if len(s) <= QUOTE_MAX else s[: QUOTE_MAX - 1].rstrip() + "…"


def find_pain(review: Review) -> Pain | None:
    norm = _norm(review.text)
    for kind, (label, patterns) in _COMPILED.items():
        for p in patterns:
            m = p.search(norm)
            if m:
                # цитату ищем в исходном тексте по найденному фрагменту
                return Pain(kind, label, _quote(review.text, m.group(0)), review.rating, review.date, review.url)
    return None


def analyze(raw_reviews: list[dict[str, Any]]) -> ReviewInsight:
    insight = ReviewInsight()
    for raw in raw_reviews:
        review = parse_review(raw)
        if review is None:
            continue
        insight.checked += 1
        if review.date > insight.last_review:
            insight.last_review = review.date
        negative = review.rating is not None and review.rating <= 3
        if negative:
            insight.negative += 1
            if not review.answered:
                insight.unanswered_negative += 1
                insight.unanswered.append(Pain("unanswered", "негатив без ответа владельца",
                                               _quote(review.text, review.text[:12]), review.rating,
                                               review.date, review.url))
        pain = find_pain(review)
        # в отзыве на 5★ «долго ждал, но оно того стоило» и «спасибо за переносы записи» — не боль;
        # а «не дозвониться» и «не отвечают в WhatsApp» — боль при любой оценке
        contact_pain = pain is not None and pain.kind in ("unreachable", "messenger")
        if pain and (review.rating is None or review.rating <= 4 or contact_pain):
            insight.pains.append(pain)
    return insight


def by_place(raw_reviews: list[dict[str, Any]]) -> dict[str, ReviewInsight]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for raw in raw_reviews:
        pid = str(raw.get("placeId") or "")
        if pid and not raw.get("_diagnostic"):
            grouped.setdefault(pid, []).append(raw)
    return {pid: analyze(items) for pid, items in grouped.items()}


def review_points(insight: ReviewInsight, rules: ReviewRules) -> int:
    """Прибавка к баллу за доказанную боль. Один отзыв — случайность, два — закономерность."""
    pains = len(insight.pains)
    points = next((pts for minimum, pts in rules.pain_points if pains >= minimum), 0)
    if insight.unanswered_negative:
        points += rules.unanswered_negative_points
    return min(points, rules.max_points)


def rescore(base: int, insight: ReviewInsight | None, rules: ReviewRules) -> int:
    """Отзывы проверены → балл = база × вес + боль. Без проверки отзывов балл не меняется.

    Так «горячими» (85+) становятся только бизнесы, у которых клиенты сами пишут о проблеме.
    """
    if insight is None:
        return base
    return max(0, min(100, round(base * rules.base_weight) + review_points(insight, rules)))


def quotes_payload(insight: ReviewInsight, limit: int = 5, *, unanswered: bool = False) -> list[dict[str, Any]]:
    """Цитаты для CRM: боль (по умолчанию) или негативные отзывы, на которые владелец не ответил."""
    source = insight.unanswered if unanswered else insight.pains
    return [
        {"kind": p.kind, "label": p.label, "quote": p.quote, "rating": p.rating, "date": p.date[:10], "url": p.url}
        for p in source[:limit]
    ]
