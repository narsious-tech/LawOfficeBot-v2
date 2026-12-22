"""Register the production bot's recurring jobs in one place."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from datetime import time
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
# Telegram JobQueue numbers weekdays from Sunday.
SUNDAY = (0,)
SATURDAY = (6,)
logger = logging.getLogger(__name__)


class SchedulerRegistrationError(RuntimeError):
    """Raised when a required scheduler dependency is unavailable."""


def _poll_interval(variable: str, default: int, minimum_seconds: int, *, unit: int = 1) -> int:
    try:
        value = int(os.getenv(variable, str(default)))
    except ValueError:
        logger.warning("Invalid %s; using the default polling interval", variable)
        value = default
    return max(minimum_seconds, value * unit)


def register_scheduler(
    application: Any,
    callbacks: Mapping[str, Any],
    *,
    whatsapp_morning_time: time,
) -> None:
    """Register existing jobs with the Telegram JobQueue at bot startup."""
    queue = application.job_queue
    if queue is None:
        raise SchedulerRegistrationError("The Telegram JobQueue is required to start the bot.")

    def daily(callback, name, hour, minute, *, days=None):
        options = {"name": name, "time": time(hour, minute, tzinfo=IST)}
        if days is not None:
            options["days"] = days
        return callback, "run_daily", options

    def repeating(callback, name, interval, *, first):
        return callback, "run_repeating", {"name": name, "interval": interval, "first": first}

    jobs = (
        repeating("whatsapp_retry_job", "whatsapp_cloud_retry_queue", 600, first=90),
        repeating(
            "advocate_diaries_status_poll_job",
            "advocate_diaries_lightweight_status_poll",
            _poll_interval("ADVOCATE_DIARIES_STATUS_POLL_MINUTES", 60, 1800, unit=60), first=600,
        ),
        daily("whatsapp_case_notification_job", "whatsapp_client_case_notifications_900am", 9, 0),
        repeating(
            "advocate_diaries_writeback_retry_job",
            "advocate_diaries_hearing_writeback_retry",
            1800,
            first=120,
        ),
        daily("ecourts_backup_sync_job", "ecourts_drive_backup_reconciliation_next_day_1005", 10, 5),
        repeating(
            "ecourts_order_inbox_job",
            "ecourts_drive_order_inbox",
            _poll_interval("ECOURTS_ORDER_POLL_SECONDS", 900, 300), first=240,
        ),
        daily("ecourts_daily_operations_job", "ecourts_admin_operations_835am", 8, 35),
        repeating("monitor_attendance_job", "monitor_attendance_job", 300, first=30),
        repeating(
            "email_monitor_job",
            "office_email_monitor",
            _poll_interval("EMAIL_ALERT_POLL_SECONDS", 300, 60), first=45,
        ),
        daily("loan_interest_reminder_job", "private_loan_interest_reminder_1000am", 10, 0),
        daily("judge_leave_pre_file_job", "judge_leave_and_holiday_alert_400pm", 16, 0),
        daily("evening_dashboard_job", "evening_dashboard_430pm", 16, 30),
        daily("saturday_judge_leave_pre_file_job", "working_saturday_judge_leave_alert_1230pm", 12, 30, days=SATURDAY),
        daily("saturday_monday_file_finalization_job", "working_saturday_monday_files_100pm", 13, 0, days=SATURDAY),
        daily("sunday_file_arrival_job", "sunday_monday_file_arrival_200pm", 14, 0, days=SUNDAY),
        daily("sunday_missing_files_escalation_job", "sunday_missing_monday_files_515pm", 17, 15, days=SUNDAY),
        daily("sunday_final_file_readiness_job", "sunday_final_monday_readiness_545pm", 17, 45, days=SUNDAY),
        daily("physical_file_next_dates_job", "physical_file_next_dates_500pm", 17, 0),
        daily("pending_tasks_summary_job", "pending_tasks_515pm", 17, 15),
        daily("completed_yesterday_summary_job", "completed_yesterday_915am", 9, 15),
        daily("task_deadline_alert_job", "task_deadline_alert_930am", 9, 30),
        daily("manual_deadline_5pm_reminder_job", "manual_deadline_5pm", 17, 0),
        daily("daily_ad_sync_v3_job", "daily_ad_mobile_sync_v3_845am", 8, 45),
        daily("daily_cause_list_job", "automatic_cause_list_855am", 8, 55),
        daily("morning_dashboard_job", "morning_dashboard_1005am", 10, 5),
        daily("staff_morning_brief_job", "staff_morning_briefs_910am", 9, 10),
        (
            "whatsapp_staff_morning_job",
            "run_daily",
            {"name": "whatsapp_staff_morning_1005am", "time": whatsapp_morning_time},
        ),
        daily("staff_evening_accountability_job", "staff_evening_accountability_530pm", 17, 30),
        daily("forgot_checkout_job", "forgot_checkout_reminder", 20, 30),
        daily("daily_attendance_summary_job", "daily_attendance_summary", 21, 0),
        daily("hearing_reminder_generation_job", "hearing_reminder_generation", 8, 30),
    )

    if os.getenv("AD_WORK_AUTO_ASSIGN_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}:
        jobs += (repeating(
            "advocate_diaries_work_assignment_job", "advocate_diaries_work_assignment",
            _poll_interval("AD_WORK_AUTO_ASSIGN_MINUTES", 30, 900, unit=60), first=120,
        ),)

    missing = [callback for callback, _, _ in jobs if not callable(callbacks.get(callback))]
    if missing:
        raise SchedulerRegistrationError(f"Scheduled callbacks missing: {', '.join(missing)}")

    for callback, method, options in jobs:
        getattr(queue, method)(callbacks[callback], **options)
