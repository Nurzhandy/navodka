"""Черновики сообщений владельцу бизнеса: первое и повторные.

Текст строится из того, что Наводка уже знает о лиде: услуга агентства, причина, цитата из отзыва,
рекламный текст в 2ГИС. Повод — проблема самого бизнеса, а не «нам нужен клиент».
Ничего не обещаем от имени агентства (сроки, цены): это агентство допишет само, черновик редактируется.
"""

from __future__ import annotations

import re
from typing import Any

from leadgen import i18n, region

FOLLOWUPS_MAX = 2  # после стольких повторных напоминания прекращаются


def _short_name(name: str) -> str:
    """«Astra Dent, стоматологическая клиника» → «Astra Dent»."""
    return (name or "").split(",")[0].strip() or "добрый день"


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text else text


_CYRILLIC = re.compile(r"[А-Яа-яЁё]")


def _quote(lead: dict[str, Any], lang: str = "ru") -> str:
    """Самая короткая цитата клиента — её легче прочитать в мессенджере.

    В английском и арабском сообщении русскую цитату не вставляем: владелец её может не прочитать.
    """
    quotes = [q.get("quote", "").strip() for q in lead.get("pain_quotes") or [] if q.get("quote")]
    if lang in region.LANGS:
        quotes = [q for q in quotes if not _CYRILLIC.search(q)]
    if not quotes:
        return ""
    best = min(quotes, key=len)
    return best if len(best) <= 140 else best[:137].rstrip() + "…"


def _promo(reason: str) -> str:
    m = re.search(r"«(.+?)»", reason or "")
    return m.group(1) if m else ""


def _hello(lead: dict[str, Any], agency: str) -> str:
    who = f"Это {agency}." if agency else ""
    return f"Здравствуйте, {_short_name(lead.get('name', ''))}! {who}".strip()


def owner_reason(lead: dict[str, Any], lang: str = "ru") -> str:
    """Причина отбора так, чтобы её можно было показать самому владельцу: без «плохой сайт» и внутренних меток."""
    reason = (lead.get("reason") or "").strip().rstrip(".")
    if lang in region.LANGS:
        if _is_expert(lead):
            return ""  # причину эксперта не переводим — сообщение обходится без неё
        return i18n.owner_reason(reason, lang, instagram_profile=str(lead.get("place_id") or "").startswith("ig:"))
    if _is_expert(lead):  # эксперт из Instagram: главное наблюдение — до «;», дальше подписчики
        return reason.split(";")[0].strip()
    if str(lead.get("place_id") or "").startswith("ig:") or reason.startswith("Фрилансер в Instagram"):
        return "Нашли ваш профиль в Instagram"
    if reason.startswith("Плохой сайт:"):
        return "На сайте есть проблемы: " + reason.split(":", 1)[1].strip()
    if reason.startswith("Вместо сайта"):
        return reason + " — своего сайта пока нет"
    if reason == "Нет сайта":
        return "Своего сайта пока нет"
    if reason.startswith("Платят за рекламу в 2ГИС"):
        return reason.replace("Платят за рекламу в 2ГИС", "Вы даёте рекламу в 2ГИС", 1).split(". Видео-каналов нет")[0]
    return reason


def _site_observation(reason: str) -> str:
    """Причина отбора на языке владельца: без «плохой сайт», вежливо и по делу."""
    if not reason:
        return ""
    if reason.startswith("Плохой сайт:"):
        return f"Заметили по вашему сайту: {reason.split(':', 1)[1].strip()}."
    if reason.startswith("Вместо сайта"):
        return f"Заметили, что {_lower_first(reason)} у вас."
    if reason == "Нет сайта":
        return "Заметили, что у вас пока нет сайта."
    return f"Посмотрели вашу карточку в 2ГИС: {_lower_first(reason)}."


def first_message(lead: dict[str, Any], agency: str, lang: str = "ru") -> str:
    if _is_expert(lead):
        return _first_expert(lead, agency, lang)
    if lang in region.LANGS:
        return _first_gulf(lead, agency, lang)
    service = lead.get("service") or "site"
    reason = (lead.get("reason") or "").strip().rstrip(".")
    quote = _quote(lead)
    hello = _hello(lead, agency)
    said = f" В отзывах 2ГИС клиенты пишут: «{quote}»." if quote else ""

    if service == "chatbot":
        body = (f"{said.strip() or 'Заметили, что до вас бывает сложно дозвониться.'} Можем подключить чат-бота "
                "в WhatsApp: он отвечает клиентам сразу, даже ночью, и записывает их. "
                "Рассказать, как это работает у похожих бизнесов?")
    elif service == "booking":
        body = (f"{said.strip() or 'Заметили, что клиентам непросто записаться.'} Можем сделать онлайн-запись: "
                "клиент сам выбирает время, без звонков и ожидания. Показать, как это выглядит?")
    elif service == "reputation":
        body = (f"Посмотрели ваши отзывы в 2ГИС: {_lower_first(reason)}.{said} Помогаем отвечать на отзывы "
                "и поднимать рейтинг. Можем бесплатно прислать короткий разбор ваших отзывов?")
    elif service == "smm":
        body = ("Не нашли ваш Instagram в карточке 2ГИС, а клиенты часто ищут его перед визитом. "
                "Ведём Instagram для бизнеса: контент, Reels, ответы в директ. Интересно обсудить?")
    elif service == "aivideo":
        body = ("Видим, что у вас есть Instagram, но нет TikTok и YouTube. Делаем короткие видео для Reels "
                "и TikTok с помощью ИИ — быстро и без съёмочной группы. Прислать пример для вашей ниши?")
    elif service == "aiads":
        promo = _promo(reason)
        seen = f"Видели вашу рекламу в 2ГИС: «{promo}»." if promo else "Видели, что вы даёте рекламу в 2ГИС."
        body = (f"{seen} Можем сделать к ней видео-креативы для таргета в Instagram и TikTok. "
                "Прислать пример?")
    elif service == "leadparser":
        body = ("Помогаем агентствам и фрилансерам находить клиентов: сервис сам находит бизнесы, которым "
                "нужны ваши услуги, и показывает причину и WhatsApp. Хотите попробовать бесплатно?")
    else:  # site
        body = (f"{_site_observation(reason)}{said} Делаем сайты, через которые клиенты сами записываются "
                "и сразу пишут в WhatsApp. Показать пару примеров?").strip()
    return f"{hello}\n\n{body}"


def followup_message(lead: dict[str, Any], agency: str, lang: str = "ru") -> str:
    """Повторное сообщение: первое — мягкое напоминание, второе — последнее, с простым «нет»."""
    if lang in region.LANGS:
        return _followup_gulf(lead, agency, lang)
    name = _short_name(lead.get("name", ""))
    if lead.get("report_views") and not lead.get("interest_at"):
        sign = f" Это {agency}." if agency else ""
        return (f"Здравствуйте, {name}!{sign} Видели, что вы открыли наш разбор. Остались вопросы? "
                "Можем коротко созвониться и показать, что сделали бы первым делом.")
    if (lead.get("followups") or 0) >= 1:
        return (f"Здравствуйте, {name}! Последний раз напомню о себе. Если тема сейчас неактуальна — просто "
                "ответьте «нет», и больше не побеспокоим. Если интересно — пришлю пример за пять минут.")
    sign = f" Это снова {agency}." if agency else ""
    return (f"Здравствуйте, {name}!{sign} Писали вам пару дней назад. Если сейчас неудобно — подскажите, "
            "кому лучше написать или когда вернуться к разговору?")


def drafts(lead: dict[str, Any], agency: str, lang: str | None = None) -> dict[str, Any]:
    """Черновики на языке бизнеса: в заливе — английский (или арабский по выбору), иначе русский."""
    contacted = lead.get("status") == "contacted"
    lang = region.pick_lang(lead, lang)
    return {
        "lang": lang,
        "langs": list(region.message_langs(lead)),
        "first": first_message(lead, agency, lang),
        "followup": followup_message(lead, agency, lang),
        "suggest": "followup" if contacted else "first",
        "followups": lead.get("followups") or 0,
        "followups_max": FOLLOWUPS_MAX,
    }


# --- залив: английский и арабский ---

_GULF_BODIES: dict[str, tuple[str, str]] = {
    # услуга → (английский, арабский); {seen} — наблюдение или цитата
    "chatbot": (
        "{seen} We can set up a WhatsApp chatbot that replies to customers instantly, even at night, "
        "and books them in. Would you like to see how it works for similar businesses?",
        "{seen} يمكننا إعداد روبوت دردشة على واتساب يرد على العملاء فوراً حتى في الليل ويحجز لهم المواعيد. "
        "هل تودون أن نريكم كيف يعمل لدى أنشطة مشابهة؟",
    ),
    "booking": (
        "{seen} We can add online booking: customers pick a time themselves, no calls and no waiting. "
        "Shall we show you what it looks like?",
        "{seen} يمكننا إضافة الحجز الإلكتروني: يختار العميل الوقت بنفسه بدون اتصالات أو انتظار. "
        "هل نريكم كيف يبدو؟",
    ),
    "reputation": (
        "{seen} We help businesses reply to reviews and grow their rating. "
        "Can we send you a short free review of your feedback?",
        "{seen} نساعد الأنشطة التجارية على الرد على التقييمات ورفع التقييم العام. "
        "هل نرسل لكم تحليلاً مجانياً قصيراً لتقييماتكم؟",
    ),
    "smm": (
        "We couldn't find your Instagram on your 2GIS listing, and customers often look for it before visiting. "
        "We manage Instagram for businesses: content, Reels and replies in DMs. Interested in a quick chat?",
        "لم نجد حسابكم على إنستغرام في صفحتكم على 2GIS، والعملاء غالباً يبحثون عنه قبل الزيارة. "
        "ندير حسابات إنستغرام للأنشطة التجارية: محتوى وريلز وردود على الرسائل. هل يهمكم الحديث؟",
    ),
    "aivideo": (
        "We see you have Instagram but no TikTok or YouTube. We make short AI videos for Reels and TikTok, "
        "fast and without a film crew. Shall we send an example for your niche?",
        "نرى أن لديكم إنستغرام لكن لا يوجد تيك توك أو يوتيوب. نصنع فيديوهات قصيرة بالذكاء الاصطناعي لريلز "
        "وتيك توك بسرعة وبدون فريق تصوير. هل نرسل لكم مثالاً في مجالكم؟",
    ),
    "aiads": (
        "{seen} We can make video ads for it for Instagram and TikTok targeting. Shall we send an example?",
        "{seen} يمكننا صنع إعلانات فيديو لها للاستهداف على إنستغرام وتيك توك. هل نرسل لكم مثالاً؟",
    ),
    "leadparser": (
        "We help agencies and freelancers find clients: the service finds businesses that need your services "
        "and shows the reason and their WhatsApp. Want to try it for free?",
        "نساعد الوكالات والمستقلين على إيجاد عملاء: الخدمة تجد الأنشطة التي تحتاج خدماتكم وتعرض السبب "
        "ورقم واتساب. هل تودون تجربتها مجاناً؟",
    ),
    "site": (
        "{seen} We build websites where customers book and message you on WhatsApp right away. "
        "Shall we show you a couple of examples?",
        "{seen} نصمم مواقع يحجز فيها العملاء ويراسلونكم على واتساب مباشرة. هل نريكم بعض الأمثلة؟",
    ),
}

# наблюдение, если цитаты нет: (английский, арабский)
_GULF_FALLBACK: dict[str, tuple[str, str]] = {
    "chatbot": ("We noticed customers sometimes find it hard to reach you.",
                "لاحظنا أن العملاء يجدون أحياناً صعوبة في الوصول إليكم."),
    "booking": ("We noticed it's not easy for customers to book with you.",
                "لاحظنا أن الحجز لديكم ليس سهلاً على العملاء."),
    "aiads": ("We saw that you advertise on 2GIS.", "رأينا أنكم تعلنون على 2GIS."),
}


def _gulf_hello(lead: dict[str, Any], agency: str, lang: str) -> str:
    name = (lead.get("name") or "").split(",")[0].strip()
    if lang == "ar":
        who = f" معكم {agency}." if agency else ""
        return (f"مرحباً {name}!" if name else "مرحباً!") + who
    who = f" This is {agency}." if agency else ""
    return (f"Hello {name}!" if name else "Hello!") + who


def _first_gulf(lead: dict[str, Any], agency: str, lang: str) -> str:
    i = 1 if lang == "ar" else 0
    service = lead.get("service") or "site"
    quote = _quote(lead, lang)
    said = (f"يكتب العملاء في تقييمات 2GIS: «{quote}»." if lang == "ar"
            else f"Customers write in 2GIS reviews: “{quote}”.") if quote else ""
    reason = owner_reason(lead, lang)
    if service == "aiads":
        promo = _promo(lead.get("reason") or "")
        seen = ((f"رأينا إعلانكم على 2GIS: «{promo}»." if lang == "ar" else f"We saw your ad on 2GIS: “{promo}”.")
                if promo else _GULF_FALLBACK["aiads"][i])
    elif service in ("chatbot", "booking"):
        seen = said or _GULF_FALLBACK[service][i]
    elif service == "reputation":
        look = (f"اطلعنا على تقييماتكم في 2GIS: {reason}." if lang == "ar"
                else f"We looked at your 2GIS reviews: {reason[:1].lower() + reason[1:]}.") if reason else ""
        seen = " ".join(p for p in (look, said) if p)
    else:  # site и остальные
        noticed = (f"لاحظنا: {reason}." if lang == "ar" else f"We noticed: {reason[:1].lower() + reason[1:]}.") \
            if reason else ""
        seen = " ".join(p for p in (noticed, said) if p)
    body = _GULF_BODIES.get(service, _GULF_BODIES["site"])[i].format(seen=seen).strip()
    return f"{_gulf_hello(lead, agency, lang)}\n\n{body}"


def _followup_gulf(lead: dict[str, Any], agency: str, lang: str) -> str:
    name = (lead.get("name") or "").split(",")[0].strip()
    ar = lang == "ar"
    hello = (f"مرحباً {name}!" if name else "مرحباً!") if ar else (f"Hello {name}!" if name else "Hello!")
    if lead.get("report_views") and not lead.get("interest_at"):
        if ar:
            return (f"{hello} رأينا أنكم فتحتم التحليل الذي أعددناه. هل لديكم أسئلة؟ "
                    "يمكننا ترتيب مكالمة قصيرة لنريكم ما سنبدأ به أولاً.")
        return (f"{hello} We saw you opened the review we prepared. Any questions? "
                "We could have a quick call and show what we'd start with.")
    if (lead.get("followups") or 0) >= 1:
        if ar:
            return (f"{hello} هذا آخر تذكير منا. إذا لم يكن الموضوع مناسباً الآن، فقط ردوا بـ«لا» ولن نزعجكم. "
                    "وإذا كان يهمكم، نرسل مثالاً خلال خمس دقائق.")
        return (f"{hello} Just a last reminder from us. If this isn't relevant right now, simply reply “no” "
                "and we won't bother you again. If you're interested, we'll send an example in five minutes.")
    if ar:
        sign = f" معكم {agency} مرة أخرى." if agency else ""
        return (f"{hello}{sign} راسلناكم قبل يومين. إذا كان الوقت غير مناسب، هل تخبروننا لمن نكتب "
                "أو متى نعود للحديث؟")
    sign = f" It's {agency} again." if agency else ""
    return (f"{hello}{sign} We wrote to you a couple of days ago. If now isn't a good time, could you tell us "
            "who to contact or when to follow up?")


# --- эксперты из Instagram: нутрициологи, тренеры, преподаватели музыки ---

def _is_expert(lead: dict[str, Any]) -> bool:
    """Эксперт из Instagram (не фрилансер под «парсер клиентов»): своей карточки в 2ГИС у него нет."""
    if not str(lead.get("place_id") or "").startswith("ig:") or (lead.get("service") or "site") == "leadparser":
        return False
    return not str(lead.get("reason") or "").startswith("Фрилансер в Instagram")


# услуга → (русский, английский, арабский); {seen} — что заметили в профиле
_EXPERT_BODIES: dict[str, tuple[str, str, str]] = {
    "launch": (
        "{seen} Помогаем экспертам упаковать знания в онлайн-продукт — курс, марафон или наставничество — "
        "и продать его своей аудитории: от идеи и прогрева до вебинара и оплат. "
        "Можем коротко прикинуть, какой продукт подойдёт именно вам?",
        "{seen} We help experts turn their knowledge into an online product — a course, a challenge or mentoring — "
        "and sell it to their audience, from the idea and warm-up to the webinar and payments. "
        "Shall we quickly figure out which product would suit you?",
        "{seen} نساعد الخبراء على تحويل معرفتهم إلى منتج رقمي — دورة أو تحدٍّ أو إرشاد — وبيعه لجمهورهم، "
        "من الفكرة والتهيئة حتى الندوة والمدفوعات. هل نفكر معاً باختصار في المنتج المناسب لكم؟",
    ),
    "site": (
        "{seen} Делаем сайты для экспертов: программа, отзывы учеников, запись и оплата, кнопка WhatsApp. "
        "Показать пару примеров?",
        "We build websites for experts: your program, student reviews, booking and payment, a WhatsApp button. "
        "Shall we show you a couple of examples?",
        "نصمم مواقع للخبراء: برنامجكم وآراء المتدربين والحجز والدفع وزر واتساب. هل نريكم بعض الأمثلة؟",
    ),
    "chatbot": (
        "Видим, что заявки вы принимаете в директ и WhatsApp вручную. Можем подключить чат-бота: он сразу "
        "отвечает, рассказывает о занятиях и записывает — даже ночью. Рассказать, как это работает у других экспертов?",
        "We see you take requests in DMs and WhatsApp manually. We can set up a chatbot that replies instantly, "
        "explains your classes and books people in, even at night. Want to see how it works for other experts?",
        "نرى أنكم تستقبلون الطلبات في الرسائل وواتساب يدوياً. يمكننا إعداد روبوت دردشة يرد فوراً ويشرح الحصص "
        "ويحجز المواعيد حتى في الليل. هل تودون أن نريكم كيف يعمل لدى خبراء آخرين؟",
    ),
    "booking": (
        "Видим, что на занятия вы записываете вручную. Можем сделать онлайн-запись: ученик сам выбирает время "
        "и оплачивает, без долгой переписки. Показать, как это выглядит?",
        "We see you book classes manually. We can add online booking: students pick a time and pay themselves, "
        "no long back-and-forth. Shall we show you what it looks like?",
        "نرى أنكم تحجزون الحصص يدوياً. يمكننا إضافة الحجز الإلكتروني: يختار المتدرب الوقت ويدفع بنفسه "
        "بدون مراسلات طويلة. هل نريكم كيف يبدو؟",
    ),
    "smm": (
        "Посмотрели ваш Instagram: контент экспертный, а аудитория пока небольшая. Ведём Instagram экспертов: "
        "Reels, контент-план, прогрев к продажам. Интересно обсудить?",
        "We looked at your Instagram: great expert content, but the audience is still small. We grow experts' "
        "Instagram: Reels, a content plan, warming up followers to buy. Interested in a quick chat?",
        "اطلعنا على حسابكم في إنستغرام: محتوى خبير لكن الجمهور ما زال صغيراً. ننمي حسابات الخبراء: ريلز "
        "وخطة محتوى وتهيئة المتابعين للشراء. هل يهمكم الحديث؟",
    ),
    "aivideo": (
        "Посмотрели ваш Instagram. Делаем короткие AI-видео для Reels — без съёмок, по вашим материалам. "
        "Прислать пример для вашей сферы?",
        "We looked at your Instagram. We make short AI videos for Reels, no filming, based on your materials. "
        "Shall we send an example for your field?",
        "اطلعنا على حسابكم في إنستغرام. نصنع فيديوهات قصيرة بالذكاء الاصطناعي لريلز بدون تصوير ومن موادكم. "
        "هل نرسل لكم مثالاً في مجالكم؟",
    ),
}


def _first_expert(lead: dict[str, Any], agency: str, lang: str) -> str:
    i = {"en": 1, "ar": 2}.get(lang, 0)
    service = lead.get("service") or "site"
    seen = ""
    if service == "launch":
        why = owner_reason(lead) if i == 0 else ""
        if why.startswith("Уже продаёт"):
            seen = "Видим, что вы уже продаёте обучение."
        elif why.startswith("Продаёт только личное время"):
            seen = "Видим, что вы работаете с клиентами лично — консультации и занятия упираются в ваше время."
        elif i == 0:
            seen = "Посмотрели ваш Instagram: аудитория есть, а своего онлайн-продукта пока нет."
        else:
            seen = ("We looked at your Instagram: you have an audience." if i == 1
                    else "اطلعنا على حسابكم في إنستغرام: لديكم جمهور.")
    if service == "site" and i == 0:
        why = owner_reason(lead)
        seen = ("Заметили, что в шапке Instagram у вас нет ссылки на сайт." if why.startswith("Нет сайта")
                else f"Заметили в вашем Instagram: {_lower_first(why)}." if why else "")
    body = _EXPERT_BODIES.get(service, _EXPERT_BODIES["site"])[i].format(seen=seen).strip()
    hello = _gulf_hello(lead, agency, lang) if i else _hello(lead, agency)
    return f"{hello}\n\n{body}"
