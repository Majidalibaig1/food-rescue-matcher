"""Project commands.

    python manage.py start    set up on first use, then run the website
    python manage.py reset    rebuild both databases with fresh demo data
    python manage.py test     run the tests in separate test databases
    python manage.py stop     stop the portable database servers
"""
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / ".runtime"
PG_BIN, PG_DATA = RUNTIME / "pgsql" / "bin", RUNTIME / "pgdata"
MONGOD, MONGO_DATA = RUNTIME / "mongodb" / "mongod.exe", RUNTIME / "mongodata"
PG_PORT, MONGO_PORT, WEB_PORT = 5433, 27018, int(os.environ.get("PORT", "8000"))
PG_URL = "https://get.enterprisedb.com/postgresql/postgresql-16.6-1-windows-x64-binaries.zip"
ENV_FILE = ROOT / ".env"


def listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def wait_for(port: int, name: str) -> None:
    for _ in range(120):
        if listening(port):
            return
        time.sleep(0.25)
    sys.exit(f"{name} did not start. See the log files in {RUNTIME}")


def download_servers() -> None:
    """Only needed on a computer that does not have the .runtime folder yet."""
    if not (PG_BIN / "postgres.exe").exists():
        print("Downloading portable PostgreSQL 16 (304 MB)...")
        RUNTIME.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=RUNTIME) as folder:
            archive_path = Path(folder) / "pg.zip"
            urllib.request.urlretrieve(PG_URL, archive_path)
            with zipfile.ZipFile(archive_path) as archive:
                wanted = [n for n in archive.namelist()
                          if n.startswith(("pgsql/bin/", "pgsql/lib/", "pgsql/share/"))
                          and not n.endswith((".pdb", ".lib")) and "/locale/" not in n]
                archive.extractall(RUNTIME, wanted)
    if not MONGOD.exists():
        from scripts.get_mongod import download
        download(MONGOD)


def start_databases() -> None:
    """Start the portable servers, or use the servers named in .env."""
    if ENV_FILE.exists() and "PORTABLE_DATABASES=1" not in ENV_FILE.read_text(encoding="utf-8"):
        return
    if os.name != "nt":
        sys.exit("Portable servers are for Windows. Copy .env.example to .env and point it at your own servers.")
    download_servers()
    if not (PG_DATA / "PG_VERSION").exists():
        print("Creating the PostgreSQL data folder...")
        password = secrets.token_urlsafe(18)
        with tempfile.TemporaryDirectory(dir=RUNTIME) as folder:
            password_file = Path(folder) / "pw"
            password_file.write_text(password)
            subprocess.run([PG_BIN / "initdb.exe", "-D", PG_DATA, "-U", "postgres", "-A", "scram-sha-256",
                            f"--pwfile={password_file}", "-E", "UTF8", "--locale=C"],
                           check=True, stdout=subprocess.DEVNULL)
        ENV_FILE.write_text(
            "PORTABLE_DATABASES=1\n"
            f"POSTGRES_DSN=postgresql://postgres:{password}@127.0.0.1:{PG_PORT}/food_rescue\n"
            f"MONGO_URI=mongodb://127.0.0.1:{MONGO_PORT}\nMONGO_DB=food_rescue\n", encoding="utf-8")
    if not listening(PG_PORT):
        subprocess.run([PG_BIN / "pg_ctl.exe", "-D", PG_DATA, "-l", RUNTIME / "postgres.log", "-w",
                        "-o", f"-p {PG_PORT} -c listen_addresses=127.0.0.1", "start"],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW)  # so Ctrl+C here does not reach it
    if not listening(MONGO_PORT):
        MONGO_DATA.mkdir(exist_ok=True)
        subprocess.Popen([MONGOD, "--dbpath", MONGO_DATA, "--port", str(MONGO_PORT), "--bind_ip", "127.0.0.1",
                          "--logpath", RUNTIME / "mongodb.log", "--wiredTigerCacheSizeGB", "0.25"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    wait_for(PG_PORT, "PostgreSQL")
    wait_for(MONGO_PORT, "MongoDB")


def stop_databases() -> None:
    if (PG_DATA / "postmaster.pid").exists():
        subprocess.run([PG_BIN / "pg_ctl.exe", "-D", PG_DATA, "-m", "fast", "stop"], stdout=subprocess.DEVNULL)
    if MONGO_DATA.exists() and listening(MONGO_PORT):
        from pymongo import MongoClient
        from pymongo.errors import PyMongoError
        try:
            MongoClient("127.0.0.1", MONGO_PORT).admin.command("shutdown")
        except PyMongoError:
            pass  # the server closes the connection while shutting down
    print("Databases stopped.")


# --- schema ------------------------------------------------------------------
def admin_connection():
    """Connect to the server's maintenance database. Returns (connection, project database name)."""
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    from app import config
    settings = conninfo_to_dict(config.POSTGRES_DSN)
    name = settings.pop("dbname")
    return psycopg.connect(**settings, dbname="postgres", autocommit=True), name


def database_ready() -> bool:
    """True when the last setup finished, demo data included."""
    import psycopg
    from app import config
    if not database_exists():
        return False
    with psycopg.connect(config.POSTGRES_DSN) as connection:
        if connection.execute("SELECT to_regclass('public.donations')").fetchone()[0] is None:
            return False
        return connection.execute("SELECT EXISTS (SELECT 1 FROM donations)").fetchone()[0]


def database_exists() -> bool:
    connection, name = admin_connection()
    with connection:
        return connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is not None


def empty_databases(postgres) -> None:
    """Remove all project objects.

    Emptying the schema is transactional and avoids DROP DATABASE, which forces
    a checkpoint that can take over a minute on Windows.
    """
    from app.db import documents, mongo
    postgres.execute("SET LOCAL lock_timeout = '10s'")
    postgres.execute("DROP SCHEMA IF EXISTS public CASCADE")
    postgres.execute("CREATE SCHEMA public")
    mongo.drop_database(documents.name)


def build_databases() -> None:
    """Create both databases from the files in database/."""
    import psycopg
    from psycopg import sql
    from app import config
    from app.db import documents
    if not database_exists():
        connection, name = admin_connection()
        with connection:
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    with psycopg.connect(config.POSTGRES_DSN) as connection:
        empty_databases(connection)
        for path in sorted((ROOT / "database" / "postgresql").glob("0*.sql")):
            connection.execute(path.read_text(encoding="utf-8"))
    for path in sorted((ROOT / "database" / "mongodb").glob("*.schema.json")):
        schema = json.loads(path.read_text(encoding="utf-8"))
        collection = documents.create_collection(schema["collection"], validator=schema["validator"])
        for index in schema["indexes"]:
            index = dict(index)
            collection.create_index([tuple(k) for k in index.pop("keys")], **index)


def seed_donations() -> None:
    from uuid import uuid4
    from app import services
    now = datetime.now(timezone.utc)
    samples = [
        (2, "Fresh bread loaves and burger buns", 40, "items", "bakery", ["vegetarian"], ["gluten"],
         {"storage": "ambient", "packaging": "paper bags"}),
        (4, "Raw tomatoes, potatoes and spinach", 35, "kg", "fruit_vegetables", ["vegetarian", "vegan"], [],
         {"storage": "ambient", "origin": "local farm"}),
        (3, "Chicken biryani boxes", 18, "meals", "prepared_meals", ["halal"], [],
         {"storage": "hot", "cuisine": "Pakistani", "spice_level": "medium"}),
        (5, "Fresh milk packs", 12, "litres", "dairy", ["vegetarian"], ["dairy"],
         {"storage": "refrigerated", "best_before": (now + timedelta(days=5)).date().isoformat()}),
        (1, "Chocolate cake slices from a wedding", 16, "items", "desserts", ["vegetarian"],
         ["dairy", "egg", "gluten"], {"storage": "refrigerated"}),
    ]
    ids = [services.create_donation({
        "donor_id": donor, "title": text, "description": text, "quantity": quantity, "unit": unit,
        "category": category, "diets": diets, "allergens": allergens, "allergens_confirmed": True,
        "metadata": metadata, "window_start": now, "window_end": now + timedelta(days=5)})
        for donor, text, quantity, unit, category, diets, allergens, metadata in samples]
    best = services.score_matches(ids[0])[0]
    done = services.reserve(ids[0], best["request_id"], 25, uuid4())
    services.close_reservation(done["reservation_id"], done["pickup_code"])


def reset() -> None:
    from app.db import pool
    build_databases()
    pool.open(wait=True, timeout=15)
    seed_donations()
    pool.close()
    print("Both databases rebuilt with demo data.")


def run_tests() -> None:
    """Run the test files side by side, each in its own test database."""
    files = sorted((ROOT / "tests").glob("test_*.py"))
    running = [(file, subprocess.Popen(
        [sys.executable, "-m", "pytest", "-q", "-s", str(file), *sys.argv[2:]], cwd=ROOT, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=os.environ | {"TEST_DATABASE": f"food_rescue_{file.stem}"}))
        for file in files]
    failed = 0
    for file, process in running:
        output, _ = process.communicate()
        print(f"--- {file.name}\n{output}")
        failed += process.returncode != 0
    sys.exit(1 if failed else 0)


# --- commands ------------------------------------------------------------------
def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else "start"
    os.chdir(ROOT)
    if command == "stop":
        return stop_databases()
    if command not in ("start", "reset", "test"):
        sys.exit(__doc__)
    start_databases()
    if command == "test":
        return run_tests()
    if command == "reset":
        print("This deletes all data in the food_rescue databases and loads the demo data again.")
        if "--yes" not in sys.argv and input("Continue? [y/N] ").strip().lower() != "y":
            return print("Nothing changed.")
        return reset()
    if not database_ready():
        # A separate process, because a connection pool cannot be reopened after closing.
        subprocess.run([sys.executable, __file__, "reset", "--yes"], check=True)
    if listening(WEB_PORT):
        sys.exit(f"Port {WEB_PORT} is already in use. Is the website already running at http://127.0.0.1:{WEB_PORT}?")
    address = f"http://127.0.0.1:{WEB_PORT}"
    print(f"Food Rescue Matcher: {address}   (Ctrl+C to stop)")
    if "--no-browser" not in sys.argv:
        threading.Timer(4, webbrowser.open, [address]).start()
    import uvicorn
    try:
        uvicorn.run("app.main:app", host="127.0.0.1", port=WEB_PORT, log_level="warning")
    except KeyboardInterrupt:
        pass
    finally:
        stop_databases()


if __name__ == "__main__":
    main()
