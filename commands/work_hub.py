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
from services.work_queue import date_label, list_pending, short as _short, work_ref

PAGE_SIZE = 10
logger = logging.getLogger(__name__)


def _load_pending(user_id, *, office_wide, page, overlaps_only=False, staff_filter=None):
    with closing(psycopg2.connect(DATABASE_URL, connect_timeout=15)) as conn:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = '5s'")
            if office_wide:
                staff = staff_filter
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
            return list_pending(cur, staff=staff, limit=PAGE_SIZE + 1,
                                offset=(page - 1) * PAGE_SIZE, overlaps_only=overlaps_only)


async def _show_pending(message, user_id, view, page, *, staff_filter=None):
    office_wide = view in {"office", "review", "staff"}
    try:
        rows = await asyncio.to_thread(
            _load_pending, user_id, office_wide=office_wide, page=page, overlaps_only=view == "review",
            staff_filter=staff_filter,
        )
    except psycopg2.Error as exc:
        logger.warning("Could not load unified Work queue: %s (SQLSTATE %s)",
                       type(exc).__name__, getattr(exc, "pgcode", None) or "unavailable")
        await message.reply_text("The Work queue is unavailable. Try again shortly.")
        return
    if rows is None:
        await message.reply_text("Your staff account is not linked. Use /linkstaff in this private chat.")
        return
    headings = {"office": "📋 OFFICE WORK", "mine": "📋 MY WORK", "review": "⚠️ WORK ASSIGNMENTS TO REVIEW",
                "staff": f"📋 WORK · {_short(staff_filter, 60)}"}
    lines = [headings[view], ""]
    buttons = []
    if view == "review":
        lines.append("These entries share a case number and description but have different assignees.")
        lines.append("Compare them before changing an assignment. No records were changed.")
        lines.append("")
    if not rows:
        lines.append("No possible overlaps found." if view == "review" and page == 1 else
                     "No pending work on this page." if page > 1 else "No pending work.")
    for index, row in enumerate(rows[:PAGE_SIZE], (page - 1) * PAGE_SIZE + 1):
        ref = work_ref(row)
        lines.append(f"{index}. [{ref}] {_short(row['title'], 160, 'Untitled work')}")
        details = [_short(row["case_number"], 48),
                   _short(row["assigned_to"], 32, "Unassigned") if office_wide else "",
                   _short(date_label(row), 48)]
        if row["overlap"]:
            details.append("⚠️ Assignment overlap")
        if any(details):
            lines.append(" · ".join(part for part in details if part))
        if row["kind"] == "task":
            buttons.append([InlineKeyboardButton(
                f"Open {ref} · {_short(row['title'], 30, 'Work')}", callback_data=f"taskdetails:{row['id']}",
            )])
        elif not office_wide:
            buttons.append([InlineKeyboardButton(
                f"Complete {ref} · {_short(row['title'], 30, 'Work')}", callback_data=f"s13:complete:{row['id']}",
            )])
        lines.append("")
    command = f"/work staff {staff_filter} |" if staff_filter else f"/work {view}"
    if page > 1:
        lines.append(f"Previous: {command} {page - 1}")
    if len(rows) > PAGE_SIZE:
        lines.append(f"Next: {command} {page + 1}")
    await message.reply_text("\n".join(lines).rstrip(),
                             reply_markup=InlineKeyboardMarkup(buttons) if buttons else None)


async def work_command(update, context):
    await _dispatch_work(update, context)


async def my_work_alias(update, context):
    await _dispatch_work(update, context, forced_view="mine")


async def office_work_alias(update, context):
    await _dispatch_work(update, context, forced_view="office")


async def staff_work_alias(update, context):
    await _dispatch_work(update, context, forced_view="staff")


async def _dispatch_work(update, context, *, forced_view=None):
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
    args = ([forced_view] if forced_view else []) + list(context.args or [])
    action = args[0].lower() if args else ("help" if supervisor else "mine")
    if action == "mine" or (supervisor and action in {"office", "review"}):
        if len(args) > 2 or (len(args) == 2 and not re.fullmatch(r"[1-9][0-9]{0,3}", args[1])):
            await message.reply_text(f"Use /work {action} or /work {action} PAGE.")
            return
        await _show_pending(message, user.id, action, int(args[1]) if len(args) == 2 else 1)
        return
    if not supervisor:
        await message.reply_text("Use /work to see your pending work.")
        return
    if action == "staff":
        name, separator, number = " ".join(args[1:]).partition("|")
        name, number = name.strip(), number.strip()
        if not name or len(name) > 100 or (separator and not re.fullmatch(r"[1-9][0-9]{0,3}", number)):
            await message.reply_text("Use /work staff NAME or /work staff NAME | PAGE.")
            return
        await _show_pending(message, user.id, action, int(number or 1), staff_filter=name)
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
            "/work review — possible overlapping assignments\n"
            "/work staff NAME — pending work for a staff member\n"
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
