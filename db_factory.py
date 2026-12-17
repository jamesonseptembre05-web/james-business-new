"""Explicit database connection constructors for staged migration work.

This module is not imported by app.py. SQLite remains the application's
runtime database until a separately reviewed integration is completed.
"""
import sqlite3

from db_compat import HybridConnection


def connect_sqlite(database_path):
    """Open SQLite with the row behavior expected by the current Flask app."""
    connection = sqlite3.connect(str(database_path))
    connection.row_factory = sqlite3.Row
    return connection


def connect_postgresql(dsn, *, connect_factory=None):
    """Open PostgreSQL only when a caller explicitly supplies a DSN.

    The DSN is never read from environment variables, logged, or persisted here.
    A factory injection keeps tests isolated from real databases.
    """
    if not isinstance(dsn, str) or not dsn.strip():
        raise ValueError("A non-empty PostgreSQL DSN is required")
    if connect_factory is None:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL support requires the psycopg package"
            ) from exc
        connect_factory = psycopg.connect
    raw_connection = connect_factory(dsn)
    return HybridConnection(raw_connection)


def create_connection(*, backend, database_path=None, postgres_dsn=None,
                      postgres_connect_factory=None):
    """Create an explicitly selected connection; never auto-switch backends."""
    if backend == "sqlite":
        if database_path is None:
            raise ValueError("database_path is required for SQLite")
        if postgres_dsn is not None:
            raise ValueError("Do not provide a PostgreSQL DSN for SQLite")
        return connect_sqlite(database_path)
    if backend == "postgresql":
        if database_path is not None:
            raise ValueError("Do not provide a SQLite path for PostgreSQL")
        return connect_postgresql(
            postgres_dsn, connect_factory=postgres_connect_factory
        )
    raise ValueError("backend must be exactly 'sqlite' or 'postgresql'")
