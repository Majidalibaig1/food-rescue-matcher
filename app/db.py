"""Connections to both databases."""
import gridfs
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pymongo import MongoClient

from . import config

pool = ConnectionPool(
    config.POSTGRES_DSN, min_size=2, max_size=20, open=False, kwargs={"row_factory": dict_row})
mongo = MongoClient(config.MONGO_URI, tz_aware=True, serverSelectionTimeoutMS=5000, connect=False)
documents = mongo[config.MONGO_DB]


def image_store() -> gridfs.GridFS:
    return gridfs.GridFS(documents, collection="food_images")
