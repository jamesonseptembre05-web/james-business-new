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
