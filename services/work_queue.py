"""Shared pending work read model. Existing workflows retain their own writes."""

from collections.abc import Mapping
from datetime import date, datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
PENDING = "UPPER(TRIM(COALESCE(status, 'PENDING'))) = 'PENDING'"
AD_SOURCE = "advocate_diaries_work"
WORK_HINT = "Use /work mine for the full list and completion controls."
WHATSAPP_WORK_HINT = "Send MY WORK to view your queue. Use Telegram /work mine for all completion controls."

# Only exact case-number and normalized description matches are flagged. They
# can be independent work, so both entries remain visible until staff review.
QUEUE = f"""
WITH pending_work AS (
    SELECT 'task' AS kind, id, assigned_to, case_number, task AS title,
           due_at, deadline, COALESCE(priority, 'NORMAL') AS priority,
           source_type, CASE WHEN source_type = '{AD_SOURCE}' THEN notes END AS case_title
    FROM tasks WHERE {PENDING}
    UNION ALL
    SELECT 'case' AS kind, id, assigned_to, case_number, title,
           due_date::timestamp AS due_at, NULL AS deadline,
           COALESCE(priority, 'NORMAL') AS priority, 'case_work' AS source_type, NULL AS case_title
    FROM case_works WHERE {PENDING}
), keyed AS (
    SELECT *, LOWER(TRIM(assigned_to)) AS owner_key,
           LOWER(REGEXP_REPLACE(TRIM(case_number), '[[:space:]]+', '', 'g')) AS case_key,
           LOWER(REGEXP_REPLACE(TRIM(title), '[[:space:]]+', ' ', 'g')) AS title_key
    FROM pending_work
), assignment_conflicts AS (
    SELECT case_key, title_key
    FROM keyed
    WHERE case_key <> '' AND title_key <> '' AND owner_key <> ''
    GROUP BY case_key, title_key
    HAVING COUNT(DISTINCT owner_key) > 1
)
SELECT k.kind, k.id, k.assigned_to, k.case_number, k.title,
       k.due_at, k.deadline, k.priority, k.source_type, COALESCE(c.case_title, k.case_title) AS case_title,
       (o.case_key IS NOT NULL AND COALESCE(k.owner_key, '') <> '') AS overlap
FROM keyed k LEFT JOIN assignment_conflicts o USING (case_key, title_key)
LEFT JOIN LATERAL (
    SELECT MIN(NULLIF(TRIM(cases.case_title), '')) AS case_title
    FROM cases
    WHERE k.case_key <> '' AND
          (LOWER(TRIM(cases.case_number)) = LOWER(TRIM(k.case_number)) OR
           LOWER(TRIM(cases.case_id)) = LOWER(TRIM(k.case_number)))
    HAVING COUNT(DISTINCT NULLIF(TRIM(cases.case_title), '')) = 1
) c ON TRUE
"""

FIELDS = ("kind", "id", "assigned_to", "case_number", "title", "due_at",
          "deadline", "priority", "source_type", "case_title", "overlap")


def list_pending(cur, *, staff=None, limit=None, offset=0, overlaps_only=False):
    """Return pending entries; callers enforce the permitted assignee/scope."""
    predicates, params = [], []
    if staff is not None:
        predicates.append("k.owner_key = LOWER(TRIM(%s))")
        params.append(staff)
    if overlaps_only:
        predicates.append("o.case_key IS NOT NULL AND k.owner_key <> ''")
    where = " WHERE " + " AND ".join(predicates) if predicates else ""
    order = """
        ORDER BY CASE UPPER(TRIM(k.priority))
            WHEN 'URGENT' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'LOW' THEN 3 ELSE 2 END,
            k.kind, k.id DESC
    """
    paging = ""
    if limit is not None:
        paging = " LIMIT %s OFFSET %s"
        params.extend((limit, offset))
    cur.execute(QUEUE + where + order + paging, tuple(params))
    return [dict(row) if isinstance(row, Mapping) else dict(zip(FIELDS, row))
            for row in cur.fetchall()]



def has_pending_case_work_match(cur, case_number, title):
    """Keep an apparent case-work duplicate out of automatic assignment."""
    case_number, title = str(case_number or "").strip(), str(title or "").strip()
    if not case_number or not title:
        return False
    cur.execute(f"""
        SELECT 1 FROM case_works
        WHERE {PENDING}
          AND LOWER(REGEXP_REPLACE(TRIM(case_number), '[[:space:]]+', '', 'g')) =
              LOWER(REGEXP_REPLACE(%s, '[[:space:]]+', '', 'g'))
          AND LOWER(REGEXP_REPLACE(TRIM(title), '[[:space:]]+', ' ', 'g')) =
              LOWER(REGEXP_REPLACE(%s, '[[:space:]]+', ' ', 'g'))
        LIMIT 1
    """, (case_number, title))
    return cur.fetchone() is not None


def short(value, limit, fallback=""):
    return " ".join(str(value or "").split())[:limit] or fallback


def work_ref(row):
    return f"{'C' if row['kind'] == 'case' else 'T'}{row['id']}"


def due_value(row):
    # The importer puts the next hearing in the legacy deadline column.
    return row["due_at"] or (None if row["source_type"] == AD_SOURCE else row["deadline"])


def work_day(value):
    if isinstance(value, datetime):
        return value.astimezone(IST).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    raw = str(value or "").strip()
    try:
        return work_day(datetime.fromisoformat(raw))
    except ValueError:
        pass
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y %H:%M", "%d-%m-%Y %I:%M %p"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def date_label(row):
    due = due_value(row)
    if row["kind"] == "case" and isinstance(due, datetime):
        return f"Due: {due:%d %b %Y}"
    if isinstance(due, datetime):
        local = due.astimezone(IST) if due.tzinfo else due
        return f"Due: {local:%d %b %Y %I:%M %p}"
    if due:
        return f"Due: {due}"
    if row["source_type"] == AD_SOURCE and row["deadline"]:
        return f"Hearing: {row['deadline']}"
    return ""
