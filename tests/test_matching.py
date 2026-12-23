import pytest


def result(client, donation_id):
    data = client.get(f"/api/donations/{donation_id}/matches").json()
    return data, {m["request_id"] for m in data["matches"]}, {r["request_id"]: r for r in data["rejected"]}


def test_demo_donation_matches_vegetarian_request(client, donate):
    data, _, _ = result(client, donate())
    names = [m["organization"] for m in data["matches"]]
    assert names[0] == "Hope Shelter"
    assert "Riverside Relief" not in names       # too far away
    assert "Old City School Meals" not in names  # needs vegan


@pytest.mark.parametrize("request_change,donation_change,failed_rule", [
    ({"categories": ["bakery"]}, {}, "category_ok"),
    ({"unit": "kg"}, {}, "unit_ok"),
    ({"required_diets": ["vegetarian", "halal"]}, {}, "diet_ok"),
    ({"excluded_allergens": ["nuts"]}, {"allergens": ["nuts"]}, "allergen_ok"),
    ({"excluded_allergens": ["nuts"]}, {"allergens_confirmed": False}, "allergen_ok"),
    ({"max_distance_km": 0.5}, {}, "distance_ok")])
def test_each_rule_blocks_on_its_own(client, donate, ask, request_change, donation_change, failed_rule):
    request_id = ask(**request_change)
    _, eligible, rejected = result(client, donate(**donation_change))
    assert request_id not in eligible
    assert [k for k, v in rejected[request_id].items() if k.endswith("_ok") and not v] == [failed_rule]


def test_window_rule(client, donate, ask):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    request_id = ask(window_start=(now + timedelta(hours=10)).isoformat())
    _, eligible, rejected = result(client, donate())
    assert request_id not in eligible and not rejected[request_id]["window_ok"]


def test_fast_path_agrees_with_full_check(client, donate, ask):
    """The index-assisted search must return exactly what check_match() accepts."""
    from app import services
    ask(), ask(max_distance_km=2), ask(categories=["dairy"]), ask(org_id=6, max_distance_km=50)
    donation_id = donate()
    full = services.query("""SELECT r.request_id FROM requests r
        CROSS JOIN LATERAL check_match(%s, r.request_id) m WHERE m.eligible""", (donation_id,))
    fast = services.query("SELECT request_id FROM find_matches(%s, 1000)", (donation_id,))
    assert fast and {r["request_id"] for r in full} == {r["request_id"] for r in fast}


def test_search_by_text_place_and_metadata(client, donate):
    donation_id = donate(title="Turnip stew", description="Turnip stew meals", metadata={"storage": "hot"})
    here = {"lat": 31.51, "lon": 74.34, "km": 5}
    for params in ({"q": "turnip"}, here, here | {"q": "turnip"}, {"storage": "HOT"}, {"diet": "vegetarian"}):
        found = client.get("/api/search", params=params).json()
        assert donation_id in [i["donation_id"] for i in found["items"]], params
    far = client.get("/api/search", params={"q": "turnip", "lat": 33.6, "lon": 73.0, "km": 5}).json()
    assert far["items"] == []


def test_images_are_checked_and_stored(client, donate):
    donation_id = donate()
    url = f"/api/donations/{donation_id}/images"
    assert client.post(url, content=b"<script>").status_code == 422
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
    image_id = client.post(url, content=png).json()["image_id"]
    response = client.get(f"/api/images/{image_id}")
    assert response.content == png and response.headers["content-type"] == "image/png"
    assert client.get("/api/images/bad").status_code == 404
    client.post(url, content=png), client.post(url, content=png)
    assert client.post(url, content=png).status_code == 422
