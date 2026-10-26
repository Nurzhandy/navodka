from leadgen.models import Lead


def lead(**kw) -> Lead:
    base = dict(place_id="1", org_id=None, name="Тест", category="Кафе", city="Алматы", address="ул. 1",
                phones=[], urls=[], socials={}, whatsapp=None, instagram=None, rating=None, reviews=0,
                twogis_url="https://2gis.kz/almaty/firm/1")
    base.update(kw)
    return Lead(**base)
