from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from advocate_web import AdvocateWeb
from commands.dashboard import fetch_advocate_diaries_cause_groups
from services.case_intelligence_service import staff_telegram_id
from services.role_intelligence_service import save_file_assignments, file_assignments
from commands.role_intelligence import file_status_keyboard
from services.office_calendar_service import (
    manual_evening_plan,
    scheduled_evening_plan,
    working_saturday_monday_plan,
)
from services.staff_motivation_service import daily_quote

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
PAGE_SIZE = 8
AUTO_BRING_KEYWORDS = (
    "evidence", "evd", "pevd", "p evd", "devidence", "dws", "pws",
    "cross", "cross-examination", "argument", "arguments", "arg",
    "final argument", "final arguments", "consd", "consideration",
    "documents", "record", "reply", "replication"
)
AUTO_SKIP_KEYWORDS = ("appearance", "service", "notice", "summons")
RECIPIENTS = ("Preet", "Priya", "Happy", "Jimmy")


def _target_date():
    return datetime.now(IST).date() + timedelta(days=1)


def _case_count(groups):
    return sum(len(group.get("cases") or []) for group in groups)


def _safe(value, fallback="-"):
    text = str(value or "").strip()
    return text or fallback


def _flatten_cases(groups):
    rows = []
    for group in groups:
        for case in group.get("cases") or []:
            rows.append({
                "case_number": _safe(case.get("case_number"), "Case number not entered"),
                "case_title": _safe(case.get("case_title"), "Title not recorded"),
                "purpose": _safe(case.get("stage") or case.get("purpose"), "Purpose not recorded"),
                "owner": _safe(case.get("owner_name") or case.get("owner"), "Not assigned"),
                "court": _safe(group.get("court_name"), "Court not recorded"),
                "judge": _safe(group.get("judge_name"), "Judge not recorded"),
                "floor": _safe(group.get("floor"), "-"),
                "room": _safe(group.get("room"), "-"),
            })
    return rows



def _normalise(text):
    return " ".join(str(text or "").lower().replace("/", " ").replace("+", " ").split())


def _should_auto_select(case):
    purpose = _normalise(case.get("purpose"))
    if any(word in purpose for word in AUTO_SKIP_KEYWORDS):
        return False
    return any(word in purpose for word in AUTO_BRING_KEYWORDS)


def _apply_auto_selection(state):
    cases = state.get("cases") or []
    selected = {idx for idx, case in enumerate(cases) if _should_auto_select(case)}
    state["selected"] = selected
    state["auto_selected"] = set(selected)
    return selected

def _physical_file_text(groups, target):
    lines = [
        "📁 PHYSICAL FILE PREPARATION",
        f"📅 {target.strftime('%d %b %Y')}",
        f"Hearings on selected court date: {_case_count(groups)}",
        "",
        "Select only the physical files that staff must bring to the evening office.",
        "Use the case-wise buttons below, then press ‘Send selected files’."
    ]
    return "\n".join(lines)


def _selection_store(context, chat_id, target):
    all_states = context.application.bot_data.setdefault("evening_file_selections", {})
    return all_states.setdefault(f"{chat_id}:{target.isoformat()}", {"selected": set(), "auto_selected": set(), "cases": [], "filter": "all"})


def _selection_text(state, target, page=0):
    cases = state.get("cases") or []
    selected = state.get("selected") or set()
    pages = max(1, (len(cases) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * PAGE_SIZE
    end = min(len(cases), start + PAGE_SIZE)
    lines = [
        "☑️ SELECT FILES TO BRING",
        f"📅 {target.strftime('%d %b %Y')}",
        f"Selected: {len(selected)} of {len(cases)}",
        f"Auto-selected: {len(state.get('auto_selected') or set())}",
        f"Page: {page + 1}/{pages}",
        "",
    ]
    for idx in range(start, end):
        case = cases[idx]
        mark = "✅" if idx in selected else "⬜"
        lines.extend([
            f"{mark} {idx + 1}. {case['case_number']}",
            f"   {case['case_title']}",
            f"   {case['court']} | Floor {case['floor']} | Room {case['room']}",
            f"   Purpose: {case['purpose']}",
            "",
        ])
    if not cases:
        lines.append("No hearings were found for tomorrow.")
    return "\n".join(lines).strip()


def _selection_keyboard(state, target, page=0):
    cases = state.get("cases") or []
    selected = state.get("selected") or set()
    pages = max(1, (len(cases) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * PAGE_SIZE
    end = min(len(cases), start + PAGE_SIZE)
    rows = []
    for idx in range(start, end):
        symbol = "✅" if idx in selected else "⬜"
        number = cases[idx]["case_number"]
        title = cases[idx].get("case_title") or "Title not recorded"
        label = f"{symbol} {idx + 1}. {title[:45]} · {number}"[:100]
        rows.append([InlineKeyboardButton(label, callback_data=f"efs:{target.isoformat()}:t:{idx}:{page}")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Previous", callback_data=f"efs:{target.isoformat()}:p:{page - 1}"))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton("Next ➡️", callback_data=f"efs:{target.isoformat()}:p:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([
        InlineKeyboardButton("⭐ Auto select", callback_data=f"efs:{target.isoformat()}:auto:{page}"),
        InlineKeyboardButton("☑ Select all", callback_data=f"efs:{target.isoformat()}:all:{page}"),
    ])
    rows.append([InlineKeyboardButton(
        f"📤 Send {len(selected)} selected files",
        callback_data=f"efs:{target.isoformat()}:send:{page}",
    )])
    rows.append([InlineKeyboardButton("🧹 Clear selection", callback_data=f"efs:{target.isoformat()}:clear:{page}")])
    return InlineKeyboardMarkup(rows)


def _assigned_list_text(cases, selected, target, assigned_by):
    lines = [
        "📁 FILES TO BRING TO EVENING OFFICE",
        f"📅 {target.strftime('%d %b %Y')}",
        f"Assigned by: {assigned_by}",
        f"Total selected files: {len(selected)}",
        "",
    ]
    for serial, idx in enumerate(sorted(selected), 1):
        case = cases[idx]
        lines.extend([
            f"{serial}. {case['case_number']}",
            f"   {case['case_title']}",
            f"   Court: {case['court']}",
            f"   Judge: {case['judge']}",
            f"   Floor {case['floor']} | Room {case['room']}",
            f"   Purpose: {case['purpose']}",
            "",
        ])
    lines.append("Please arrange and bring only the above-selected physical files.")
    return "\n".join(lines).strip()


async def _safe_edit_selection(query, state, target, page):
    """Refresh a selector without treating a repeated no-op tap as a failure."""
    try:
        await query.edit_message_text(
            _selection_text(state, target, page),
            reply_markup=_selection_keyboard(state, target, page),
        )
    except BadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


async def _official_pdf(target):
    pdf_bytes = await asyncio.to_thread(AdvocateWeb().download_day_cases_pdf, target.isoformat())
    path = os.path.join(tempfile.gettempdir(), f"Case-{target.isoformat()}.pdf")
    with open(path, "wb") as handle:
        handle.write(pdf_bytes)
    return path


async def printablecauselist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    target = datetime.now(IST).date()
    if context.args and context.args[0].lower() in ("tomorrow", "tom"):
        target += timedelta(days=1)
    try:
        path = await _official_pdf(target)
    except Exception as exc:
        logger.exception("Official Advocate Diaries PDF download failed")
        await update.effective_message.reply_text(f"⚠️ Official Advocate Diaries cause-list PDF could not be downloaded: {exc}")
        return
    with open(path, "rb") as file_handle:
        await update.effective_message.reply_document(file_handle, filename=os.path.basename(path), caption=f"Official Advocate Diaries cause list — {target.strftime('%d %b %Y')}")


async def eveningdashboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    plan = manual_evening_plan(datetime.now(IST).date())
    await send_evening_dashboard(
        context,
        chat_id=update.effective_chat.id,
        force=True,
        target=plan.target_date,
        plan_heading=plan.heading,
    )


async def filesready(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("Use the case-wise checkboxes in /eveningdashboard and press ‘Send selected files’. The selected list is sent to Preet, Priya, Happy and Jimmy.")


async def evening_file_selection_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    try:
        parts = query.data.split(":")
        date_text = parts[1]
        action = parts[2]
        target = datetime.strptime(date_text, "%Y-%m-%d").date()
    except Exception:
        await query.answer("Invalid selection", show_alert=True)
        return

    state = _selection_store(context, query.message.chat.id, target)
    cases = state.get("cases") or []
    selected = state.setdefault("selected", set())

    if action == "t":
        idx = int(parts[3])
        page = int(parts[4])
        if idx < 0 or idx >= len(cases):
            await query.answer("Case is no longer available", show_alert=True)
            return
        if idx in selected:
            selected.remove(idx)
        else:
            selected.add(idx)
        await _safe_edit_selection(query, state, target, page)
        return

    if action == "p":
        page = int(parts[3])
        await _safe_edit_selection(query, state, target, page)
        return

    if action == "auto":
        page = int(parts[3])
        _apply_auto_selection(state)
        await _safe_edit_selection(query, state, target, page)
        return

    if action == "all":
        page = int(parts[3])
        selected.clear(); selected.update(range(len(cases)))
        state["auto_selected"] = set()
        await _safe_edit_selection(query, state, target, page)
        return

    if action == "clear":
        page = int(parts[3])
        selected.clear()
        state["auto_selected"] = set()
        await _safe_edit_selection(query, state, target, page)
        return

    if action == "send":
        page = int(parts[3])
        if not selected:
            await query.answer("Select at least one file first.", show_alert=True)
            return
        assigned_by = query.from_user.full_name or str(query.from_user.id)
        await asyncio.to_thread(save_file_assignments, target, cases, selected, query.from_user.id, assigned_by)
        saved_rows = await asyncio.to_thread(file_assignments, target)
        selected_numbers = {cases[idx]["case_number"] for idx in selected}
        saved_rows = [row for row in saved_rows if row.get("case_number") in selected_numbers]
        text = _assigned_list_text(cases, selected, target, assigned_by)
        delivered, missing = [], []
        for name in RECIPIENTS:
            telegram_id = await asyncio.to_thread(staff_telegram_id, name)
            if not telegram_id:
                missing.append(name)
                continue
            try:
                for start in range(0, len(text), 3900):
                    await context.bot.send_message(chat_id=telegram_id, text=text[start:start + 3900])
                for row in saved_rows:
                    await context.bot.send_message(
                        chat_id=telegram_id,
                        text=(f"📁 {row['case_number']}\n{row.get('case_title') or ''}\n"
                              f"Court: {row.get('court') or '-'} | Floor {row.get('floor') or '-'} | Room {row.get('room') or '-'}\n"
                              f"Purpose: {row.get('purpose') or '-'}\nStatus: {row.get('status') or 'SELECTED'}"),
                        reply_markup=file_status_keyboard(row),
                    )
                delivered.append(name)
            except Exception:
                logger.exception("Could not send selected file list to %s", name)
                missing.append(name)
        from services.staff_notification_delivery import deliver_staff_whatsapp, file_event_key, staff_whatsapp_status_lines
        from datetime import timedelta
        expires = datetime.combine(target + timedelta(days=1), datetime.min.time(), tzinfo=IST)
        wa_result = await asyncio.to_thread(deliver_staff_whatsapp, text, file_event_key(target, text), None, expires)
        confirmation = f"📁 Selected file list · Telegram sent to: {', '.join(delivered) or 'nobody'}."
        if missing:
            confirmation += f"\n⚠️ Telegram account not linked/reachable: {', '.join(missing)}."
        confirmation += "\n" + "\n".join(staff_whatsapp_status_lines(wa_result))
        await context.bot.send_message(chat_id=query.message.chat.id, text=confirmation)
        await _safe_edit_selection(query, state, target, page)
        return


# Backward-compatible old callback. Existing old dashboard buttons will not crash.
async def evening_file_checkin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("This checklist has been replaced by case-wise file selection.", show_alert=True)


@contextmanager
def _evening_dashboard_stage(stage, target, mode):
    try:
        yield
    except Exception as exc:
        logger.warning(
            "EVENING DASHBOARD FAILED: mode=%s court_date=%s stage=%s error_type=%s",
            mode, target, stage, type(exc).__name__,
        )
        raise


async def send_evening_dashboard(
    context,
    chat_id=None,
    force=False,
    target=None,
    plan_heading=None,
):
    target = target or _target_date()
    plan_heading = plan_heading or "Tomorrow's court preparation"
    mode = "manual" if chat_id is not None else "scheduled"
    with _evening_dashboard_stage("load_cause_list", target, mode):
        groups, source = await asyncio.to_thread(fetch_advocate_diaries_cause_groups, target)
    original_total = _case_count(groups)
    with _evening_dashboard_stage("apply_judge_leave", target, mode):
        from services.judge_leave_service import apply_leave_exclusions
        groups, excluded_cases, leave_entries = await asyncio.to_thread(
            apply_leave_exclusions, groups, target
        )
    total = _case_count(groups)
    with _evening_dashboard_stage("resolve_destination", target, mode):
        raw_destination = chat_id or os.getenv("OFFICE_GROUP_CHAT_ID") or os.getenv("PHYSICAL_FILE_GROUP_CHAT_ID")
        if not raw_destination:
            raise RuntimeError("OFFICE_GROUP_CHAT_ID or PHYSICAL_FILE_GROUP_CHAT_ID is required")
        destination = int(raw_destination)

    async def post(stage, **message):
        with _evening_dashboard_stage(stage, target, mode):
            await context.bot.send_message(chat_id=destination, **message)

    await post(
        "send_heading",
        text=f"📌 {plan_heading}\n📅 Court date: {target.strftime('%d %b %Y')}",
    )
    text = (
        "🌆 EVENING OPERATIONS DASHBOARD\n"
        f"📅 Tomorrow: {target.strftime('%d %b %Y')}\n"
        f"⚖️ Hearings: {total}\n"
        f"👨‍⚖️ Judge-leave exclusions: {len(excluded_cases)}\n"
        f"🔗 Cause-list source: Advocate Diaries {source}\n\n"
        "Select only the files that must be brought to the evening office. "
        "The final selected list will be sent to Preet, Priya, Happy and Jimmy.\n\n"
        "🌙 EVENING REFLECTION\n"
        f"{daily_quote(datetime.now(IST).date(), 'evening')}"
    )
    await post("send_dashboard", text=text)
    if leave_entries:
        leave_names = ", ".join(str(row.get("judge_name") or "-") for row in leave_entries)
        await post(
            "send_judge_leave_notice",
            text=(
                "👨‍⚖️ CONFIRMED JUDGE LEAVE APPLIED\n"
                f"Judges: {leave_names}\n"
                f"Ignored matters: {len(excluded_cases)} of {original_total}\n"
                "Underlying case dates were not changed."
            ),
        )
    await post("send_file_preparation", text=_physical_file_text(groups, target))

    state = _selection_store(context, destination, target)
    state["cases"] = _flatten_cases(groups)
    _apply_auto_selection(state)
    await post(
        "send_file_selection",
        text=_selection_text(state, target, 0),
        reply_markup=_selection_keyboard(state, target, 0),
    )

    pdf_status = "sent"
    try:
        with _evening_dashboard_stage("fetch_official_pdf", target, mode):
            path = await _official_pdf(target)
        with _evening_dashboard_stage("send_official_pdf", target, mode):
            with open(path, "rb") as file_handle:
                await context.bot.send_document(
                    chat_id=destination, document=file_handle, filename=os.path.basename(path),
                    caption="📎 Official Advocate Diaries cause list attached",
                )
    except Exception:
        pdf_status = "unconfirmed"
        await post("send_pdf_warning", text="⚠️ The bot could not confirm delivery of the official Advocate Diaries PDF.")
    print(f"EVENING DASHBOARD COMPLETED: mode={mode} court_date={target} hearings={total} pdf={pdf_status}")


async def evening_dashboard_job(context):
    plan = scheduled_evening_plan(datetime.now(IST).date())
    if not plan:
        print("EVENING DASHBOARD SKIPPED: calendar has no 4:30 PM preparation run")
        return
    await send_evening_dashboard(
        context,
        target=plan.target_date,
        plan_heading=plan.heading,
    )


async def saturday_monday_file_finalization_job(context):
    plan = working_saturday_monday_plan(datetime.now(IST).date())
    if not plan:
        return
    await send_evening_dashboard(
        context,
        target=plan.target_date,
        plan_heading=plan.heading,
    )


def _sunday_destination():
    raw = os.getenv("PHYSICAL_FILE_GROUP_CHAT_ID") or os.getenv("OFFICE_GROUP_CHAT_ID")
    return int(raw) if raw else None


def _sunday_file_summary(rows, target, title, final=False):
    brought = [row for row in rows if str(row.get("status") or "").upper() == "BROUGHT"]
    unresolved = [row for row in rows if str(row.get("status") or "SELECTED").upper() != "BROUGHT"]
    lines = [
        title,
        f"📅 Monday court date: {target.strftime('%d %b %Y')}",
        f"📁 Selected: {len(rows)} · ✅ Arrived: {len(brought)} · ⚠️ Pending: {len(unresolved)}",
        "",
    ]
    if not rows:
        lines.append("No Monday physical files have been selected yet.")
    elif unresolved:
        lines.append("FILES STILL REQUIRING ACTION")
        for row in unresolved:
            status = str(row.get("status") or "SELECTED").replace("_", " ").title()
            lines.append(f"• {row.get('case_number') or '-'} · {status}")
    else:
        lines.append("✅ Every selected Monday file has reached the evening office.")
    if final and unresolved:
        lines.extend(["", "🚨 Monday readiness remains incomplete. Resolve it before 6:00 PM."])
    return "\n".join(lines)


async def sunday_file_arrival_job(context):
    now = datetime.now(IST)
    if now.weekday() != 6:
        return
    destination = _sunday_destination()
    if not destination:
        print("SUNDAY FILE ARRIVAL SKIPPED: no physical-file group configured")
        return
    target = now.date() + timedelta(days=1)
    rows = await asyncio.to_thread(file_assignments, target)
    await context.bot.send_message(
        chat_id=destination,
        text=_sunday_file_summary(rows, target, "📥 SUNDAY 2:00 PM · MONDAY FILE ARRIVAL"),
    )
    for row in rows:
        if str(row.get("status") or "").upper() == "BROUGHT":
            continue
        await context.bot.send_message(
            chat_id=destination,
            text=(
                f"📁 {row.get('case_number') or '-'}\n"
                f"{row.get('case_title') or ''}\n"
                f"Current status: {row.get('status') or 'SELECTED'}"
            ),
            reply_markup=file_status_keyboard(row),
        )


async def sunday_missing_files_escalation_job(context):
    now = datetime.now(IST)
    if now.weekday() != 6:
        return
    destination = _sunday_destination()
    if not destination:
        return
    target = now.date() + timedelta(days=1)
    rows = await asyncio.to_thread(file_assignments, target)
    if any(str(row.get("status") or "").upper() != "BROUGHT" for row in rows):
        await context.bot.send_message(
            chat_id=destination,
            text=_sunday_file_summary(rows, target, "🚨 SUNDAY 5:15 PM · MISSING MONDAY FILES"),
        )


async def sunday_final_file_readiness_job(context):
    now = datetime.now(IST)
    if now.weekday() != 6:
        return
    destination = _sunday_destination()
    if not destination:
        return
    target = now.date() + timedelta(days=1)
    rows = await asyncio.to_thread(file_assignments, target)
    await context.bot.send_message(
        chat_id=destination,
        text=_sunday_file_summary(
            rows, target, "📋 SUNDAY 5:45 PM · FINAL MONDAY READINESS", final=True
        ),
    )
