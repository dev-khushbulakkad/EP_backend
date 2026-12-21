"""PostgreSQL connection helper returning dict-style rows."""

import psycopg
from psycopg.rows import dict_row

from config import Config


def get_db(database_url: str | None = None) -> psycopg.Connection:
    """Open a PostgreSQL connection configured with dict_row row factory."""
    dsn = database_url or Config.DATABASE_URL
    return psycopg.connect(dsn, row_factory=dict_row)
