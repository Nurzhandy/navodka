import json

from leadgen.config import load_rules
from leadgen.models import normalize
from leadgen.services import evaluate
from leadgen.sources import instagram
from tests.test_web import FakePlaces, make_client, names, register, search

RULES = load_rules()


def profile(username, bio="", followers=500, full="", external="https://wa.me/77010000000", **kw):
    return {"username": username, "fullName": full, "biography": bio, "followersCount": str(followers),
            "externalUrl": external, "url": f"https://www.instagram.com/{username}", "private": "False",
            "searchTerm": "таргетолог астана", **kw}


def test_profile_becomes_a_place():
    place = instagram.to_place(profile("aru", "Таргетолог", full="Ару | Таргетолог"), "Астана")
    assert place["placeId"] == "ig:aru" and place["address"] == "Instagram @aru"
    lead = normalize(place)
    assert lead.whatsapp and lead.followers == 500 and lead.bio == "Таргетолог"
    assert instagram.to_place({"username": "x", "error": "not_found"}, "Астана") is None
    assert instagram.to_place(profile("y", private="True"), "Астана") is None


def test_queries_cover_professions_in_city():
    assert instagram.queries("Астана")[0] == "таргетолог Астана"
    assert instagram.per_query(50) == 10


def score(p):
    return evaluate("leadparser", normalize(instagram.to_place(p, "Астана")), None, RULES)


def test_small_freelancer_who_takes_orders_scores_high():
    v = score(profile("aru", "Таргетолог | Meta Ads\\nУслуги и заявки 👇", followers=713))
    assert v.reason == ("Фрилансер в Instagram: 713 подписчиков — клиентов ищет сам, в шапке зовёт клиентов, "
                        "WhatsApp в профиле")
    assert v.score == 40 + 15 + 20 + 10
    big = score(profile("guru", "Таргетолог, обучение", followers=14000, external=""))
    assert big.score == 40 and "скорее блогер или школа" in big.reason


def test_english_bio_counts():
    assert score(profile("aya", "influence marketing & PR", full="Айя | PR | marketing"))


def test_not_a_freelancer():
    assert score(profile("perfume", "Парфюм на разлив")) is None


def test_instagram_search_end_to_end(tmp_path):
    class FakeInstagram(FakePlaces):
        pass

    places = [instagram.to_place(profile("aru", "Таргетолог, услуги"), "Астана"),
              instagram.to_place(profile("perfume", "Парфюм на разлив"), "Астана")]
    ig = FakeInstagram(items=places)
    c = make_client(tmp_path, instagram=ig)
    register(c)
    assert search(c, niche="фрилансеры в Instagram", service="site").status_code == 400
    assert search(c, niche="фрилансеры в Instagram", service="leadparser", limit=200).status_code == 400
    run = search(c, niche="Фрилансеры в Instagram", service="leadparser", limit=50).json()
    assert run["status"] == "done" and ig.calls == [("Алматы", "Фрилансеры в Instagram", 50)]
    assert c.calls == []  # 2ГИС не трогали
    lead = names(c)["@aru"]
    assert lead["service"] == "leadparser" and lead["twogis_url"] == "https://www.instagram.com/aru"


def test_instagram_unavailable_without_source(tmp_path):
    client = make_client(tmp_path)
    register(client)
    r = search(client, niche="фрилансеры в Instagram", service="leadparser", limit=50)
    assert r.status_code == 400 and "демо" in r.json()["detail"]


def test_apify_instagram_starts_one_run_per_profession():
    from types import SimpleNamespace

    from web.pipeline import ApifyInstagram

    started = []

    class Actor:
        def start(self, **kw):
            started.append(kw["run_input"])
            return SimpleNamespace(id=f"r{len(started)}")

    ig = ApifyInstagram(SimpleNamespace(actor=lambda _id: Actor()))
    token = ig.start("Астана", "фрилансеры в Instagram", 50)
    assert json.loads(token) == ["r1", "r2", "r3", "r4", "r5"]
    assert started[0] == {"search": "таргетолог Астана", "searchType": "user", "searchLimit": 10}
