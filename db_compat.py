"""Small, independently testable SQL compatibility helpers.

This module is deliberately NOT wired into app.py yet. It only converts DB-API
qmark placeholders to psycopg-style %s placeholders while preserving quoted
strings, quoted identifiers, and SQL comments.
"""


def qmark_to_format(sql: str) -> str:
    """Convert unquoted SQL '?' placeholders to '%s'.

    Handles single/double quoted strings and identifiers, doubled quote
    escapes, backslash escapes in single-quoted strings, and SQL line/block
    comments. Raises TypeError for non-string input.
    """
    if not isinstance(sql, str):
        raise TypeError("sql must be a string")

    out = []
    i = 0
    state = "normal"
    while i < len(sql):
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < len(sql) else ""

        if state == "normal":
            if ch == "'":
                state = "single"
                out.append(ch)
            elif ch == '"':
                state = "double"
                out.append(ch)
            elif ch == "-" and nxt == "-":
                state = "line_comment"
                out.extend((ch, nxt))
                i += 1
            elif ch == "/" and nxt == "*":
                state = "block_comment"
                out.extend((ch, nxt))
                i += 1
            elif ch == "?":
                out.append("%s")
            else:
                out.append(ch)
        elif state == "single":
            out.append(ch)
            if ch == "\\" and nxt:
                out.append(nxt)
                i += 1
            elif ch == "'" and nxt == "'":
                out.append(nxt)
                i += 1
            elif ch == "'":
                state = "normal"
        elif state == "double":
            out.append(ch)
            if ch == '"' and nxt == '"':
                out.append(nxt)
                i += 1
            elif ch == '"':
                state = "normal"
        elif state == "line_comment":
            out.append(ch)
            if ch == "\n":
                state = "normal"
        elif state == "block_comment":
            out.append(ch)
            if ch == "*" and nxt == "/":
                out.append(nxt)
                i += 1
                state = "normal"
        i += 1

    if state in ("single", "double", "block_comment"):
        raise ValueError(f"Unterminated SQL {state.replace('_', ' ')}")
    return "".join(out)


class HybridRow:
    """Small row object supporting both SQLite-style integer and named access.

    The Flask application uses both row[0] and row["column"] patterns. This
    adapter primitive is intentionally standalone until the full PostgreSQL
    connection layer and application integration tests are ready.
    """

    def __init__(self, columns, values):
        names = [
            column.name if hasattr(column, "name") else str(column)
            for column in columns
        ]
        values = tuple(values)
        if len(names) != len(values):
            raise ValueError("Column metadata and row values have different lengths.")
        self._names = tuple(names)
        self._values = values
        self._positions = {name: index for index, name in enumerate(self._names)}

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        if isinstance(key, str):
            try:
                return self._values[self._positions[key]]
            except KeyError as exc:
                raise IndexError(f"No such column: {key}") from exc
        raise TypeError("Row indices must be integers or column names.")

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def keys(self):
        return self._names

    def values(self):
        return self._values

    def items(self):
        return tuple(zip(self._names, self._values))

    def get(self, key, default=None):
        try:
            return self[key]
        except (IndexError, TypeError):
            return default

    def as_dict(self):
        return dict(self.items())


class HybridCursor:
    """Wrap a DB-API cursor and return HybridRow objects from fetch methods.

    This adapter is deliberately independent of Flask/app.py. It preserves the
    cursor metadata and rowcount used by existing code while making PostgreSQL
    result rows support both numeric and named indexing.
    """

    def __init__(self, cursor):
        self._cursor = cursor

    @property
    def description(self):
        return self._cursor.description

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def execute(self, sql, params=None):
        query = qmark_to_format(sql)
        if params is None:
            self._cursor.execute(query)
        else:
            self._cursor.execute(query, params)
        return self

    def executemany(self, sql, parameter_sets):
        self._cursor.executemany(qmark_to_format(sql), parameter_sets)
        return self

    def _row(self, values):
        if values is None:
            return None
        return HybridRow(self._cursor.description, values)

    def fetchone(self):
        return self._row(self._cursor.fetchone())

    def fetchmany(self, size=None):
        rows = self._cursor.fetchmany() if size is None else self._cursor.fetchmany(size)
        return [self._row(row) for row in rows]

    def fetchall(self):
        return [self._row(row) for row in self._cursor.fetchall()]

    def __iter__(self):
        for row in self._cursor:
            yield self._row(row)

    def close(self):
        return self._cursor.close()


class HybridConnection:
    """Minimal psycopg connection facade; not a full SQLite replacement."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, params=None):
        cursor = self._connection.cursor()
        return HybridCursor(cursor).execute(sql, params)

    def executemany(self, sql, parameter_sets):
        cursor = self._connection.cursor()
        return HybridCursor(cursor).executemany(sql, parameter_sets)

    def insert_returning_id(self, sql, params=None, id_column="id"):
        """Execute one INSERT and return its generated PostgreSQL identifier.

        Callers must opt in explicitly. Multi-statement SQL and existing
        RETURNING clauses are rejected rather than rewritten ambiguously.
        """
        import re

        if not isinstance(sql, str):
            raise TypeError("sql must be a string")
        if not isinstance(id_column, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", id_column):
            raise ValueError("id_column must be a simple SQL identifier")
        statement = sql.strip()
        if statement.endswith(";"):
            statement = statement[:-1].rstrip()
        if ";" in statement:
            raise ValueError("Only one INSERT statement is supported")
        if not re.match(r"^INSERT\\s+INTO\\b", statement, flags=re.IGNORECASE):
            raise ValueError("insert_returning_id only accepts INSERT INTO statements")
        if re.search(r"\\bRETURNING\\b", statement, flags=re.IGNORECASE):
            raise ValueError("Do not pass a statement that already has RETURNING")
        cursor = self.execute(statement + ' RETURNING "' + id_column + '"', params)
        row = cursor.fetchone()
        if row is None:
            raise RuntimeError("INSERT did not return an identifier")
        return row[0]
    def cursor(self, *args, **kwargs):
        return HybridCursor(self._connection.cursor(*args, **kwargs))

    def commit(self):
        return self._connection.commit()

    def rollback(self):
        return self._connection.rollback()

    def close(self):
        return self._connection.close()

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self._connection.__exit__(exc_type, exc_value, traceback)
