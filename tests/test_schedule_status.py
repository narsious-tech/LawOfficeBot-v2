import unittest
from datetime import datetime, time, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from telegram.ext import JobQueue

from commands import schedule_status
from services.access_policy import required_level_for_command


class ScheduleStatusTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_admin_sees_real_next_time_converted_to_ist(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(type="private"),
            effective_user=SimpleNamespace(id=100),
            effective_message=message,
        )
        queue = Mock()
        queue.jobs.return_value = [
            SimpleNamespace(
                name="ecourts_drive_backup_reconciliation_next_day_1005",
                removed=False,
                next_t=datetime(2026, 12, 21, 4, 35, tzinfo=timezone.utc),
            ),
            SimpleNamespace(name="email_monitor", removed=False, next_t=None),
            SimpleNamespace(name="obsolete_job", removed=True),
        ]
        with patch.object(schedule_status, "resolve_identity", return_value=SimpleNamespace(level="admin")):
            await schedule_status.schedule_status(update, SimpleNamespace(job_queue=queue))
        text = message.reply_text.call_args.args[0]
        self.assertIn("eCourts Drive sync (next day) — 21 Dec, 10:05 AM", text)
        self.assertIn("Email monitor — No next time available", text)
        self.assertIn("not run results", text)
        self.assertNotIn("Obsolete job", text)
        self.assertEqual(len(queue.mock_calls), 1)

    async def test_group_or_staff_cannot_read_the_queue(self):
        for chat, role in (("group", "admin"), ("private", "staff")):
            with self.subTest(chat=chat, role=role):
                queue = Mock()
                message = SimpleNamespace(reply_text=AsyncMock())
                update = SimpleNamespace(
                    effective_chat=SimpleNamespace(type=chat),
                    effective_user=SimpleNamespace(id=100),
                    effective_message=message,
                )
                with patch.object(schedule_status, "resolve_identity", return_value=SimpleNamespace(level=role)):
                    await schedule_status.schedule_status(update, SimpleNamespace(job_queue=queue))
                queue.jobs.assert_not_called()
                self.assertIn("administrator", message.reply_text.call_args.args[0])

    def test_scheduler_not_started_does_not_crash(self):
        class PendingJob:
            name = "morning_dashboard_1005am"
            removed = False

            @property
            def next_t(self):
                raise AttributeError("Scheduler has not started")

        text = schedule_status._render_schedule([PendingJob()])[0]
        self.assertIn("Morning Dashboard — No next time available", text)

    async def test_real_telegram_queue_displays_scheduled_time(self):
        async def never_run(context):
            self.fail("Status checks must not run scheduled jobs")

        queue = JobQueue()
        queue.run_daily(
            never_run,
            time=time(10, 5, tzinfo=schedule_status.IST),
            name="ecourts_drive_backup_reconciliation_next_day_1005",
        )
        queue.scheduler.start(paused=True)
        try:
            text = schedule_status._render_schedule(queue.jobs())[0]
            self.assertIn("10:05 AM", text)
        finally:
            await queue.stop()

    def test_admin_gate_applies_to_the_typed_command(self):
        self.assertEqual(required_level_for_command("/schedule"), "admin")
