"""Услуги агентства: кому что нужно и почему."""

from collections import Counter

from leadgen.config import load_rules
from leadgen.reviews import analyze
from leadgen.services import SERVICES, evaluate, is_chain, review_candidates
from tests.factories import lead

RULES = load_rules("rules.yaml")


def raw(text, rating=2, answer=None):
    return {"placeId": "1", "text": text, "rating": rating, "officialAnswerText": answer,
            "dateCreated": "2026-11-20T10:00:00+05:00", "reviewUrl": "https://2gis.kz/almaty/firm/1/tab/reviews"}


BUSY = dict(reviews=250, rating=4.8, whatsapp="https://wa.me/77010000000", urls=["https://clinic.kz"])


def test_five_services():
    assert list(SERVICES) == ["site", "chatbot", "booking", "reputation", "smm", "aivideo", "aiads", "leadparser",
                              "launch"]
    assert SERVICES["chatbot"].sell == "чат-бота для WhatsApp"


def test_chatbot_lead_even_with_good_site():
    insight = analyze([raw("Не дозвониться никак"), raw("В ватсапе не отвечают уже неделю", rating=1)])
    v = evaluate("chatbot", lead(**BUSY), insight, RULES)
    assert v.reason == "Клиенты пишут: не дозвониться, не отвечают в WhatsApp и соцсетях"
    assert v.score == 100  # 50 отзывы + 15 рейтинг + 15 WhatsApp + 25 боль = 105 → потолок
    assert v.quotes[0]["kind"] in ("unreachable", "messenger")


def test_chatbot_needs_contact_pain():
    insight = analyze([raw("Не смогла записаться на удобное время")])
    assert evaluate("chatbot", lead(**BUSY), insight, RULES) is None
    assert evaluate("chatbot", lead(**BUSY), None, RULES) is None  # отзывы не прочитаны — не гадаем


def test_booking_quotes_put_booking_first():
    insight = analyze([raw("Не дозвониться"), raw("Записали не на то время"), raw("Прождали час в коридоре")])
    v = evaluate("booking", lead(**BUSY), insight, RULES)
    assert v.reason == "Клиенты пишут: сложно записаться, долгое ожидание"
    assert [q["kind"] for q in v.quotes][:2] == ["booking", "waiting"]


def test_reputation_unanswered_and_low_rating():
    insight = analyze([raw("Грубо", rating=1), raw("Плохо", rating=2), raw("Ужас", rating=1),
                       raw("Не очень", rating=2, answer="Извините")])
    v = evaluate("reputation", lead(reviews=40, rating=3.9), insight, RULES)
    assert v.reason == "3 негативных отзыва без ответа владельца, рейтинг 3,9"
    assert v.score == 25 + 25  # 40 отзывов + потолок доказательств (20 + 10 → 25)


def test_reputation_skips_calm_business():
    insight = analyze([raw("Отлично", rating=5)])
    assert evaluate("reputation", lead(reviews=40, rating=4.8), insight, RULES) is None


def test_smm_when_no_instagram():
    v = evaluate("smm", lead(reviews=60, rating=4.6, whatsapp="https://wa.me/77010000000"), None, RULES)
    assert v.reason == "Нет Instagram в карточке 2ГИС" and v.score == 40 + 15 + 15 + 20
    other = evaluate("smm", lead(socials={"vkontakte": "https://vk.com/x"}), None, RULES)
    assert other.reason == "Нет Instagram в карточке 2ГИС, есть только vkontakte"
    assert evaluate("smm", lead(instagram="https://instagram.com/x"), None, RULES) is None


def test_aivideo_when_no_video_channel():
    insta = evaluate("aivideo", lead(reviews=60, rating=4.6, instagram="https://instagram.com/x"), None, RULES)
    assert insta.reason.startswith("Ведут Instagram, но нет TikTok и YouTube")
    assert insta.score == round((40 + 15) * 0.75) + 25
    bare = evaluate("aivideo", lead(reviews=60, rating=4.6), None, RULES)
    assert bare.reason.startswith("Нет видео-каналов") and bare.score < insta.score
    assert evaluate("aivideo", lead(socials={"tiktok": "https://tiktok.com/@x"}), None, RULES) is None
    assert evaluate("aivideo", lead(socials={"youtube": "https://youtube.com/@x"}), None, RULES) is None
    assert evaluate("aivideo", lead(urls=["https://www.youtube.com/@clinic"]), None, RULES) is None


def test_aiads_needs_paid_ads_in_2gis():
    assert evaluate("aiads", lead(reviews=60, rating=4.6), None, RULES) is None
    promo = "  Горящие туры!\n 9 лет на рынке "
    no_video = evaluate("aiads", lead(reviews=60, rating=4.6, advertised=True, promo=promo), None, RULES)
    assert no_video.reason == ("Платят за рекламу в 2ГИС: «Горящие туры! 9 лет на рынке». "
                               "Видео-каналов нет — креативов для таргета, скорее всего, тоже")
    assert no_video.score == round((40 + 15) * 0.75) + 15 + 15  # «Горящие туры» — без конкретного предложения
    offer = evaluate("aiads", lead(reviews=60, rating=4.6, advertised=True, promo="Скидка 20%"), None, RULES)
    assert offer.score == no_video.score + 10
    with_video = evaluate("aiads", lead(reviews=60, rating=4.6, advertised=True,
                                        socials={"youtube": "https://youtube.com/@x"}), None, RULES)
    assert with_video.reason == "Платят за рекламу в 2ГИС" and with_video.score == no_video.score - 15


def test_ad_fields_from_2gis_card():
    from leadgen.models import normalize
    card = normalize({"placeId": "1", "name": "Тур", "isAdvertised": True, "promoText": "Горящие туры"})
    assert card.advertised and card.promo == "Горящие туры"
    assert not normalize({"placeId": "2", "name": "Тур", "isAdvertised": "false"}).advertised


def test_leadparser_targets_hungry_digital_agencies():
    from datetime import date
    today = date(2026, 12, 3)
    wa = "https://wa.me/77010000000"
    hungry = evaluate("leadparser", lead(name="Offer Media, SMM агентство", category="Реклама в интернете",
                                         reviews=1, whatsapp=wa, advertised=True, created="2025-09-01"),
                      None, RULES, today)
    assert hungry.reason == ("Мало отзывов в 2ГИС (1) — клиентов пока немного; платят за рекламу в 2ГИС — ищут "
                             "клиентов; в 2ГИС с 2025 года — молодая компания")
    assert hungry.score == 40 + 15 + 20 + 15 + 10
    busy = evaluate("leadparser", lead(name="MOTIVE.kz", category="Разработка и продвижение сайтов", reviews=897),
                    None, RULES, today)
    assert busy.reason == "Продают услуги бизнесу" and busy.score == 40
    assert busy.score < hungry.score
    for name, category in (("Этажи", "Агентства недвижимости"), ("Fun&Sun, туристическое агентство", "Турагентства"),
                           ("OK print", "Полиграфия"), ("Клиника", "Стоматология")):
        assert evaluate("leadparser", lead(name=name, category=category), None, RULES, today) is None


def test_chain_and_review_candidates():
    big = lead(place_id="a", org_id="o", branches=40)
    assert is_chain(big, Counter(), RULES)
    leads = [lead(place_id=str(i), reviews=i * 10) for i in range(5)] + [lead(place_id="x", reviews=99, twogis_url="")]
    assert [x.place_id for x in review_candidates(leads, RULES)] == ["4", "3", "2", "1"]


def test_reputation_quotes_unanswered_reviews():
    insight = analyze([raw("Хамят на ресепшене. Не рекомендую.", rating=1)])
    v = evaluate("reputation", lead(reviews=40, rating=4.7), insight, RULES)
    assert v.quotes[0]["quote"] == "Хамят на ресепшене." and v.quotes[0]["kind"] == "unanswered"
