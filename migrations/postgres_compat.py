"""Small, independently tested compatibility helpers for the SQLite-to-PostgreSQL port.

This module deliberately does not open connections or change application behavior.
"""
from __future__ import annotations


def qmark_to_format(statement: str) -> str:
    """Translate SQLite-style ? parameters outside SQL literals/comments.

    Handles ordinary and dollar-quoted strings, quoted identifiers, line comments,
    and nested PostgreSQL block comments. This remains a narrow adapter for the
    application's qmark SQL; PostgreSQL JSON '?' operators must not be passed
    through this translator as if they were parameter markers.
    """
    output = []
    state = "normal"
    dollar_delimiter = None
    block_depth = 0
    i = 0

    while i < len(statement):
        char = statement[i]
        nxt = statement[i + 1] if i + 1 < len(statement) else ""

        if state == "normal":
            if char == "'":
                state = "single"
                output.append(char)
            elif char == '"':
                state = "double"
                output.append(char)
            elif char == "-" and nxt == "-":
                state = "line_comment"
                output.extend((char, nxt))
                i += 1
            elif char == "/" and nxt == "*":
                state = "block_comment"
                block_depth = 1
                output.extend((char, nxt))
                i += 1
            elif char == "$":
                # PostgreSQL dollar quote: $$...$$ or $tag$...$tag$.
                j = i + 1
                while j < len(statement) and (
                    statement[j].isalnum() or statement[j] == "_"
                ):
                    j += 1
                if j < len(statement) and statement[j] == "$":
                    tag = statement[i + 1:j]
                    if not tag or (tag[0].isalpha() or tag[0] == "_"):
                        dollar_delimiter = statement[i:j + 1]
                        output.append(dollar_delimiter)
                        i = j
                        state = "dollar"
                    else:
                        output.append(char)
                else:
                    output.append(char)
            elif char == "?":
                output.append("%s")
            else:
                output.append(char)
        elif state == "single":
            output.append(char)
            if char == "'" and nxt == "'":
                output.append(nxt)
                i += 1
            elif char == "'":
                state = "normal"
        elif state == "double":
            output.append(char)
            if char == '"' and nxt == '"':
                output.append(nxt)
                i += 1
            elif char == '"':
                state = "normal"
        elif state == "dollar":
            if statement.startswith(dollar_delimiter, i):
                output.append(dollar_delimiter)
                i += len(dollar_delimiter) - 1
                state = "normal"
                dollar_delimiter = None
            else:
                output.append(char)
        elif state == "line_comment":
            output.append(char)
            if char == "\n":
                state = "normal"
        elif state == "block_comment":
            if char == "/" and nxt == "*":
                output.extend((char, nxt))
                block_depth += 1
                i += 1
            elif char == "*" and nxt == "/":
                output.extend((char, nxt))
                block_depth -= 1
                i += 1
                if block_depth == 0:
                    state = "normal"
            else:
                output.append(char)
        i += 1
    return "".join(output)


class HybridRow:
    """sqlite3.Row-like access: both row[0] and row['column_name'] work."""

    __slots__ = ("_values", "_names", "_positions")

    def __init__(self, names, values):
        self._names = tuple(names)
        self._values = tuple(values)
        positions = {}
        for index, name in enumerate(self._names):
            positions.setdefault(name, index)
        self._positions = positions

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._values[key]
        try:
            return self._values[self._positions[key]]
        except KeyError:
            raise IndexError(f"No item with that key: {key}") from None

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def keys(self):
        return list(self._names)


def hybrid_row_factory(cursor):
    """Return a psycopg row factory compatible with sqlite3.Row access patterns."""
    names = [column.name for column in cursor.description]
    return lambda values: HybridRow(names, values)


class PostgresConnection:
    """Expose the small sqlite3 connection surface currently used by app.py."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, statement, parameters=()):
        return self._connection.execute(qmark_to_format(statement), parameters)

    def executemany(self, statement, parameter_rows):
        cursor = self._connection.cursor()
        cursor.executemany(qmark_to_format(statement), parameter_rows)
        return cursor

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self._connection.__exit__(exc_type, exc_value, traceback)

    def __getattr__(self, name):
        return getattr(self._connection, name)


def integrity_error_types(sqlite_error_type, postgres_error_type=None):
    """Return integrity-error classes supported by the active DB drivers.

    The optional argument keeps this helper testable without installing psycopg.
    SQLite remains usable when the PostgreSQL driver is not installed.
    """
    if postgres_error_type is None:
        try:
            import psycopg
        except ImportError:
            return (sqlite_error_type,)
        postgres_error_type = psycopg.IntegrityError
    return (sqlite_error_type, postgres_error_type)


def connect_postgres(database_url: str):
    """Open a psycopg 3 connection with sqlite3.Row-compatible row access."""
    import psycopg

    connection = psycopg.connect(database_url, row_factory=hybrid_row_factory)
    return PostgresConnection(connection)


def validate_database_backend(backend: str) -> str:
    """Fail closed until the full application PostgreSQL path is implemented.

    This prevents a premature environment toggle from silently creating or
    using a local SQLite database while an operator believes PostgreSQL is live.
    """
    normalized = (backend or "sqlite").strip().lower()
    if normalized == "sqlite":
        return normalized
    if normalized == "postgres":
        raise RuntimeError(
            "PostgreSQL is not enabled yet: complete and verify the application "
            "database adapter and migration before setting DB_BACKEND=postgres."
        )
    raise ValueError(
        f"Unsupported DB_BACKEND {normalized!r}; expected 'sqlite' or 'postgres'."
    )
