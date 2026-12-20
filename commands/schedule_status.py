"""Read-only view of the bot's registered jobs and upcoming scheduler times."""

import asyncio
import logging
import re
from datetime import timezone
from zoneinfo import ZoneInfo

from telegram.constants import ChatType

from services.access_policy import resolve_identity
from services.ecourts_backup_service import latest_scheduled_backup_run

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
KEY_JOBS = {
    "ecourts_drive_backup_reconciliation_next_day_1005": "eCourts Drive sync (next day)",
    "daily_ad_mobile_sync_v3_845am": "Advocate Diaries sync",
    "morning_dashboard_1005am": "Morning Dashboard",
    "whatsapp_staff_morning_1005am": "WhatsApp staff morning brief",
    "ecourts_drive_order_inbox": "eCourts Drive order inbox",
}


def _job_label(name):
    if name in KEY_JOBS:
        return KEY_JOBS[name]
    label = re.sub(r"_\d{1,4}(?:am|pm)?$", "", name)
    return label.replace("_", " ").capitalize()[:80]


def _snapshot(job):
    # Telegram's next_t is not available until its scheduler starts.
    next_run = getattr(job, "next_t", None)
    if next_run is not None and next_run.utcoffset() is None:
        next_run = None
    return job.name, next_run


def _render_schedule(jobs, *, sync_lines=()):
    rows = [_snapshot(job) for job in jobs if not job.removed]
    if not rows:
        return ["\n".join(["No scheduled jobs are registered in the running bot.", "", *sync_lines]).rstrip()]

    def order(row):
        name, next_run = row
        return (
            name not in KEY_JOBS,
            next_run is None,
            next_run.astimezone(timezone.utc).timestamp() if next_run else float("inf"),
            name,
        )

    lines = [f"📅 Scheduled jobs · {len(rows)} registered", ""]
    if sync_lines:
        lines.extend([*sync_lines, ""])
    lines.extend(["Next scheduled times (IST)", ""])
    for name, next_run in sorted(rows, key=order):
        if next_run is None:
            when = "No next time available"
        else:
            when = next_run.astimezone(IST).strftime("%d %b, %I:%M %p")
        lines.append(f"• {_job_label(name)} — {when}")
    lines.extend([
        "",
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


def _sync_status_lines(run):
    title = "eCourts Drive import · latest scheduled attempt"
    if run is None:
        return [title, "No scheduled attempt recorded."]

    status = run["status"]
    if status == "SUCCESS":
        result = f"Successful · {_run_time(run['finished_at'])}"
    elif status == "FAILED":
        result = f"Failed · {_run_time(run['finished_at'])}"
    elif status == "RUNNING":
        result = f"Started {_run_time(run['started_at'])} · no finish recorded"
    else:
        result = "Result unavailable."

    lines = [title, result]
    if status != "SUCCESS" and run["last_success_at"] is not None:
        lines.append(f"Last successful import: {_run_time(run['last_success_at'])}")
    return lines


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
    for text in _render_schedule(queue.jobs(), sync_lines=sync_lines):
        await message.reply_text(text)
