from leadgen import segments


def place(name, category="", query=""):
    return {"name": name, "categoryPrimary": category, "categories": [category], "searchQuery": query}


def test_plain_niche_is_untouched():
    assert segments.queries("стоматология") == ["стоматология"]
    assert segments.per_query("стоматология", 50) is None
    assert segments.allowed("стоматология", place("КГУ Школа № 5"))


def test_segment_expands_into_queries_and_splits_limit():
    qs = segments.queries("  Бренды  одежды ")
    assert "шоурум одежды" in qs and len(qs) == 4
    assert segments.per_query("бренды одежды", 50) == 13
    everything = segments.queries("агентства, бренды одежды и школы")
    assert len(everything) == 13 and segments.per_query("агентства, бренды одежды и школы", 200) == 16


def test_schools_keep_modern_drop_state():
    keep = [place("Coding Kids", "Школы программирования"), place("EnglishPro", "Курсы иностранных языков"),
            place("Bilim Center", "Учебные центры")]
    drop = [place("КГУ «Школа-гимназия № 12»", "Общеобразовательные школы"), place("Школа 45", "Школы"),
            place("Балапан", "Детские сады"), place("Колледж связи", "Колледжи"), place("Автошкола Драйв", "Автошколы")]
    assert segments.keep("современные школы", keep + drop) == keep


def test_agencies_and_clothing_filters():
    assert segments.allowed("агентства", place("Brandmade", "Рекламные агентства"))
    assert segments.allowed("агентства", place("Etagi", "Агентства недвижимости"))
    assert not segments.allowed("агентства", place("HR Pro", "Кадровые агентства"))
    assert not segments.allowed("агентства", place("Номад Иншуранс", "Страховые агентства"))
    assert segments.allowed("бренды одежды", place("Qazaq Republic", "Магазины одежды"))
    assert not segments.allowed("бренды одежды", place("Хумана", "Секонд-хенды"))
    assert not segments.allowed("бренды одежды", place("Профи", "Спецодежда"))


def test_digital_segment_needs_a_digital_rubric():
    niche = "digital-агентства и фрилансеры"
    keep = [place("Cosmoweb, веб-студия", "Разработка и продвижение сайтов"),
            place("Offer Media, SMM агентство", "Реклама в интернете"),
            place("Lead Monster, маркетинговое агентство", "Маркетинговые исследования"),
            place("Sembi Production", "Видеосъёмка"),
            place("Play Agency, маркетинговое агентство и фотостудия", "Рекламные агентства полного цикла"),
            place("Kazmarket, рекламная компания", "Реклама в СМИ")]
    drop = [place("OK print", "Полиграфия"), place("Tech4You", "Ремонт компьютеров"),
            place("Институт маркетинговых и социологических исследований", "Маркетинговые исследования"),
            place("Quantum STEM School", "Школы"), place("Центр Оценки", "Оценка собственности"),
            place("Этажи", "Агентства недвижимости"), place("Content Kitchen, фотостудия", "Фотостудии"),
            place("Damu Komek", "Маркетинговые исследования"),
            place("Data Hunters Research, компания", "Маркетинговые исследования")]
    assert segments.keep(niche, keep + drop) == keep


def test_mixed_segment_uses_filter_of_the_matching_query():
    niche = "агентства, бренды одежды и школы"
    # «школа» в названии бренда не мешает, если место пришло по запросу про одежду
    assert segments.allowed(niche, place("Школа стиля", "Магазины одежды", "магазин одежды"))
    assert not segments.allowed(niche, place("КГУ Школа № 3", "Общеобразовательные школы", "учебный центр"))
    assert not segments.allowed(niche, place("HR Pro", "Кадровые агентства", "рекламное агентство"))


def test_apify_places_sends_all_segment_queries():
    from types import SimpleNamespace

    from web.pipeline import ApifyPlaces

    sent = {}

    class Actor:
        def start(self, **kw):
            sent.update(kw)
            return SimpleNamespace(id="run")

    client = SimpleNamespace(actor=lambda _id: Actor())
    places = ApifyPlaces(client, SimpleNamespace(actor_id="a/b", price_per_1000=0.5))
    places.start("Астана", "бренды одежды", 50)
    assert sent["run_input"]["searchQueries"] == list(segments.CLOTHING.queries)
    assert sent["run_input"]["maxItemsPerQuery"] == 13
    places.start("Астана", "кофейня", 50)
    assert sent["run_input"] == {"searchQueries": ["кофейня"], "city": "Астана", "maxItems": 50}
