"""Боль из отзывов: что считается болью, что нет, и как это меняет балл."""

import json
from pathlib import Path

import pytest

from leadgen.config import ReviewRules
from leadgen.reviews import analyze, by_place, find_pain, parse_review, rescore, review_points

RULES = ReviewRules()
FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "twogis_reviews_sample.json").read_text(encoding="utf-8"))


def raw(text, rating=2, answer=None, place="1", date="2026-11-01T10:00:00+05:00"):
    return {"placeId": place, "text": text, "rating": rating, "officialAnswerText": answer, "dateCreated": date,
            "reviewUrl": f"https://2gis.kz/almaty/firm/{place}/tab/reviews"}


def kind(text, rating=2):
    pain = find_pain(parse_review(raw(text, rating)))
    return pain.kind if pain else None


@pytest.mark.parametrize("text, expected", [
    ("Невозможно дозвониться, звонила раз десять", "unreachable"),
    ("Не смогла дозвониться до регистратуры весь день", "unreachable"),
    ("Трубку никто не берёт, хотя написано что работают", "unreachable"),
    ("Обещали перезвонить и пропали", "unreachable"),
    ("Телефон көтермейді, бір сағат хабарластым", "unreachable"),
    ("Написал в WhatsApp, мне так и не ответили", "messenger"),
    ("В ватсапе игнорируют уже второй день", "messenger"),
    ("Не отвечают в директе", "messenger"),
    ("Ватсапқа жаздым, жауап бермейді", "messenger"),
    ("Не смогла записаться на удобное время, всё занято и никто не помогает", "booking"),
    ("Записали не на то время, пришлось ждать", "booking"),
    ("Нет онлайн-записи, только по звонку", "booking"),
    ("Перепутали мою запись, врач был не в курсе", "booking"),
    ("Прождали почти час в коридоре", "waiting"),
    ("Ответили через два дня, когда уже не надо было", "waiting"),
    ("Цены на сайте неактуальные, на месте всё дороже", "info"),
    ("Приехали по графику из 2ГИС, а там закрыто", "info"),
])
def test_finds_pain(text, expected):
    assert kind(text) == expected


@pytest.mark.parametrize("text", [
    "Отличный врач, всё быстро и без боли!",
    "Мадиға өте риза болдым. Екі тісті 20 минут ішінде оңай жұлып берді.",
    "Записалась через WhatsApp, ответили сразу, очень удобно",
    "Дозвонилась с первого раза, администратор вежливый",
    "Кушты",
])
def test_praise_is_not_pain(text):
    assert kind(text, rating=5) is None


def test_waiting_in_five_star_review_is_not_pain():
    insight = analyze([raw("Долго ждала своей очереди, но врач супер, всем советую", rating=5)])
    assert insight.pains == []


def test_contact_pain_counts_even_in_five_star_review():
    insight = analyze([raw("Врач отличный, но дозвониться невозможно, пишите в ватсап", rating=5)])
    assert [p.kind for p in insight.pains] == ["unreachable"]


def test_quote_is_the_sentence_with_the_pain():
    insight = analyze([raw("Лечение хорошее. Но дозвониться невозможно! Пришлось ехать лично.")])
    assert insight.pains[0].quote == "Но дозвониться невозможно!"


def test_long_quote_is_trimmed():
    text = "Невозможно дозвониться " + "очень " * 80
    quote = analyze([raw(text)]).pains[0].quote
    assert len(quote) <= 180 and quote.endswith("…")


def test_unanswered_negative_and_summary():
    insight = analyze([
        raw("Не дозвониться никак", rating=1),
        raw("Трубку не берут", rating=2, answer="Извините, исправим"),
        raw("Грубый персонал", rating=1),
        raw("Всё отлично", rating=5),
        raw("", rating=1),  # без текста — не читаем
        {"_diagnostic": True, "errorCode": "NO_RESULTS"},
    ])
    assert insight.checked == 4
    assert insight.negative == 3 and insight.unanswered_negative == 2
    assert insight.summary() == "не дозвониться (2), 2 негативных отзыва без ответа"


def test_by_place_groups_reviews():
    result = by_place([raw("Не дозвониться", place="a"), raw("Супер", rating=5, place="b"),
                       {"_diagnostic": True, "placeId": "c"}])
    assert set(result) == {"a", "b"}
    assert len(result["a"].pains) == 1 and result["b"].pains == []


def test_review_points():
    none = analyze([raw("Отлично", rating=5)])
    one = analyze([raw("Не дозвониться")])
    two = analyze([raw("Не дозвониться"), raw("В ватсапе не отвечают", rating=1)])
    assert review_points(none, RULES) == 0
    assert review_points(one, RULES) == 15 + 5  # боль + негатив без ответа
    assert review_points(two, RULES) == 25  # потолок


def test_rescore_makes_pain_the_difference():
    assert rescore(90, None, RULES) == 90  # отзывы не проверяли — балл как был
    calm = analyze([raw("Отлично", rating=5)])
    hurting = analyze([raw("Не дозвониться"), raw("Не смогла записаться")])
    assert rescore(100, calm, RULES) == 75
    assert rescore(80, hurting, RULES) == 85  # меньше отзывов, но с болью — горячее
    assert rescore(100, hurting, RULES) == 100


def test_real_actor_output_parses():
    insight = by_place(FIXTURE)
    place = next(iter(insight.values()))
    assert place.checked >= 10 and place.last_review.startswith("2026-")


@pytest.mark.parametrize("text, expected", [
    # формулировки из настоящих отзывов стоматологий Астаны
    ("Человек три раза обращалась по ватсапу, без толку", "messenger"),
    ("В целом отвечают, но бывает игнорят и не отвечают", "messenger"),
    ("После оплаты записаться по времени которое тебе удобно невозможно", "booking"),
    ("Нам сначала перенесли запись, а потом и вовсе отменили", "booking"),
    ("По приезду 2-3 клиента на одно и то же время", "booking"),
    ("Записала нас не к тому специалисту", "booking"),
    ("Зачем записывать по времени, если не могут принять?", "booking"),
    ("Приём начался с задержкой примерно на 25 минут", "waiting"),
    ("Сперва подождите минут 15, потом ещё", "waiting"),
    ("И всё равно приходится ждать", "waiting"),
    ("Администраторы сами не знают цен", "info"),
    ("Оператор не уведомила, что консультация платная", "info"),
])
def test_finds_pain_real_phrasings(text, expected):
    assert kind(text, rating=1) == expected


def test_not_responsible_is_not_messenger_pain():
    # «за работу не отвечают» — про ответственность, а не про связь
    assert kind("Больше ни ногой, за работу не отвечают, а цену берут с космоса", rating=1) is None


@pytest.mark.parametrize("text", [
    "Мне сказали, что стоимость будет примерно 25 тысяч",
    "Мне дозвонились сами и напомнили о приёме",
    "Мне отвечают в ватсапе за пять минут",
])
def test_ne_inside_word_is_not_negation(text):
    assert kind(text, rating=1) is None


def test_booking_praise_in_five_star_review_is_not_pain():
    insight = analyze([raw("Огромная благодарность за записи, переносы, всегда идут навстречу", rating=5)])
    assert insight.pains == []


def test_ignoring_criticism_is_not_messenger_pain():
    text = "Поднял оценку за адекватный ответ (обычно в 2гис игнорируют критику)."
    assert kind(text, rating=3) is None


def test_loyal_customer_is_not_messenger_pain():
    assert kind("Хорошая клиника, много раз обращался (удаление зубов, чистка)", rating=5) is None


def test_many_attempts_without_answer_is_messenger_pain():
    text = "Писал им много раз, звонил почти 15 раз, они так и не ответили и не отправили."
    assert kind(text, rating=1) == "messenger"


def test_unanswered_negative_reviews_are_quoted():
    insight = analyze([raw("Грубый администратор. Больше не придём.", rating=1),
                       raw("Плохо", rating=2, answer="Извините"), raw("Отлично", rating=5)])
    assert [p.quote for p in insight.unanswered] == ["Грубый администратор."]
