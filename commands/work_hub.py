"""One private Telegram entry point for staff assignments and pending work."""
from __future__ import annotations

import asyncio
import logging
import re
from contextlib import closing

import psycopg2
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ChatType

from config import DATABASE_URL
from services.access_policy import ROLE_RANK, resolve_identity

PAGE_SIZE = 10
logger = logging.getLogger(__name__)


def _load_pending(user_id, *, office_wide, page):
    with closing(psycopg2.connect(DATABASE_URL, connect_timeout=15)) as conn:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = '5s'")
            if office_wide:
                staff = None
            else:
                cur.execute("""
                    SELECT staff_name FROM staff_accounts
                    WHERE telegram_user_id = %s AND is_active IS TRUE
                    LIMIT 1
                """, (user_id,))
                row = cur.fetchone()
                if not row or not (row[0] or "").strip():
                    return None
                staff = row[0].strip()
            cur.execute("""
                WITH pending AS (
                    SELECT 'task' AS kind, id, assigned_to, case_number, task AS title,
                           CASE WHEN due_at IS NOT NULL
                                    THEN 'Due: ' || TO_CHAR(due_at, 'DD Mon YYYY HH12:MI AM')
                                WHEN NULLIF(TRIM(deadline), '') IS NULL THEN NULL
                                WHEN source_type = 'advocate_diaries_work' THEN 'Hearing: ' || deadline
                                ELSE 'Due: ' || deadline END AS due, priority
                    FROM tasks WHERE UPPER(COALESCE(status, 'PENDING')) = 'PENDING'
                    UNION ALL
                    SELECT 'case' AS kind, id, assigned_to, case_number, title,
                           'Due: ' || TO_CHAR(due_date, 'DD Mon YYYY') AS due, priority
                    FROM case_works WHERE UPPER(COALESCE(status, 'PENDING')) = 'PENDING'
                )
                SELECT kind, id, assigned_to, case_number, title, due, priority
                FROM pending
                WHERE (%s::text IS NULL OR LOWER(TRIM(assigned_to)) = LOWER(%s))
                ORDER BY CASE UPPER(COALESCE(priority, 'NORMAL'))
                    WHEN 'URGENT' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'NORMAL' THEN 2 ELSE 3 END,
                    kind, id DESC
                LIMIT %s OFFSET %s
            """, (staff, staff, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE))
            return cur.fetchall()


def _short(value, length, fallback=""):
    return " ".join(str(value or "").split())[:length] or fallback


async def _show_pending(message, user_id, view, page):
    office_wide = view == "office"
    try:
        rows = await asyncio.to_thread(_load_pending, user_id, office_wide=office_wide, page=page)
    except psycopg2.Error:
        logger.warning("Could not load unified Work queue")
        await message.reply_text("The Work queue is unavailable. Try again shortly.")
        return
    if rows is None:
        await message.reply_text("Your staff account is not linked. Use /linkstaff in this private chat.")
        return
    lines = ["📋 OFFICE WORK" if office_wide else "📋 MY WORK", ""]
    buttons = []
    if not rows:
        lines.append("No pending work on this page." if page > 1 else "No pending work.")
    for index, (kind, ref, owner, case_no, title, due, _priority) in enumerate(
        rows[:PAGE_SIZE], (page - 1) * PAGE_SIZE + 1,
    ):
        lines.append(f"{index}. {_short(title, 160, 'Untitled work')}")
        details = [_short(case_no, 48), _short(owner, 32, "Unassigned") if office_wide else "",
                   _short(due, 36)]
        if any(details):
            lines.append(" · ".join(part for part in details if part))
        if kind == "task":
            buttons.append([InlineKeyboardButton(
                f"Open {index} · {_short(title, 30, 'Work')}", callback_data=f"taskdetails:{ref}",
            )])
        elif not office_wide:
            buttons.append([InlineKeyboardButton(
                f"Complete {index} · {_short(title, 30, 'Work')}", callback_data=f"s13:complete:{ref}",
            )])
        lines.append("")
    if page > 1:
        lines.append(f"Previous: /work {view} {page - 1}")
    if len(rows) > PAGE_SIZE:
        lines.append(f"Next: /work {view} {page + 1}")
    await message.reply_text("\n".join(lines).rstrip(),
                             reply_markup=InlineKeyboardMarkup(buttons) if buttons else None)


async def work_command(update, context):
    message, user, chat = update.effective_message, update.effective_user, update.effective_chat
    if not message:
        return
    if not user or not chat or chat.type != ChatType.PRIVATE:
        await message.reply_text("Open /work in your private chat with the bot.")
        return
    identity = await asyncio.to_thread(resolve_identity, user.id)
    if ROLE_RANK[identity.level] < ROLE_RANK["staff"]:
        await message.reply_text("Work is available to linked staff. Use /linkstaff in this private chat.")
        return
    supervisor = ROLE_RANK[identity.level] >= ROLE_RANK["supervisor"]
    args = list(context.args or [])
    action = args[0].lower() if args else ("help" if supervisor else "mine")
    if action == "mine" or (supervisor and action == "office"):
        if len(args) > 2 or (len(args) == 2 and not re.fullmatch(r"[1-9][0-9]{0,3}", args[1])):
            await message.reply_text(f"Use /work {action} or /work {action} PAGE.")
            return
        await _show_pending(message, user.id, action, int(args[1]) if len(args) == 2 else 1)
        return
    if not supervisor:
        await message.reply_text("Use /work to see your pending work.")
        return
    from commands.works import assigntask, assignwork, work_details, works
    if action == "unassigned" and len(args) == 1:
        await works(update, context, unassigned_only=True)
        return
    if action == "completed" and len(args) == 1:
        await works(update, context)
        return
    if action == "item" and len(args) == 2 and args[1].isascii() and args[1].isdigit():
        handler, values, map_key = work_details, args[1:], "unassigned_works_map"
    elif action == "assign" and len(args) >= 3:
        handler, values, map_key = assignwork, args[1:], "unassigned_works_map"
    elif action == "new" and len(args) >= 3:
        handler, values, map_key = assigntask, args[1:], None
    elif action.isascii() and action.isdigit() and len(args) == 1:
        handler, values, map_key = work_details, args, "works_map"
    else:
        await message.reply_text(
            "📋 WORK\n\n"
            "/work office — all pending office work\n"
            "/work mine — work assigned to you\n"
            "/work unassigned — Advocate Diaries entries not yet assigned\n\n"
            "From the unassigned list:\n"
            "/work item NUMBER — view an item\n"
            "/work assign STAFF NUMBER — assign an item\n"
            "/work new STAFF DESCRIPTION — create and assign other office work"
        )
        return
    original_args = context.args
    try:
        context.args = values
        if map_key is None:
            await handler(update, context)
        else:
            await handler(update, context, map_key=map_key)
    finally:
        context.args = original_args
