"""Create linked office tasks for newly seen Advocate Diaries Works."""
from __future__ import annotations

import asyncio
from contextlib import closing

import psycopg2

from advocate_web import AdvocateWeb
from config import DATABASE_URL
from services.ad_work_service import fetch_works, lock_work_assignments
from services.case_assignment_service import normalize_floor, owner_for_floor

ROUTED_STAFF = {"happy", "preet"}


def _assignee(cur, case_number, has_ownership):
    ownership = None
    if has_ownership:
        cur.execute("""
            SELECT owner_staff, manual_override, source_floor
            FROM case_ownership
            WHERE LOWER(TRIM(case_number)) = LOWER(%s) AND active IS TRUE
            ORDER BY manual_override DESC NULLS LAST, updated_at DESC, id DESC
            LIMIT 1
        """, (case_number,))
        ownership = cur.fetchone()
        if ownership and ownership[1]:
            return ownership[0]
    cur.execute("""
        SELECT floor FROM live_hearings
        WHERE LOWER(TRIM(case_number)) = LOWER(%s) AND NULLIF(TRIM(floor), '') IS NOT NULL
        ORDER BY hearing_date DESC NULLS LAST, updated_at DESC NULLS LAST, id DESC
        LIMIT 1
    """, (case_number,))
    row = cur.fetchone()
    floor = normalize_floor(row[0]) if row else None
    if floor is None and ownership:
        floor = normalize_floor(ownership[2])
    return owner_for_floor(floor)


def _process_pending(cur, records, counts):
    valid_ids = {str(record.work_id).strip() for record in records if record.work_id}
    valid_ids.discard("")
    counts["missing_id"] = sum(not str(record.work_id or "").strip() for record in records)
    if not valid_ids:
        counts["status"] = "no_identifiable_works"
        return
    cur.execute("SELECT EXISTS (SELECT 1 FROM ad_work_auto_assignment_seen)")
    if not cur.fetchone()[0]:
        cur.executemany("INSERT INTO ad_work_auto_assignment_seen (work_id) VALUES (%s)",
                        [(work_id,) for work_id in sorted(valid_ids)])
        counts.update(status="baselined", baseline=len(valid_ids))
        return
    lock_work_assignments(cur)
    cur.execute("SELECT work_id FROM ad_work_auto_assignment_seen WHERE work_id = ANY(%s)", (list(valid_ids),))
    seen = {row[0] for row in cur.fetchall()}
    cur.execute("SELECT to_regclass('case_ownership') IS NOT NULL")
    has_ownership = cur.fetchone()[0]
    cur.execute("""
        SELECT staff_name FROM staff_accounts
        WHERE is_active IS TRUE AND LOWER(TRIM(staff_name)) IN ('happy', 'preet')
        ORDER BY staff_name
    """)
    active = {name.strip().casefold(): name for (name,) in cur.fetchall()}
    for record in records:
        work_id = str(record.work_id or "").strip()
        if not work_id or work_id in seen:
            continue
        description, case_number = record.description.strip(), record.case_number.strip()
        if not description or not any(character.isdigit() for character in case_number):
            counts["review"] += 1
            continue
        cur.execute("""
            SELECT 1 FROM tasks
            WHERE source_type = 'advocate_diaries_work'
              AND (source_work_id = %s OR (
                NULLIF(TRIM(COALESCE(source_work_id, '')), '') IS NULL
                AND LOWER(TRIM(task)) = LOWER(%s)
                AND (NULLIF(TRIM(COALESCE(case_number, '')), '') IS NULL
                     OR LOWER(TRIM(case_number)) = LOWER(%s))
              ))
            LIMIT 1
        """, (work_id, description, case_number))
        if cur.fetchone():
            counts["existing"] += 1
        else:
            owner = (_assignee(cur, case_number, has_ownership) or "").strip().casefold()
            if owner not in ROUTED_STAFF or owner not in active:
                counts["review"] += 1
                continue
            cur.execute("""
                INSERT INTO tasks (case_number, assigned_to, task, deadline, status,
                                   source_type, source_work_id, notes)
                VALUES (%s, %s, %s, %s, 'PENDING', 'advocate_diaries_work', %s, %s)
            """, (case_number, active[owner], description, record.next_hearing or None,
                  work_id, record.case_title or None))
            counts[owner] += 1
        cur.execute("INSERT INTO ad_work_auto_assignment_seen (work_id) VALUES (%s)", (work_id,))
        seen.add(work_id)


def import_new_works():
    counts = dict(status="complete", baseline=0, happy=0, preet=0, existing=0, review=0, missing_id=0)
    with closing(psycopg2.connect(DATABASE_URL, connect_timeout=15)) as conn:
        with conn, conn.cursor() as cur:
            # Fetch inside a separate lock so overlapping jobs cannot baseline an older snapshot.
            cur.execute("SELECT pg_try_advisory_xact_lock(847521, 1)")
            if not cur.fetchone()[0]:
                counts["status"] = "busy"
                return counts
            records, status = fetch_works(AdvocateWeb(), "pending")
            if status != 200:
                counts["status"] = f"source_http_{status}"
                return counts
            cur.execute("""
                CREATE TABLE IF NOT EXISTS ad_work_auto_assignment_seen (
                    work_id TEXT PRIMARY KEY,
                    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            _process_pending(cur, records, counts)
    return counts


async def advocate_diaries_work_assignment_job(_context):
    try:
        counts = await asyncio.to_thread(import_new_works)
        print("AD work auto-assignment: " + " ".join(f"{key}={value}" for key, value in counts.items()))
    except Exception as exc:
        print(f"AD work auto-assignment failed: {type(exc).__name__}")
