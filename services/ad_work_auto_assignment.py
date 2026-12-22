"""Route pending Advocate Diaries work to the verified hearing floor."""
from __future__ import annotations

import asyncio
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
import re

import psycopg2

from advocate_web import AdvocateWeb
from config import DATABASE_URL
from services.ad_work_service import fetch_works, lock_work_assignments
from services.case_assignment_service import normalize_floor, owner_for_floor
from services.work_queue import has_pending_case_work_match

ROUTED_STAFF = {"happy", "preet"}


def _normal(value):
    return " ".join(str(value or "").split()).lower()


def local_work_key(case_number, case_title, description):
    """A local duplicate guard only; never send this value back to Advocate Diaries."""
    number, title, description = re.sub(r"\s+", "", _normal(case_number)), _normal(case_title), _normal(description)
    if not title or not description:
        return None
    payload = json.dumps([number, title, description], ensure_ascii=False, separators=(",", ":"))
    return "local:" + sha256(payload.encode("utf-8")).hexdigest()


def source_keys(records):
    keys = [local_work_key(r.case_number, r.case_title, r.description) for r in records]
    return Counter(keys)


def ensure_work_links(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ad_work_auto_assignment_seen (
            work_id TEXT PRIMARY KEY,
            recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    cur.execute("""
        SELECT 1 FROM pg_attribute
        WHERE attrelid = to_regclass('ad_work_auto_assignment_seen')
          AND attname = 'task_id' AND NOT attisdropped
    """)
    if cur.fetchone() is None:
        cur.execute("ALTER TABLE ad_work_auto_assignment_seen ADD COLUMN IF NOT EXISTS task_id INTEGER")


def _resolve_case_floor(cur, record):
    number = re.sub(r"\s+", "", _normal(record.case_number))
    title = _normal(record.case_title)
    if not title:
        return None
    cur.execute("""
        SELECT case_number, hearing_date, floor
        FROM live_hearings
        WHERE LOWER(REGEXP_REPLACE(TRIM(case_title), '[[:space:]]+', ' ', 'g')) = %s
          AND (%s = '' OR LOWER(REGEXP_REPLACE(TRIM(case_number), '[[:space:]]+', '', 'g')) = %s)
        ORDER BY hearing_date DESC, id DESC
        LIMIT 51
    """, (title, number, number))
    rows = cur.fetchall()
    if not rows or len(rows) >= 51:
        return None
    dockets = {re.sub(r"\s+", "", _normal(row[0])) for row in rows}
    if len(dockets) != 1 or not any(ch.isdigit() for ch in next(iter(dockets))):
        return None
    latest_date = rows[0][1]
    floors = {normalize_floor(r[2]) for r in rows if r[1] == latest_date} - {None}
    stated = {
        normalize_floor(match)
        for match in re.findall(r"^\s*(?:Court\s+)?Floor\s*:\s*(-?\d+)\s*$",
                                getattr(record, "case_details", ""), re.I | re.M)
    } - {None}
    if len(floors | stated) != 1:
        return None
    return rows[0][0].strip(), (floors | stated).pop()


def find_linked_task(cur, work_id, local_key, description, case_number):
    cur.execute("""
        SELECT t.id, t.assigned_to,
               COALESCE(t.source_work_id = %s, FALSE)
               OR EXISTS (
                   SELECT 1 FROM ad_work_auto_assignment_seen link
                   WHERE link.work_id = %s AND link.task_id = t.id
               ) AS verified
        FROM tasks t
        WHERE t.source_type = 'advocate_diaries_work' AND (
            t.source_work_id = %s
            OR t.id = (SELECT task_id FROM ad_work_auto_assignment_seen WHERE work_id = %s)
            OR (
                NULLIF(TRIM(COALESCE(t.source_work_id, '')), '') IS NULL
                AND LOWER(REGEXP_REPLACE(TRIM(t.task), '[[:space:]]+', ' ', 'g')) = %s
                AND (
                    NULLIF(TRIM(COALESCE(t.case_number, '')), '') IS NULL
                    OR LOWER(REGEXP_REPLACE(TRIM(t.case_number), '[[:space:]]+', '', 'g')) = %s
                )
            )
        )
        ORDER BY verified DESC, t.id
        LIMIT 1
    """, (work_id, local_key, work_id, local_key, _normal(description),
          re.sub(r"\s+", "", _normal(case_number))))
    return cur.fetchone()


def link_local_task(cur, key, task_id):
    if key:
        cur.execute("""
            INSERT INTO ad_work_auto_assignment_seen (work_id, task_id) VALUES (%s, %s)
            ON CONFLICT (work_id) DO UPDATE SET task_id = EXCLUDED.task_id
            WHERE ad_work_auto_assignment_seen.task_id IS NULL
        """, (key, task_id))


def _process_pending(cur, records, counts):
    counts["missing_id"] = sum(not r.work_id for r in records)
    lock_work_assignments(cur)
    ensure_work_links(cur)
    counts_by_key = source_keys(records)
    keys = {str(r.work_id) for r in records if r.work_id}
    keys.update(key for key in counts_by_key if key and counts_by_key[key] == 1)
    if not keys:
        counts.update(status="no_identifiable_works", review=len(records))
        return
    cur.execute("SELECT work_id FROM ad_work_auto_assignment_seen WHERE work_id = ANY(%s)", (list(keys),))
    seen = {row[0] for row in cur.fetchall()}
    cur.execute("""
        SELECT staff_name FROM staff_accounts
        WHERE is_active IS TRUE AND LOWER(TRIM(staff_name)) IN ('happy', 'preet')
        ORDER BY staff_name
    """)
    active = {_normal(name): name for (name,) in cur.fetchall()}
    for record in records:
        work_id = str(record.work_id).strip() if record.work_id else None
        local_key = local_work_key(record.case_number, record.case_title, record.description)
        if local_key and counts_by_key[local_key] != 1:
            local_key = None
        key = work_id or local_key
        if not key or not record.description.strip():
            counts["review"] += 1
            continue
        if key in seen or (local_key and local_key in seen):
            continue
        case = _resolve_case_floor(cur, record)
        if case is None:
            counts["review"] += 1
            continue
        case_number, floor = case
        linked = find_linked_task(cur, work_id, local_key, record.description, case_number)
        if linked:
            if not linked[2]:
                counts["review"] += 1
                continue
            task_id = linked[0]
            counts["existing"] += 1
        else:
            owner = _normal(owner_for_floor(floor))
            if (owner not in ROUTED_STAFF or owner not in active
                    or has_pending_case_work_match(cur, case_number, record.description)):
                counts["review"] += 1
                continue
            cur.execute("""
                INSERT INTO tasks (case_number, assigned_to, task, deadline, status,
                                   source_type, source_work_id, notes)
                VALUES (%s, %s, %s, %s, 'PENDING', 'advocate_diaries_work', %s, %s)
                RETURNING id
            """, (case_number, active[owner], record.description, record.next_hearing or None,
                  work_id, record.case_title))
            task_id = cur.fetchone()[0]
            counts[owner] += 1
        for marker in {key, local_key} - {None}:
            link_local_task(cur, marker, task_id)
            seen.add(marker)


def import_new_works():
    counts = dict(status="complete", happy=0, preet=0, existing=0, review=0, missing_id=0)
    with closing(psycopg2.connect(DATABASE_URL, connect_timeout=15)) as conn:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_xact_lock(847521, 1)")
            if not cur.fetchone()[0]:
                counts["status"] = "busy"
                return counts
            records, status = fetch_works(AdvocateWeb(), "pending")
            if status != 200:
                counts["status"] = f"source_http_{status}"
                return counts
            _process_pending(cur, records, counts)
    return counts


async def advocate_diaries_work_assignment_job(_context):
    try:
        counts = await asyncio.to_thread(import_new_works)
        print("AD work auto-assignment: " + " ".join(f"{key}={value}" for key, value in counts.items()))
    except Exception as exc:
        print(f"AD work auto-assignment failed: {type(exc).__name__}")
