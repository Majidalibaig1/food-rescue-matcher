"""Business operations that span PostgreSQL and MongoDB."""
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import UUID, uuid4

from bson import ObjectId
from psycopg.types.range import TimestamptzRange

from .ai.analyzer import analyze, text_similarity
from .db import documents, image_store, pool

RULE_WEIGHT, TEXT_WEIGHT = 0.85, 0.15
_race_lock = threading.Lock()  # one race at a time, so it cannot use up the connection pool


class NotFound(Exception):
    pass


def query(sql: str, params: tuple | dict = ()) -> list[dict]:
    with pool.connection() as connection:
        return connection.execute(sql, params).fetchall()


def query_one(sql: str, params: tuple | dict = ()) -> dict:
    rows = query(sql, params)
    if not rows:
        raise NotFound("Not found")
    return rows[0]


# --- PostgreSQL -> MongoDB synchronisation -----------------------------------
def drain_outbox(limit: int = 200) -> int:
    """Copy committed stock changes to MongoDB.

    SKIP LOCKED lets several workers share the queue. An event may be delivered
    twice after a crash, so the update only applies if its version is newer.
    """
    with pool.connection() as connection:
        events = connection.execute(
            """SELECT event_id, donation_id, payload FROM outbox_events
               WHERE processed_at IS NULL ORDER BY event_id
               LIMIT %s FOR UPDATE SKIP LOCKED""", (limit,)).fetchall()
        for event in events:
            data = event["payload"]
            documents.food_items.update_one(
                {"_id": ObjectId(data["food_document_id"]), "sync_version": {"$lt": data["version"]}},
                {"$set": {"donation_id": event["donation_id"], "status": data["status"],
                          "quantity.available": data["available"], "sync_version": data["version"]}})
        connection.execute("UPDATE outbox_events SET processed_at = now() WHERE event_id = ANY(%s)",
                           ([e["event_id"] for e in events],))
    return len(events)


# --- donations ----------------------------------------------------------------
def create_donation(data: dict) -> int:
    """Write the document first, then the relational rows.

    There is no shared transaction across the two databases. If PostgreSQL
    rejects the donation, the draft document is removed again (compensation).
    """
    donor = query_one("SELECT * FROM donors WHERE donor_id = %s", (data["donor_id"],))
    prediction = analyze(data["description"])
    food_id = ObjectId()
    now = datetime.now(timezone.utc)
    documents.food_items.insert_one({
        "_id": food_id, "status": "draft", "title": data["title"], "description": data["description"],
        "category": {"code": data["category"], "predicted": prediction.category,
                     "confidence": prediction.confidence},
        "dietary_tags": data["diets"], "allergens": data["allergens"],
        "allergens_confirmed": data["allergens_confirmed"],
        "quantity": {"total": data["quantity"], "available": data["quantity"], "unit": data["unit"]},
        "location": {"type": "Point", "coordinates": [donor["lon"], donor["lat"]]},
        "pickup": {"start": data["window_start"], "end": data["window_end"]},
        "images": [], "metadata": data["metadata"], "sync_version": 0, "created_at": now})
    try:
        with pool.connection() as connection:
            donation_id = connection.execute(
                """INSERT INTO donations (donor_id, food_document_id, title, category_code, quantity_total,
                       quantity_available, unit, pickup_window, lat, lon, allergens_confirmed)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING donation_id""",
                (data["donor_id"], str(food_id), data["title"], data["category"], data["quantity"],
                 data["quantity"], data["unit"], TimestamptzRange(data["window_start"], data["window_end"]),
                 donor["lat"], donor["lon"], data["allergens_confirmed"])).fetchone()["donation_id"]
            connection.execute("INSERT INTO donation_diets SELECT %s, unnest(%s::text[])",
                               (donation_id, data["diets"]))
            connection.execute("INSERT INTO donation_allergens SELECT %s, unnest(%s::text[])",
                               (donation_id, data["allergens"]))
    except Exception:
        documents.food_items.delete_one({"_id": food_id, "status": "draft"})
        raise
    documents.ai_predictions.insert_one({
        "food_item_id": food_id, "text": data["description"], "predicted_category": prediction.category,
        "confirmed_category": data["category"], "confidence": prediction.confidence,
        "predicted_diets": prediction.diets, "confirmed_diets": data["diets"], "created_at": now})
    drain_outbox()
    return donation_id


def donation_document(donation_id: int) -> dict:
    row = query_one("SELECT food_document_id FROM donations WHERE donation_id = %s", (donation_id,))
    document = documents.food_items.find_one({"_id": ObjectId(row["food_document_id"])})
    if document is None:
        raise NotFound("Food document is missing")
    return document


IMAGE_SIGNATURES = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"))


def add_image(donation_id: int, content: bytes) -> str:
    kind = next((t for magic, t in IMAGE_SIGNATURES if content.startswith(magic)), None)
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        kind = "image/webp"
    if kind is None:
        raise ValueError("Use a JPEG, PNG or WebP image")
    document = donation_document(donation_id)
    file_id = image_store().put(content, metadata={"content_type": kind})
    result = documents.food_items.update_one(
        {"_id": document["_id"], "images.2": {"$exists": False}},
        {"$push": {"images": {"file_id": file_id, "content_type": kind}}})
    if not result.modified_count:
        image_store().delete(file_id)
        raise ValueError("A donation can have at most 3 images")
    return str(file_id)


# --- matching -------------------------------------------------------------------
def score_matches(donation_id: int) -> list[dict]:
    """Eligible requests only, ranked by hard numbers plus text similarity."""
    description = donation_document(donation_id)["description"]
    rows = query(
        """SELECT v.*, m.distance_km::float8 AS distance_km, m.overlap_minutes,
                  m.rule_score::float8 AS rule_score,
                  least(d.quantity_available, v.quantity_remaining) AS suggested_quantity
           FROM find_matches(%s, 50) m JOIN v_requests v USING (request_id)
           JOIN donations d ON d.donation_id = %s""", (donation_id, donation_id))
    for row, similarity in zip(rows, text_similarity(description, [r["description"] for r in rows])):
        row["text_score"] = round(similarity * 100, 1)
        row["score"] = round(RULE_WEIGHT * row["rule_score"] + TEXT_WEIGHT * row["text_score"], 1)
    return sorted(rows, key=lambda r: -r["score"])


def rejected_requests(donation_id: int) -> list[dict]:
    """Open requests that failed a rule, with the outcome of every rule."""
    return query(
        """SELECT v.request_id, v.organization, v.description, v.lat, v.lon, m.distance_km::float8 AS distance_km,
                  m.category_ok, m.unit_ok, m.diet_ok, m.allergen_ok, m.distance_ok, m.window_ok, m.stock_ok
           FROM v_requests v CROSS JOIN LATERAL check_match(%s, v.request_id) m
           WHERE v.status = 'open' AND NOT m.eligible ORDER BY m.distance_km""", (donation_id,))


def reserve(donation_id: int, request_id: int, quantity: int, key: UUID) -> dict:
    score = next((m["score"] for m in score_matches(donation_id) if m["request_id"] == request_id), 0)
    row = query_one("SELECT * FROM reserve_donation(%s, %s, %s, %s::numeric, %s)",
                    (donation_id, request_id, quantity, score, key))
    drain_outbox()
    return query_one("SELECT * FROM v_reservations WHERE reservation_id = %s", (row["reservation_id"],))


def close_reservation(reservation_id: int, pickup_code: str | None = None) -> dict:
    if pickup_code is None:
        query("SELECT * FROM cancel_reservation(%s)", (reservation_id,))
    else:
        query("SELECT * FROM collect_reservation(%s, %s)", (reservation_id, pickup_code))
    drain_outbox()
    return query_one("SELECT * FROM v_reservations WHERE reservation_id = %s", (reservation_id,))


def create_request(data: dict) -> int:
    with pool.connection() as connection:
        request_id = connection.execute(
            """INSERT INTO requests (org_id, description, quantity_needed, unit, pickup_window,
                   max_distance_km, urgency)
               VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING request_id""",
            (data["org_id"], data["description"], data["quantity"], data["unit"],
             TimestamptzRange(data["window_start"], data["window_end"]), data["max_distance_km"],
             data["urgency"])).fetchone()["request_id"]
        connection.execute("INSERT INTO request_categories SELECT %s, unnest(%s::text[])",
                           (request_id, data["categories"]))
        connection.execute("INSERT INTO request_required_diets SELECT %s, unnest(%s::text[])",
                           (request_id, data["required_diets"]))
        connection.execute("INSERT INTO request_excluded_allergens SELECT %s, unnest(%s::text[])",
                           (request_id, data["excluded_allergens"]))
    return request_id


# --- document search --------------------------------------------------------------
def search_food(text: str, diet: str, storage: str, lat: float | None, lon: float | None, km: float) -> dict:
    """MongoDB aggregation. $geoNear and $text must each come first in a pipeline,
    so a search that has both filters distance with $geoWithin instead."""
    match: dict = {"status": "available", "pickup.end": {"$gt": datetime.now(timezone.utc)}}
    if diet:
        match["dietary_tags"] = diet
    if storage:
        match["metadata.storage"] = {"$regex": f"^{re.escape(storage)}$", "$options": "i"}
    near = lat is not None and lon is not None
    if text:
        match["$text"] = {"$search": text}
        if near:
            match["location"] = {"$geoWithin": {"$centerSphere": [[lon, lat], km / 6371.0]}}
        pipeline = [{"$match": match}, {"$set": {"relevance": {"$meta": "textScore"}}},
                    {"$sort": {"relevance": -1}}]
    elif near:
        pipeline = [{"$geoNear": {"near": {"type": "Point", "coordinates": [lon, lat]}, "key": "location",
                                  "distanceField": "metres", "maxDistance": km * 1000, "query": match}}]
    else:
        pipeline = [{"$match": match}, {"$sort": {"created_at": -1}}]
    pipeline.append({"$facet": {
        "items": [{"$limit": 50}],
        "categories": [{"$sortByCount": "$category.code"}],
        "diets": [{"$unwind": "$dietary_tags"}, {"$sortByCount": "$dietary_tags"}]}})
    result = documents.food_items.aggregate(pipeline).next()
    return {"pipeline": pipeline, **result}


# --- database lab -----------------------------------------------------------------
def race(safe: bool, buyers: int = 12, stock: int = 1) -> dict:
    """Real concurrent transactions fighting over the same row.

    Unsafe: read, think, write. Safe: the same steps after SELECT ... FOR UPDATE,
    which is how reserve_donation() works.
    """
    lab_id = uuid4()
    query("INSERT INTO concurrency_lab (lab_id, available) VALUES (%s, %s) RETURNING lab_id", (lab_id, stock))
    barrier = threading.Barrier(buyers)
    lock = " FOR UPDATE" if safe else ""

    def buyer(number: int) -> dict:
        with pool.connection() as connection:
            barrier.wait(timeout=20)
            began = time.perf_counter()
            left = connection.execute(
                "SELECT available FROM concurrency_lab WHERE lab_id = %s" + lock, (lab_id,)).fetchone()["available"]
            time.sleep(0.05)  # the application "thinks" between reading and writing
            won = left >= 1
            if won:
                connection.execute("UPDATE concurrency_lab SET available = available - 1, sold = sold + 1 "
                                   "WHERE lab_id = %s", (lab_id,))
        return {"buyer": number, "saw": left, "won": won, "ms": round((time.perf_counter() - began) * 1000)}

    try:
        with _race_lock, ThreadPoolExecutor(buyers) as executor:
            attempts = list(executor.map(buyer, range(1, buyers + 1)))
        final = query_one("SELECT available, sold FROM concurrency_lab WHERE lab_id = %s", (lab_id,))
    finally:
        query("DELETE FROM concurrency_lab WHERE lab_id = %s RETURNING lab_id", (lab_id,))
    return {"safe": safe, "stock": stock, "attempts": attempts, **final}


def benchmark(rows: int = 20000) -> dict:
    """Time the geospatial filter with and without its GiST index.

    The generated organizations exist only inside a transaction that is rolled back.
    """
    nearby = """EXPLAIN (ANALYZE, FORMAT JSON) SELECT org_id FROM organizations
                WHERE earth_box(ll_to_earth(31.5204, 74.3587), 3000) @> ll_to_earth(lat, lon)"""
    with pool.connection() as connection:
        with connection.transaction(force_rollback=True):
            connection.execute(
                """INSERT INTO organizations (name, type, email, address, lat, lon)
                   SELECT 'Benchmark ' || g, 'food_bank', 'b' || g || '@bench.example', 'x',
                          31.5204 + (random() - 0.5) * 2, 74.3587 + (random() - 0.5) * 2
                   FROM generate_series(1, %s) g""", (rows,))
            connection.execute("ANALYZE organizations")

            def median() -> tuple[float, str]:
                plans = [connection.execute(nearby).fetchone()["QUERY PLAN"][0] for _ in range(7)]
                plans.sort(key=lambda p: p["Execution Time"])
                node = plans[3]["Plan"]
                return round(plans[3]["Execution Time"], 2), node["Node Type"]

            indexed_ms, indexed_plan = median()
            connection.execute("SET LOCAL enable_indexscan = off")
            connection.execute("SET LOCAL enable_bitmapscan = off")
            scan_ms, scan_plan = median()
    return {"rows": rows, "indexed_ms": indexed_ms, "indexed_plan": indexed_plan,
            "scan_ms": scan_ms, "scan_plan": scan_plan}
