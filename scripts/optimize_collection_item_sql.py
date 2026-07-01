#!/usr/bin/env python3
"""
Optimize collection_item INSERT SQL:
1. Merge multiple INSERT statements into batched multi-row INSERT (fixes 1064 near line 2)
2. Normalize SQL string escaping (use '' instead of \\')
3. Validate and repair JSON columns (actions, material_ids)
4. Wrap in transaction

Usage:
  python3 scripts/optimize_collection_item_sql.py input.sql > output.sql
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

COLUMNS = (
    "`id`,`name`,`name_en`,`level1_scene_id`,`level2_scene_id`,"
    "`material_ids`,`actions`,`description`,`description_en`,"
    "`create_at`,`update_at`,`tenant`"
)

INSERT_RE = re.compile(
    r"INSERT\s+INTO\s+`collection_item`\s*\([^)]+\)\s*VALUES\s*\((.*)\)\s*;",
    re.IGNORECASE | re.DOTALL,
)


def split_sql_values(values_str: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    in_string = False
    escape = False

    for i, char in enumerate(values_str):
        if escape:
            current.append(char)
            escape = False
            continue

        if in_string:
            if char == "\\":
                escape = True
                current.append(char)
            elif char == "'":
                if i + 1 < len(values_str) and values_str[i + 1] == "'":
                    current.append("''")
                    continue
                in_string = False
                current.append(char)
            else:
                current.append(char)
            continue

        if char == "'":
            in_string = True
            current.append(char)
        elif char == ",":
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)

    if current:
        parts.append("".join(current).strip())
    return parts


def unquote_sql_string(raw: str) -> str | None:
    raw = raw.strip()
    if raw.lower() == "null":
        return None
    if raw.startswith("'") and raw.endswith("'"):
        inner = raw[1:-1]
        inner = inner.replace("''", "'")
        inner = inner.replace("\\'", "'")
        inner = inner.replace('\\"', '"')
        inner = inner.replace("\\\\", "\\")
        return inner
    return raw


def quote_sql_string(value: str | None) -> str:
    if value is None:
        return "NULL"
    escaped = (
        str(value)
        .replace("\\", "\\\\")
        .replace("'", "''")
    )
    return f"'{escaped}'"


def repair_json_text(raw: str) -> str:
    """Fix common JSON issues found in the source data."""
    fixed = raw
    # Double-quote artifacts after period: ...clothing.""}
    fixed = re.sub(r'\.""\s*}', '."}', fixed)
    fixed = re.sub(r'\.""\s*,', '.",', fixed)
    # Trailing escaped quote artifacts: ...\""} or ...\\""}
    fixed = re.sub(r'\.\\""\s*}', '."}', fixed)
    fixed = re.sub(r'\.\\""\s*,', '.",', fixed)
    fixed = re.sub(r'\\""\s*}', '"}', fixed)
    fixed = re.sub(r'\\""\s*,', '",', fixed)
    fixed = re.sub(r'\\"\s*}', '"}', fixed)
    fixed = re.sub(r'\\"\s*,', '",', fixed)
    fixed = re.sub(r'\\"\s*$', '', fixed)
    return fixed


def normalize_json_field(raw: str | None, field_name: str, row_id: str) -> str:
    if raw is None or raw.strip() == "":
        return "NULL"

    candidates = [raw, repair_json_text(raw)]
    last_error: json.JSONDecodeError | None = None

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            normalized = json.dumps(parsed, ensure_ascii=False, separators=(",", ": "))
            return quote_sql_string(normalized)
        except json.JSONDecodeError as exc:
            last_error = exc

    raise ValueError(
        f"Invalid JSON in {field_name} for id={row_id}: {last_error}"
    )


def parse_insert(statement: str) -> dict[str, Any]:
    match = INSERT_RE.search(statement)
    if not match:
        raise ValueError("Could not parse INSERT statement")

    parts = split_sql_values(match.group(1))
    if len(parts) != 12:
        raise ValueError(f"Expected 12 columns, got {len(parts)}")

    row_id = unquote_sql_string(parts[0]) or parts[0]
    return {
        "id": parts[0].strip(),
        "name": quote_sql_string(unquote_sql_string(parts[1])),
        "name_en": quote_sql_string(unquote_sql_string(parts[2])),
        "level1_scene_id": parts[3].strip(),
        "level2_scene_id": parts[4].strip(),
        "material_ids": normalize_json_field(
            unquote_sql_string(parts[5]), "material_ids", str(row_id)
        ),
        "actions": normalize_json_field(
            unquote_sql_string(parts[6]), "actions", str(row_id)
        ),
        "description": quote_sql_string(unquote_sql_string(parts[7])),
        "description_en": quote_sql_string(unquote_sql_string(parts[8])),
        "create_at": parts[9].strip(),
        "update_at": parts[10].strip(),
        "tenant": quote_sql_string(unquote_sql_string(parts[11])),
    }


def render_row(row: dict[str, Any]) -> str:
    return (
        f"({row['id']},{row['name']},{row['name_en']},"
        f"{row['level1_scene_id']},{row['level2_scene_id']},"
        f"{row['material_ids']},{row['actions']},"
        f"{row['description']},{row['description_en']},"
        f"{row['create_at']},{row['update_at']},{row['tenant']})"
    )


def chunk(items: list[str], size: int) -> list[list[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def main() -> int:
    sql_text = sys.stdin.read()
    statements = [
        stmt.strip()
        for stmt in re.split(r";\s*", sql_text)
        if stmt.strip().upper().startswith("INSERT")
    ]

    rows: list[dict[str, Any]] = []
    errors: list[str] = []

    for index, statement in enumerate(statements, start=1):
        try:
            rows.append(parse_insert(statement + ";"))
        except ValueError as exc:
            errors.append(f"Statement #{index}: {exc}")

    if errors:
        for err in errors:
            print(f"-- ERROR: {err}", file=sys.stderr)
        return 1

    print("-- Optimized collection_item import")
    print("-- Generated by scripts/optimize_collection_item_sql.py")
    print("SET NAMES utf8mb4;")
    print("START TRANSACTION;")
    print()

    for batch_index, batch in enumerate(chunk([render_row(r) for r in rows], 50)):
        if batch_index:
            print()
        print(
            f"INSERT INTO `collection_item` ({COLUMNS}) VALUES"
        )
        print(",\n".join(batch) + ";")

    print("COMMIT;")
    print(f"-- Total rows: {len(rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
