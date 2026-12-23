"""HTTP API and static web interface."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from gridfs.errors import NoFile
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, model_validator

from . import services
from .ai.analyzer import analyze, classifier
from .db import documents, image_store, mongo, pool

STATIC = Path(__file__).parent / "static"
MAX_IMAGE = 3 * 1024 * 1024

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
MetaKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,29}$")]
MetaValue = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Category = Literal["prepared_meals", "bakery", "fruit_vegetables", "dairy", "beverages", "packaged", "desserts"]
Diet = Literal["vegetarian", "vegan", "halal", "gluten_free"]
Allergen = Literal["nuts", "dairy", "gluten", "egg", "soy", "seafood"]
Unit = Literal["meals", "kg", "items", "litres"]


class Window(BaseModel):
    window_start: AwareDatetime
    window_end: AwareDatetime

    @model_validator(mode="after")
    def check_window(self):
        if self.window_end <= self.window_start:
            raise ValueError("Pickup must end after it starts")
        if self.window_end <= datetime.now(timezone.utc):
            raise ValueError("Pickup window is already over")
        return self


class AnalyzeIn(BaseModel):
    description: Text


class DonationIn(Window):
    donor_id: int
    title: Title
    description: Text
    category: Category
    diets: set[Diet] = set()
    allergens: set[Allergen] = set()
    allergens_confirmed: bool = False
    quantity: int = Field(gt=0, le=100000)
    unit: Unit
    metadata: dict[MetaKey, MetaValue] = Field(default={}, max_length=12)


class RequestIn(Window):
    org_id: int
    description: Text
    quantity: int = Field(gt=0, le=100000)
    unit: Unit
    max_distance_km: float = Field(gt=0, le=50)
    urgency: int = Field(ge=1, le=5)
    categories: set[Category] = Field(min_length=1)
    required_diets: set[Diet] = set()
    excluded_allergens: set[Allergen] = set()


class ReserveIn(BaseModel):
    donation_id: int
    request_id: int
    quantity: int = Field(gt=0)
    idempotency_key: UUID


class CollectIn(BaseModel):
    pickup_code: str


@asynccontextmanager
async def lifespan(_: FastAPI):
    pool.open(wait=True, timeout=15)
    mongo.admin.command("ping")
    classifier()
    services.drain_outbox()
    yield
    pool.close()  # the MongoDB client closes when the process ends



app = FastAPI(title="Food Rescue Matcher", version="1.0", lifespan=lifespan)


@app.exception_handler(services.NotFound)
def not_found(_: Request, error: services.NotFound):
    return JSONResponse({"detail": str(error)}, 404)


@app.exception_handler(psycopg.Error)
def database_error(_: Request, error: psycopg.Error):
    """Rules raised on purpose by our SQL functions are shown; anything else stays generic."""
    if error.sqlstate == "P0001":
        return JSONResponse({"detail": error.diag.message_primary}, 409)
    if error.sqlstate == "P0002":
        return JSONResponse({"detail": error.diag.message_primary}, 404)
    if isinstance(error, psycopg.errors.IntegrityError):
        return JSONResponse({"detail": "The database rejected this change because it breaks a data rule"}, 409)
    return JSONResponse({"detail": "Database error"}, 500)


def clean(document):
    return jsonable_encoder(document, custom_encoder={ObjectId: str})


@app.get("/api/options")
def options():
    return {
        "donors": services.query("SELECT donor_id, name, type, address, lat, lon FROM donors ORDER BY donor_id"),
        "organizations": services.query("SELECT org_id, name, type, address, lat, lon FROM organizations ORDER BY org_id"),
        "categories": services.query("SELECT category_code AS code, label FROM food_categories ORDER BY label"),
        "diets": services.query("SELECT diet_code AS code, label FROM dietary_tags ORDER BY label"),
        "allergens": services.query("SELECT allergen_code AS code, label FROM allergens ORDER BY label")}


@app.post("/api/analyze")
def analyze_text(body: AnalyzeIn):
    return analyze(body.description)


@app.get("/api/donations")
def list_donations():
    services.query("SELECT expire_stale()")
    services.drain_outbox()
    return services.query("SELECT * FROM v_donations ORDER BY created_at DESC, donation_id DESC LIMIT 100")


@app.post("/api/donations", status_code=201)
def create_donation(body: DonationIn):
    data = body.model_dump()
    data["diets"], data["allergens"] = sorted(body.diets), sorted(body.allergens)
    return {"donation_id": services.create_donation(data)}


@app.get("/api/donations/{donation_id}/matches")
def matches(donation_id: int):
    return {"donation": services.query_one("SELECT * FROM v_donations WHERE donation_id = %s", (donation_id,)),
            "document": clean(services.donation_document(donation_id)),
            "matches": services.score_matches(donation_id),
            "rejected": services.rejected_requests(donation_id)}


@app.post("/api/donations/{donation_id}/images", status_code=201)
async def upload_image(donation_id: int, request: Request):
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > MAX_IMAGE:
            raise HTTPException(413, "Images can be at most 3 MB")
    try:
        return {"image_id": await run_in_threadpool(services.add_image, donation_id, bytes(content))}
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/images/{image_id}")
def image(image_id: str):
    try:
        file = image_store().get(ObjectId(image_id))
    except (InvalidId, NoFile) as error:
        raise HTTPException(404, "Image not found") from error
    return Response(file.read(), media_type=file.metadata["content_type"], headers={"X-Content-Type-Options": "nosniff"})


@app.get("/api/requests")
def list_requests():
    services.query("SELECT expire_stale()")
    return services.query("SELECT * FROM v_requests ORDER BY status, urgency DESC, request_id")


@app.post("/api/requests", status_code=201)
def create_request(body: RequestIn):
    data = body.model_dump()
    for field in ("categories", "required_diets", "excluded_allergens"):
        data[field] = sorted(data[field])
    return {"request_id": services.create_request(data)}


@app.get("/api/reservations")
def list_reservations():
    return services.query("SELECT * FROM v_reservations ORDER BY reservation_id DESC LIMIT 100")


@app.post("/api/reservations", status_code=201)
def reserve(body: ReserveIn):
    return services.reserve(body.donation_id, body.request_id, body.quantity, body.idempotency_key)


@app.post("/api/reservations/{reservation_id}/cancel")
def cancel(reservation_id: int):
    return services.close_reservation(reservation_id)


@app.post("/api/reservations/{reservation_id}/collect")
def collect(reservation_id: int, body: CollectIn):
    return services.close_reservation(reservation_id, body.pickup_code)


@app.get("/api/search")
def search(q: str = "", diet: str = "", storage: str = "", lat: float | None = None,
           lon: float | None = None, km: float = 10):
    if not 0 < km <= 50:
        raise HTTPException(422, "Distance must be between 0 and 50 km")
    return clean(services.search_food(q.strip(), diet, storage.strip(), lat, lon, km))


@app.get("/api/stats")
def stats():
    return {
        "totals": services.query_one(
            """SELECT (SELECT count(*) FROM donations WHERE status = 'available') AS available,
                      (SELECT count(*) FROM requests WHERE status = 'open') AS open_requests,
                      (SELECT count(*) FROM reservations WHERE status = 'reserved') AS awaiting_pickup,
                      (SELECT coalesce(sum(s.quantity), 0) FROM reservations s JOIN donations d USING (donation_id)
                       WHERE s.status <> 'cancelled' AND d.unit = 'meals')::int AS meals_matched"""),
        "ranking": services.query("SELECT * FROM v_organization_impact ORDER BY position, organization"),
        "audit": services.query(
            """SELECT table_name, row_id, action, changed_at, old_data ->> 'status' AS old_status,
                      new_data ->> 'status' AS new_status, old_data ->> 'quantity_available' AS old_quantity,
                      new_data ->> 'quantity_available' AS new_quantity
               FROM audit_log ORDER BY audit_id DESC LIMIT 12"""),
        "predictions": documents.ai_predictions.count_documents({})}


@app.post("/api/lab/race")
def lab_race(safe: bool):
    return services.race(safe)


@app.post("/api/lab/benchmark")
def lab_benchmark():
    return services.benchmark()


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
