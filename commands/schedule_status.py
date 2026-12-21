"""Read-only view of the bot's registered jobs and upcoming scheduler times."""

import asyncio
import logging
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from telegram.constants import ChatType

from services.access_policy import resolve_identity
from services.ecourts_backup_service import (
    backup_source_modified_times,
    latest_scheduled_backup_run,
    latest_scheduled_hearing_date_changes,
    recent_scheduled_backup_runs,
)

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
JOB_LABELS = {
    "ecourts_drive_backup_reconciliation_next_day_1005": "eCourts Drive sync (next day)",
    "daily_ad_mobile_sync_v3_845am": "Advocate Diaries sync",
    "morning_dashboard_1005am": "Morning Dashboard",
    "whatsapp_staff_morning_1005am": "WhatsApp staff morning brief",
    "ecourts_drive_order_inbox": "eCourts Drive order inbox",
}


def _job_label(name):
    if name in JOB_LABELS:
        return JOB_LABELS[name]
    label = re.sub(r"_\d{1,4}(?:am|pm)?$", "", name)
    return label.replace("_", " ").capitalize()[:80]


def _snapshot(job):
    # Telegram's next_t is not available until its scheduler starts.
    next_run = getattr(job, "next_t", None)
    if next_run is not None and next_run.utcoffset() is None:
        next_run = None
    return job.name, next_run


def _render_schedule(jobs, *, sync_lines=(), only_date=None):
    rows = [_snapshot(job) for job in jobs if not job.removed]
    if not rows:
        return ["\n".join(["No scheduled jobs are registered in the running bot.", "", *sync_lines]).rstrip()]

    def order(row):
        name, next_run = row
        return (
            next_run is None,
            next_run.astimezone(timezone.utc).timestamp() if next_run else float("inf"),
            name,
        )

    registered_count = len(rows)
    if only_date is not None:
        rows = [
            (name, next_run) for name, next_run in rows
            if next_run is not None and next_run.astimezone(IST).date() == only_date
        ]
        title = f"📅 {only_date:%a, %d %b %Y} · {len(rows)} upcoming today"
    else:
        title = f"📅 Scheduled jobs · {registered_count} registered"

    lines = [title, ""]
    if sync_lines:
        lines.extend([*sync_lines, ""])
    lines.append("Next scheduled times (IST)")
    if not rows:
        lines.append("No more jobs are scheduled for today.")
    previous_day = only_date.strftime("%a, %d %b %Y") if only_date is not None else None
    for name, next_run in sorted(rows, key=order):
        if next_run is None:
            day = "No next time available"
            entry = _job_label(name)
        else:
            local = next_run.astimezone(IST)
            day = local.strftime("%a, %d %b %Y")
            entry = f"{local:%I:%M %p} — {_job_label(name)}"
        if day != previous_day:
            lines.extend(["", day])
            previous_day = day
        lines.append(f"• {entry}")
    lines.extend([
        "",
        "Use /schedule for all jobs." if only_date is not None else "Use /schedule today for the rest of today.",
        "Use /schedule imports for recent results, /schedule dates for hearing date changes, "
        "or /schedule sources for Drive file timestamps.",
        "The upcoming times do not indicate completed runs. Some jobs skip days or require a feature to be enabled.",
    ])

    messages = []
    page = ""
    for line in lines:
        if len(page) + len(line) + 1 > 3800:
            messages.append(page.rstrip())
            page = "📅 Scheduled jobs (continued)\n\n"
        page += line + "\n"
    messages.append(page.rstrip())
    return messages


def _run_time(value):
    if value is None:
        return "time unavailable"
    return value.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")


def _sync_result_lines(run):
    status = run["status"]
    if status == "SUCCESS":
        result = f"Successful · {_run_time(run['finished_at'])}"
    elif status == "FAILED":
        result = f"Failed · {_run_time(run['finished_at'])}"
    elif status == "RUNNING":
        result = f"Started {_run_time(run['started_at'])} · no finish recorded"
    else:
        result = "Result unavailable."

    lines = [result]
    if status == "SUCCESS":
        lines.extend([
            f"Backup records: {run['district_count']:,} District Court · {run['high_court_count']:,} High Court",
            f"Reconciliation: {run['matched_count']:,} matched · {run['conflict_count']:,} conflicts",
            f"Recorded changes: {run['changed_cases']:,} cases · "
            f"{run['next_hearing_date_changes']:,} next hearing date changes",
        ])
    return lines


def _sync_status_lines(run):
    title = "eCourts Drive import · latest scheduled attempt"
    if run is None:
        return [title, "No scheduled attempt recorded."]
    lines = [title, *_sync_result_lines(run)]
    if run["status"] != "SUCCESS" and run["last_success_at"] is not None:
        lines.append(f"Last successful import: {_run_time(run['last_success_at'])}")
    return lines


def _render_import_history(runs):
    lines = ["eCourts Drive import · recent scheduled attempts"]
    if not runs:
        lines.extend(["", "No scheduled attempts recorded."])
        return "\n".join(lines)

    latest = runs[0]
    if latest["status"] in {"FAILED", "RUNNING"}:
        notice = (
            "The latest scheduled import failed."
            if latest["status"] == "FAILED"
            else "The latest scheduled import has no recorded finish."
        )
        last_success = latest["last_success_at"]
        last_success_label = _run_time(last_success) if last_success else "none recorded"
        lines.extend(["", f"⚠️ {notice}", f"Last successful scheduled import: {last_success_label}"])
        if latest["status"] == "FAILED" and latest.get("failure_hint"):
            lines.append(f"Next check: {latest['failure_hint']}")
    elif latest["status"] == "SUCCESS" and latest["conflict_count"] > 0:
        conflicts = latest["conflict_count"]
        label = "conflict" if conflicts == 1 else "conflicts"
        lines.extend(["", f"⚠️ Latest import: {conflicts:,} reconciliation {label}. Check office records."])

    for run in runs:
        result, *details = _sync_result_lines(run)
        lines.extend(["", f"• {result}", *details])
        if run["status"] == "SUCCESS" and run["next_hearing_date_changes"] > 0:
            lines.append(f"Review hearing dates: /schedule dates 1 {run['run_id']}")
    return "\n".join(lines)


def _render_hearing_date_changes(run, page=1, run_id=None):
    heading = f"scheduled import #{run_id}" if run_id else "latest scheduled attempt"
    lines = [f"eCourts next hearing date changes · {heading}"]
    if run is None:
        empty = "Scheduled import not found." if run_id else "No scheduled attempts recorded."
        return "\n".join([*lines, "", empty])
    if run["status"] != "SUCCESS":
        result, *_ = _sync_result_lines(run)
        return "\n".join([*lines, "", result, "No completed import to show for this attempt."])

    def short(value, limit, fallback):
        return " ".join((value or "").split())[:limit] or fallback

    lines.extend([f"Successful · {_run_time(run['finished_at'])}", ""])
    total = run["total_changes"]
    if run["changes"]:
        start = run["offset"] + 1
        end = run["offset"] + len(run["changes"])
        lines.append(f"Page {page} · Showing {start:,}–{end:,} of {total:,} changes")
    for item in run["changes"]:
        case = short(item["case_number"], 64, item["cino"])
        before = short(item["before"], 20, "Not recorded")
        after = short(item["after"], 20, "Not recorded")
        lines.append(f"• {case}: {before} → {after}")
    if not run["changes"]:
        if not total:
            lines.append("No next hearing date changes recorded for this import.")
        else:
            lines.append(f"No changes on page {page}. This import recorded {total:,} changes.")
    if page > 1:
        lines.append(f"Previous page: /schedule dates {page - 1} {run['run_id']}")
    if run["has_more"] and page < 9999:
        lines.append(f"Next page: /schedule dates {page + 1} {run['run_id']}")
    if run_id:
        lines.append("Latest import: /schedule dates")
    lines.extend(["", "These are changes in the eCourts backup. Check the office case record before acting on them."])
    return "\n".join(lines)


async def _source_status():
    sources, latest = await asyncio.gather(
        asyncio.to_thread(backup_source_modified_times),
        asyncio.to_thread(latest_scheduled_backup_run),
        return_exceptions=True,
    )
    lines = ["eCourts backup files · current Google Drive timestamps", ""]
    if isinstance(sources, Exception):
        logger.warning("Could not read eCourts Drive file timestamps")
        lines.append("Drive file timestamps unavailable.")
    else:
        for label, modified_at in sources.items():
            lines.append(f"• {label} last modified: {_run_time(modified_at)}")
    if isinstance(latest, Exception):
        logger.warning("Could not read eCourts Drive sync history")
        lines.extend(["", "Scheduled import history unavailable."])
    else:
        last_success = latest["last_success_at"] if latest else None
        imported_at = _run_time(last_success) if last_success else "none recorded"
        lines.extend(["", f"Last successful scheduled import: {imported_at}"])
    lines.extend([
        "",
        "Drive timestamps do not confirm when the court data was refreshed "
        "or which versions the last import read.",
    ])
    return "\n".join(lines)


async def schedule_status(update, context):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if message is None:
        return
    if (
        chat is None
        or chat.type != ChatType.PRIVATE
        or user is None
        or (await asyncio.to_thread(resolve_identity, user.id)).level != "admin"
    ):
        await message.reply_text("Scheduled jobs are available to the administrator in the private bot chat.")
        return

    args = [arg.lower() for arg in (getattr(context, "args", None) or ())]
    if args == ["sources"]:
        await message.reply_text(await _source_status())
        return
    if args[:1] == ["dates"]:
        if (
            len(args) > 3
            or (len(args) >= 2 and not re.fullmatch(r"[1-9][0-9]{0,3}", args[1]))
            or (len(args) == 3 and (
                not re.fullmatch(r"[1-9][0-9]{0,18}", args[2]) or int(args[2]) > 2**63 - 1
            ))
        ):
            await message.reply_text("Use /schedule dates or /schedule dates PAGE with the optional import number shown by the bot.")
            return
        page = int(args[1]) if len(args) >= 2 else 1
        run_id = int(args[2]) if len(args) == 3 else None
        try:
            run = await asyncio.to_thread(latest_scheduled_hearing_date_changes, page, run_id)
            text = _render_hearing_date_changes(run, page, run_id)
        except Exception:
            logger.warning("Could not read eCourts hearing date changes")
            text = "eCourts next hearing date changes · history unavailable"
        await message.reply_text(text)
        return
    if args == ["imports"]:
        try:
            runs = await asyncio.to_thread(recent_scheduled_backup_runs)
            text = _render_import_history(runs)
        except Exception:
            logger.warning("Could not read eCourts Drive sync history")
            text = "eCourts Drive import · history unavailable"
        await message.reply_text(text)
        return
    if args not in ([], ["today"]):
        await message.reply_text(
            "Use /schedule for all jobs, /schedule today for the rest of today (IST), "
            "/schedule imports for recent eCourts results, /schedule dates for hearing date changes, "
            "or /schedule sources for Drive file timestamps."
        )
        return
    only_date = datetime.now(IST).date() if args else None

    queue = context.job_queue
    if queue is None:
        await message.reply_text("The job queue is unavailable in the running bot.")
        return
    try:
        run = await asyncio.to_thread(latest_scheduled_backup_run)
        sync_lines = _sync_status_lines(run)
    except Exception:
        logger.warning("Could not read eCourts Drive sync history")
        sync_lines = ["eCourts Drive import · history unavailable"]
    for text in _render_schedule(queue.jobs(), sync_lines=sync_lines, only_date=only_date):
        await message.reply_text(text)
