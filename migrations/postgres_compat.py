"""Small, independently tested compatibility helpers for the SQLite-to-PostgreSQL port.

This module deliberately does not open connections or change application behavior.
"""
from __future__ import annotations


def qmark_to_format(statement: str) -> str:
    """Translate SQLite-style ? parameters to psycopg %s outside SQL literals/comments.

    Question marks inside single/double quoted text, -- comments, and /* */ comments
    are preserved verbatim. This is intentionally a narrow lexer, not a SQL parser.
    """
    output = []
    state = "normal"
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
                output.extend((char, nxt))
                i += 1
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
        elif state == "line_comment":
            output.append(char)
            if char == "\n":
                state = "normal"
        elif state == "block_comment":
            output.append(char)
            if char == "*" and nxt == "/":
                output.append(nxt)
                i += 1
                state = "normal"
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


def connect_postgres(database_url: str):
    """Open a psycopg 3 connection with sqlite3.Row-compatible row access."""
    import psycopg

    connection = psycopg.connect(database_url, row_factory=hybrid_row_factory)
    return PostgresConnection(connection)
