"""Settings come from environment variables or the .env file."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path = ROOT / ".env") -> None:
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator and not key.lstrip().startswith("#"):
                os.environ.setdefault(key.strip(), value.strip())


load_env()
POSTGRES_DSN = os.environ.get("POSTGRES_DSN", "")
MONGO_URI = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27018")
MONGO_DB = os.environ.get("MONGO_DB", "food_rescue")
