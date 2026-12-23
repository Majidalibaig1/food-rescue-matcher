"""Tests use their own databases, so demo data is never touched."""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config  # noqa: E402

TEST_NAME = os.environ.get("TEST_DATABASE", "food_rescue_test")
config.POSTGRES_DSN = config.POSTGRES_DSN.rsplit("/", 1)[0] + "/" + TEST_NAME
config.MONGO_DB = TEST_NAME


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    import manage
    manage.build_databases()
    from app.main import app
    with TestClient(app) as test_client:
        yield test_client
    import psycopg
    with psycopg.connect(config.POSTGRES_DSN) as connection:
        manage.empty_databases(connection)


@pytest.fixture
def donate(client):
    def make(**changes) -> int:
        now = datetime.now(timezone.utc)
        body = {"donor_id": 1, "title": "Vegetable meals", "description": "20 fresh vegetable meals",
                "category": "prepared_meals", "diets": ["vegetarian"], "allergens": [],
                "allergens_confirmed": True, "quantity": 20, "unit": "meals", "metadata": {},
                "window_start": now.isoformat(), "window_end": (now + timedelta(hours=5)).isoformat()}
        response = client.post("/api/donations", json=body | changes)
        assert response.status_code == 201, response.text
        return response.json()["donation_id"]
    return make


@pytest.fixture
def ask(client):
    def make(**changes) -> int:
        now = datetime.now(timezone.utc)
        body = {"org_id": 2, "description": "Vegetarian dinners", "quantity": 500, "unit": "meals",
                "max_distance_km": 10, "urgency": 3, "categories": ["prepared_meals"],
                "required_diets": ["vegetarian"], "excluded_allergens": [],
                "window_start": now.isoformat(), "window_end": (now + timedelta(days=1)).isoformat()}
        response = client.post("/api/requests", json=body | changes)
        assert response.status_code == 201, response.text
        return response.json()["request_id"]
    return make
