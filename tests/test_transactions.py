from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest


def book(client, donation_id, request_id, quantity, key=None):
    return client.post("/api/reservations", json={
        "donation_id": donation_id, "request_id": request_id, "quantity": quantity,
        "idempotency_key": str(key or uuid4())})


def stock(donation_id):
    from app import services
    return services.query_one("SELECT quantity_available, status FROM donations WHERE donation_id = %s", (donation_id,))


def test_parallel_requests_never_oversell(client, donate, ask):
    """12 organizations want 5 meals each at the same moment; only 20 exist."""
    donation_id = donate(quantity=20)
    requests = [ask(quantity=5) for _ in range(12)]
    with ThreadPoolExecutor(12) as executor:
        codes = list(executor.map(lambda r: book(client, donation_id, r, 5).status_code, requests))
    assert sorted(codes) == [201] * 4 + [409] * 8
    assert stock(donation_id) == {"quantity_available": 0, "status": "reserved"}


def test_repeated_click_reserves_once(client, donate, ask):
    donation_id, request_id, key = donate(), ask(), uuid4()
    with ThreadPoolExecutor(5) as executor:
        answers = list(executor.map(lambda _: book(client, donation_id, request_id, 5, key), range(5)))
    assert {a.status_code for a in answers} == {201}
    assert len({a.json()["reservation_id"] for a in answers}) == 1
    assert stock(donation_id)["quantity_available"] == 15
    assert book(client, donation_id, request_id, 6, key).status_code == 409


def test_cancel_returns_stock_and_updates_mongodb(client, donate, ask):
    from app import services
    donation_id, request_id = donate(), ask(quantity=20)
    reservation = book(client, donation_id, request_id, 20).json()
    document = services.donation_document(donation_id)
    assert (document["status"], document["quantity"]["available"]) == ("reserved", 0)
    url = f"/api/reservations/{reservation['reservation_id']}/cancel"
    assert client.post(url).json()["status"] == "cancelled"
    assert client.post(url).status_code == 409
    document = services.donation_document(donation_id)
    assert (document["status"], document["quantity"]["available"]) == ("available", 20)


def test_collect_needs_the_code(client, donate, ask):
    donation_id, request_id = donate(), ask()
    reservation = book(client, donation_id, request_id, 20).json()
    url = f"/api/reservations/{reservation['reservation_id']}/collect"
    assert client.post(url, json={"pickup_code": "wrong"}).status_code == 409
    assert client.post(url, json={"pickup_code": reservation["pickup_code"].lower()}).status_code == 200
    assert stock(donation_id)["status"] == "collected"


def test_reservation_checks_the_rules_again(client, donate, ask):
    donation_id = donate()
    assert book(client, donation_id, ask(required_diets=["vegan"]), 5).status_code == 409
    assert book(client, donation_id, ask(quantity=3), 5).status_code == 409
    assert book(client, donation_id, ask(), 21).status_code == 409
    assert book(client, 999999, ask(), 1).status_code == 404
    assert stock(donation_id)["quantity_available"] == 20


def test_database_rejects_broken_stock(client, donate):
    from app import services
    donation_id = donate()
    with pytest.raises(psycopg.errors.CheckViolation):  # CHECK constraint
        services.query("UPDATE donations SET quantity_available = -1 WHERE donation_id = %s RETURNING 1", (donation_id,))
    with pytest.raises(psycopg.errors.CheckViolation):  # deferred trigger, fires at COMMIT
        services.query("UPDATE donations SET quantity_available = 7 WHERE donation_id = %s RETURNING 1", (donation_id,))
    assert stock(donation_id)["quantity_available"] == 20


def test_failed_donation_leaves_no_document(client):
    """MongoDB is written first; if PostgreSQL then fails, the draft is removed."""
    from datetime import datetime, timedelta, timezone
    from app import services
    before = services.documents.food_items.count_documents({})
    now = datetime.now(timezone.utc)
    data = {"donor_id": 1, "title": "Rice", "description": "plain rice", "unit": "meals", "quantity": 1,
            "category": "prepared_meals", "diets": [], "allergens": [], "allergens_confirmed": True,
            "metadata": {}, "window_start": now, "window_end": now}  # an empty window breaks a CHECK
    with pytest.raises(psycopg.errors.CheckViolation):
        services.create_donation(data)
    assert services.documents.food_items.count_documents({}) == before


def test_race_lab(client):
    unsafe = client.post("/api/lab/race?safe=false").json()
    safe = client.post("/api/lab/race?safe=true").json()
    assert unsafe["sold"] > 1 and unsafe["available"] < 0
    assert safe["sold"] == 1 and safe["available"] == 0


def test_benchmark_leaves_nothing_behind(client):
    data = client.post("/api/lab/benchmark").json()
    assert "Seq" in data["scan_plan"] and "Seq" not in data["indexed_plan"]
    assert client.get("/api/options").json()["organizations"][-1]["org_id"] == 6
