"""Залив: города, перевод запросов, WhatsApp по мобильным номерам, жалобы на английском и арабском."""

import pytest

from leadgen import region, segments
from leadgen.models import mobile_whatsapp
from leadgen.reviews import find_pain, parse_review
from leadgen.sources import instagram


@pytest.mark.parametrize("typed, city", [
    ("Дубай", "Dubai"), ("dubai", "Dubai"), ("  DUBAI ", "Dubai"), ("دبي", "Dubai"), ("Абу-Даби", "Abu Dhabi"),
    ("Доха", "Doha"), ("Катар", "Doha"), ("الدوحة", "Doha"), ("Маскат", "Muscat"), ("Манама", "Manama"),
    ("Шарджа", "Sharjah"),
])
def test_gulf_cities_resolve_to_english(typed, city):
    assert region.gulf_city(typed) == city
    assert region.search_city(typed) == city


def test_other_cities_untouched():
    assert region.gulf_city("Алматы") is None
    assert region.search_city(" Алматы ") == "Алматы"


def test_queries_translated_only_in_gulf():
    assert segments.queries("стоматология", "Алматы") == ["стоматология"]
    assert segments.queries("стоматология", "Дубай") == ["dental clinic"]
    assert segments.queries("dentist", "Dubai") == ["dentist"]  # английский — как ввели
    q = segments.queries("агентства", "Dubai")
    assert q == ["advertising agency", "marketing agency", "real estate agency", "travel agency"]
    assert segments.per_query("агентства", 100, "Dubai") == 25


def test_mixed_segment_filter_knows_translated_query():
    raw = {"name": "Sunny Print", "categoryPrimary": "Printing services", "searchQuery": "advertising agency"}
    assert not segments.allowed("агентства, бренды одежды и школы", raw)
    raw = {"name": "Bold Media", "categoryPrimary": "Advertising agencies", "searchQuery": "advertising agency"}
    assert segments.allowed("агентства, бренды одежды и школы", raw)


def test_digital_segment_accepts_english_and_arabic_rubrics():
    assert segments.allowed("digital-агентства и фрилансеры",
                            {"name": "Pixel Lab", "categoryPrimary": "Website development"})
    assert segments.allowed("digital-агентства и фрилансеры", {"name": "نجمة", "categoryPrimary": "خدمات تسويق"})
    assert not segments.allowed("digital-агентства и фрилансеры",
                                {"name": "Fast Print", "categoryPrimary": "Printing services"})


def test_instagram_queries_in_english_for_gulf():
    assert instagram.queries("Дубай")[0] == "media buyer Dubai"
    assert instagram.queries("Алматы")[0] == "таргетолог Алматы"


@pytest.mark.parametrize("phone, expected", [
    ("+971 55 566 0877", "https://wa.me/971555660877"),  # ОАЭ, мобильный
    ("+971 4 563 1200", None),  # ОАЭ, городской Дубая
    ("+974 3312 3456", "https://wa.me/97433123456"),  # Катар
    ("+974 4444 9328", None),  # Катар, городской
    ("+968 9123 4567", "https://wa.me/96891234567"),  # Оман
    ("+973 3611 0567", "https://wa.me/97336110567"),  # Бахрейн
    ("+973 1711 0567", None),
    ("00971501234567", "https://wa.me/971501234567"),
    ("+7 701 123 45 67", "https://wa.me/77011234567"),  # Казахстан по-прежнему
    ("+7 981 336-36-58", "https://wa.me/79813363658"),  # Россия, мобильный
    ("8 (916) 123-45-67", "https://wa.me/79161234567"),
    ("+7 495 320-47-54", None),  # Москва, городской
    ("+7 812 614-80-91", None),  # Петербург, городской
])
def test_gulf_mobile_numbers_get_whatsapp(phone, expected):
    assert mobile_whatsapp(phone) == expected


def test_lead_language():
    assert region.message_langs({"twogis_url": "https://2gis.ae/dubai/firm/1", "city": "Dubai"}) == ("en", "ar", "ru")
    assert region.message_langs({"twogis_url": "", "city": "الدوحة"}) == ("en", "ar", "ru")
    assert region.message_langs({"twogis_url": "https://2gis.kz/almaty/firm/1", "city": "Алматы"}) == ("ru",)
    assert region.pick_lang({"city": "Dubai"}, "ar") == "ar"
    assert region.pick_lang({"city": "Dubai"}, "kk") == "en"
    assert region.pick_lang({"city": "Dubai"}, "ru") == "ru"  # русскоязычным владельцам в Дубае
    assert region.pick_lang({"city": "Алматы"}, "ar") == "ru"


def kind(text, rating=2):
    pain = find_pain(parse_review({"text": text, "rating": rating}))
    return pain.kind if pain else None


@pytest.mark.parametrize("text, expected", [
    ("Impossible to reach them by phone, called 5 times", "unreachable"),
    ("Nobody answers the phone during working hours", "unreachable"),
    ("They don't pick up the phone at all", "unreachable"),
    ("Promised to call me back and never did", "unreachable"),
    ("Sent a WhatsApp message two days ago, still no reply", "messenger"),
    ("I messaged them on Instagram and never heard back", "messenger"),
    ("Couldn't book an appointment online, the system is broken", "booking"),
    ("They cancelled my appointment without telling me", "booking"),
    ("Waited over an hour even though I had a booking", "waiting"),
    ("The prices on the listing are outdated", "info"),
    ("Arrived at 9pm and it was closed although the hours say open", "info"),
    ("Great doctor, friendly staff, highly recommend", None),
    ("محد يرد على التلفون أبداً", "unreachable"),
    ("لا يردون على الهاتف طول اليوم", "unreachable"),
    ("أرسلت رسالة واتساب ولا رد", "messenger"),
    ("ما قدرت أحجز موعد أونلاين", "booking"),
    ("تم إلغاء الحجز بدون ما يبلغوني", "booking"),
    ("انتظرت ساعة كاملة رغم الموعد", "waiting"),
    ("الأسعار غير محدثة في الخريطة", "info"),
    ("خدمة ممتازة وطاقم رائع", None),
])
def test_english_and_arabic_pain(text, expected):
    assert kind(text) == expected


def test_arabic_quote_is_original_sentence():
    pain = find_pain(parse_review({"text": "المكان جميل. لكن محدّ يردّ على التلفون! للأسف", "rating": 2}))
    assert pain.kind == "unreachable" and pain.quote == "لكن محدّ يردّ على التلفون!"


# --- сообщения и разбор на английском и арабском ---

import re as _re  # noqa: E402
import sqlite3  # noqa: E402

from leadgen import outreach, pitch  # noqa: E402
from leadgen.services import SERVICES  # noqa: E402
from tests.test_web import make_client, register, search  # noqa: E402
from web import report  # noqa: E402

CYRILLIC = _re.compile(r"[А-Яа-яЁё]")


def gulf_lead(**kw):
    base = {"name": "Kandinsky, clinic", "service": "site", "reason": "Вместо сайта Instagram", "pain_quotes": [],
            "status": "new", "followups": 0, "city": "Dubai", "twogis_url": "https://2gis.ae/dubai/firm/1"}
    return {**base, **kw}


@pytest.mark.parametrize("reason, en, ar", [
    ("Нет сайта", "You don't have your own website yet", "ليس لديكم موقع إلكتروني خاص بعد"),
    ("Вместо сайта Instagram", "You use Instagram instead of a website", "تستخدمون Instagram بدلاً من موقع إلكتروني"),
    ("Плохой сайт: сайт не открывается, нет HTTPS", "Your website has issues: the website doesn't open, no HTTPS",
     "في موقعكم مشاكل: الموقع لا يفتح، لا يوجد HTTPS"),
    ("Платят за рекламу в 2ГИС: «20% off». Видео-каналов нет — креативов для таргета, скорее всего, тоже",
     "You advertise on 2GIS: «20% off»", "تعلنون على 2GIS: «20% off»"),
    ("Клиенты пишут: не дозвониться (2), сложно записаться",
     "Customers mention in reviews: hard to reach by phone (2), hard to book an appointment",
     "يذكر العملاء في التقييمات: صعوبة الوصول إليكم بالهاتف (2)، صعوبة حجز موعد"),
    ("3 негативных отзыва без ответа владельца, рейтинг 4,1", "3 negative reviews without a reply, rating 4.1",
     "3 تقييمات سلبية بدون رد، التقييم 4.1"),
    ("Что-то совсем новое", "", ""),  # неизвестную причину не показываем по-русски
])
def test_owner_reason_translated(reason, en, ar):
    assert outreach.owner_reason(gulf_lead(reason=reason), "en") == en
    assert outreach.owner_reason(gulf_lead(reason=reason), "ar") == ar


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("service", list(SERVICES))
def test_every_service_has_gulf_drafts_without_russian(service, lang):
    ld = gulf_lead(service=service, reason="Клиенты пишут: не дозвониться (2)",
                   pain_quotes=[{"quote": "Nobody answers the phone"}])
    first = outreach.first_message(ld, "Alpha Studio", lang)
    assert first.startswith("Hello Kandinsky! This is Alpha Studio." if lang == "en" else "مرحباً Kandinsky! معكم")
    assert not CYRILLIC.search(first) and len(first) < 700
    for n in (0, 1):
        assert not CYRILLIC.search(outreach.followup_message({**ld, "followups": n}, "Alpha Studio", lang))


def test_drafts_pick_language_by_region():
    d = outreach.drafts(gulf_lead(), "Alpha")
    assert d["lang"] == "en" and d["langs"] == ["en", "ar", "ru"] and d["first"].startswith("Hello")
    assert outreach.drafts(gulf_lead(), "Alpha", "ar")["first"].startswith("مرحباً")
    kz = gulf_lead(city="Алматы", twogis_url="https://2gis.kz/almaty/firm/1")
    assert outreach.drafts(kz, "Альфа", "ar")["first"].startswith("Здравствуйте")


MARKET = {"places": 12, "with_site": 7, "with_instagram": 9, "with_booking": 2, "with_video": 1, "with_whatsapp": 8,
          "avg_rating": 4.6, "median_reviews": 30,
          "leaders": [{"name": "Smile Dubai", "rating": 4.9, "reviews": 210, "site": True, "instagram": True}]}


def test_pitch_template_in_english_and_arabic():
    ld = gulf_lead(rating=4.2, reviews=12)
    en = pitch.template_message(ld, "Alpha", "https://x/r/tok", MARKET, "en")
    assert "own website — 7 of 12" in en and "https://x/r/tok" in en and not CYRILLIC.search(en)
    ar = pitch.template_message(ld, "Alpha", "https://x/r/tok?lang=ar", MARKET, "ar")
    assert "7 من 12" in ar and "أعددنا لكم تحليلاً قصيراً" in ar and not CYRILLIC.search(ar)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_report_page_localized(lang):
    ld = gulf_lead(rating=4.2, reviews=12, pain="не дозвониться (2)", category="Dental centers",
                   pain_quotes=[{"quote": "Nobody answers", "rating": 2, "date": "2026-11-02", "url": "https://2gis.ae/x"}])
    html = report.render(ld, "Alpha", MARKET, "tok", lang)
    body = _re.sub(r"<[^>]+>", " ", html.split("<body", 1)[1])
    assert not CYRILLIC.search(body)
    if lang == "ar":
        assert '<html lang="ar" dir="rtl">' in html and "أرغب في المناقشة" in html and "2 نوفمبر 2026" in html
    else:
        assert '<html lang="en">' in html and "I&#x27;d like to discuss" in html and "hard to reach by phone" in html


def make_gulf(tmp_path, c):
    search(c, city="Дубай")
    db = sqlite3.connect(tmp_path / "t.db")
    db.execute("UPDATE leads SET twogis_url = 'https://2gis.ae/dubai/firm/1', city = 'Dubai'")
    db.commit()
    city = db.execute("SELECT city FROM searches").fetchone()[0]
    db.close()
    return city, c.get("/api/leads").json()["leads"][0]


def test_gulf_lead_api_flow(tmp_path):
    c = make_client(tmp_path)
    register(c)
    city, ld = make_gulf(tmp_path, c)
    assert city == "Dubai"  # «Дубай» сохраняем так, как его поймёт 2ГИС
    d = c.get(f"/api/leads/{ld['id']}/draft").json()
    assert d["lang"] == "en" and d["langs"] == ["en", "ar", "ru"] and d["first"].startswith("Hello")
    assert c.get(f"/api/leads/{ld['id']}/draft", params={"lang": "ar"}).json()["first"].startswith("مرحباً")

    res = c.post(f"/api/leads/{ld['id']}/pitch", json={"lang": "ar"}).json()
    assert res["lang"] == "ar" and res["report_url"].endswith("?lang=ar") and res["report_url"] in res["text"]
    token = res["report_url"].split("/r/")[1].split("?")[0]
    assert 'dir="rtl"' in c.get(f"/r/{token}", params={"lang": "ar"}).text
    assert '<html lang="en">' in c.get(f"/r/{token}").text
    en = c.post(f"/api/leads/{ld['id']}/pitch", json={}).json()  # без языка — английский, не русский
    assert en["lang"] == "en" and en["text"].startswith("Hello") and "?lang" not in en["report_url"]
    ru = c.post(f"/api/leads/{ld['id']}/pitch", json={"lang": "ru"}).json()
    assert ru["text"].startswith("Здравствуйте") and ru["report_url"].endswith("?lang=ru")
    assert '<html lang="ru">' in c.get(f"/r/{token}", params={"lang": "ru"}).text


def test_kazakh_lead_unchanged_by_gulf_langs(tmp_path):
    c = make_client(tmp_path)
    register(c)
    search(c)
    ld = c.get("/api/leads").json()["leads"][0]
    d = c.get(f"/api/leads/{ld['id']}/draft", params={"lang": "en"}).json()
    assert d["lang"] == "ru" and d["langs"] == ["ru"] and d["first"].startswith("Здравствуйте")
    res = c.post(f"/api/leads/{ld['id']}/pitch", json={"lang": "ar"}).json()
    assert res["text"].startswith("Здравствуйте") and '<html lang="ru">' in c.get(
        "/r/" + res["report_url"].split("/r/")[1]).text


def test_apify_places_sends_english_queries_for_gulf():
    from web.pipeline import ApifyPlaces

    class Actor:
        def start(self, run_input, max_items, max_usd):
            self.input = run_input
            return "run"

    src = ApifyPlaces.__new__(ApifyPlaces)
    src.actor, src.price = Actor(), 0.5
    src.start("Dubai", "бренды одежды", 100)
    assert src.actor.input["searchQueries"] == ["clothing brand", "fashion showroom", "fashion designer",
                                                "clothing store"]
    assert src.actor.input["maxItemsPerQuery"] == 25


def test_russian_quotes_skipped_in_english_and_arabic():
    quotes = [{"quote": "Невозможно дозвониться"}, {"quote": "Nobody answers the phone, tried all day"}]
    ld = gulf_lead(service="chatbot", pain_quotes=quotes)
    assert "Nobody answers the phone" in outreach.first_message(ld, "A", "en")
    assert "«Невозможно дозвониться»" in outreach.first_message(ld, "A", "ru")
    only_ru = gulf_lead(service="chatbot", pain_quotes=quotes[:1])
    text = outreach.first_message(only_ru, "A", "en")
    assert not CYRILLIC.search(text) and "hard to reach you" in text


def test_russia_lead():
    assert region.is_russia_lead({"twogis_url": "https://2gis.ru/moscow/firm/1", "city": ""})
    assert region.is_russia_lead({"city": "Санкт-Петербург"})
    assert not region.is_russia_lead({"twogis_url": "https://2gis.kz/almaty/firm/1", "city": "Алматы"})
    assert region.message_langs({"city": "Москва"}) == ("ru",)
    assert segments.queries("стоматология", "Москва") == ["стоматология"]
