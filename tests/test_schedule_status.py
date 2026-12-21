import unittest
from datetime import datetime, time, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from telegram.ext import JobQueue

from commands import schedule_status
from services import ecourts_backup_service as ecourts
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
        completed = datetime(2026, 12, 20, 4, 38, tzinfo=timezone.utc)
        run = {
            "status": "SUCCESS", "started_at": completed, "finished_at": completed,
            "last_success_at": completed, "district_count": 1515, "high_court_count": 7,
            "matched_count": 271, "conflict_count": 0,
            "changed_cases": 0, "next_hearing_date_changes": 0,
        }
        with (
            patch.object(schedule_status, "resolve_identity", return_value=SimpleNamespace(level="admin")),
            patch.object(schedule_status, "latest_scheduled_backup_run", return_value=run),
        ):
            await schedule_status.schedule_status(update, SimpleNamespace(job_queue=queue))
        text = message.reply_text.call_args.args[0]
        self.assertIn("Mon, 21 Dec 2026\n• 10:05 AM — eCourts Drive sync (next day)", text)
        self.assertIn("No next time available\n• Email monitor", text)
        self.assertIn("Successful · 20 Dec 2026, 10:08 AM IST", text)
        self.assertIn("Backup records: 1,515 District Court · 7 High Court", text)
        self.assertIn("Reconciliation: 271 matched · 0 conflicts", text)
        self.assertIn("Recorded changes: 0 cases · 0 next hearing date changes", text)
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
                with (
                    patch.object(schedule_status, "resolve_identity", return_value=SimpleNamespace(level=role)),
                    patch.object(schedule_status, "latest_scheduled_backup_run") as history,
                ):
                    await schedule_status.schedule_status(update, SimpleNamespace(job_queue=queue, args=["today"]))
                queue.jobs.assert_not_called()
                history.assert_not_called()
                self.assertIn("administrator", message.reply_text.call_args.args[0])

    def test_scheduler_not_started_does_not_crash(self):
        class PendingJob:
            name = "morning_dashboard_1005am"
            removed = False

            @property
            def next_t(self):
                raise AttributeError("Scheduler has not started")

        text = schedule_status._render_schedule([PendingJob()])[0]
        self.assertIn("No next time available\n• Morning Dashboard", text)

    async def test_today_command_uses_ist_and_excludes_other_days(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(type="private"),
            effective_user=SimpleNamespace(id=100),
            effective_message=message,
        )
        jobs = [
            SimpleNamespace(
                name="office_email_monitor", removed=False,
                next_t=datetime(2026, 12, 20, 19, 0, tzinfo=timezone.utc),
            ),
            SimpleNamespace(
                name="sunday_monday_file_arrival_200pm", removed=False,
                next_t=datetime(2026, 12, 27, 8, 30, tzinfo=timezone.utc),
            ),
            SimpleNamespace(name="unavailable_job", removed=False, next_t=None),
        ]
        with (
            patch.object(schedule_status, "resolve_identity", return_value=SimpleNamespace(level="admin")),
            patch.object(schedule_status, "latest_scheduled_backup_run", return_value=None),
            patch.object(schedule_status, "datetime") as clock,
        ):
            clock.now.side_effect = lambda tz: datetime(2026, 12, 20, 18, 45, tzinfo=timezone.utc).astimezone(tz)
            await schedule_status.schedule_status(
                update, SimpleNamespace(job_queue=SimpleNamespace(jobs=lambda: jobs), args=["today"]),
            )

        text = message.reply_text.call_args.args[0]
        self.assertIn("Mon, 21 Dec 2026 · 1 upcoming today", text)
        self.assertIn("12:30 AM — Office email monitor", text)
        self.assertNotIn("Sunday monday file arrival", text)
        self.assertNotIn("Unavailable job", text)

    def test_groups_jobs_by_ist_date_and_time_instead_of_priority(self):
        def job(name, day, hour, minute):
            return SimpleNamespace(
                name=name, removed=False,
                next_t=datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc),
            )

        text = schedule_status._render_schedule([
            job("morning_dashboard_1005am", 21, 4, 35),
            job("automatic_cause_list_855am", 21, 3, 25),
            job("monitor_attendance_job", 20, 19, 0),
            job("pending_tasks_515pm", 20, 11, 45),
        ])[0]
        self.assertIn(
            "Sun, 20 Dec 2026\n• 05:15 PM — Pending tasks\n\n"
            "Mon, 21 Dec 2026\n• 12:30 AM — Monitor attendance job\n"
            "• 08:55 AM — Automatic cause list\n• 10:05 AM — Morning Dashboard",
            text,
        )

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

    async def test_sources_shows_drive_metadata_separately_from_import_history(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(type="private"),
            effective_user=SimpleNamespace(id=100),
            effective_message=message,
        )
        drive = Mock()
        files = drive.files.return_value
        files.get.return_value.execute.side_effect = [
            {"modifiedTime": "2026-12-16T04:15:00Z"},
            {"modifiedTime": "2026-12-20T03:00:00Z", "trashed": True},
        ]
        latest = {"last_success_at": datetime(2026, 12, 20, 4, 35, tzinfo=timezone.utc)}
        with (
            patch.object(ecourts, "get_drive_service", return_value=drive),
            patch.object(ecourts, "DISTRICT_BACKUP_ID", "test-district"),
            patch.object(ecourts, "HIGH_COURT_BACKUP_ID", "test-high"),
            patch.object(schedule_status, "resolve_identity", return_value=SimpleNamespace(level="admin")),
            patch.object(schedule_status, "latest_scheduled_backup_run", return_value=latest),
        ):
            await schedule_status.schedule_status(update, SimpleNamespace(args=["sources"]))
        text = message.reply_text.call_args.args[0]
        self.assertIn("District Court backup last modified: 16 Dec 2026, 09:45 AM IST", text)
        self.assertIn("High Court backup last modified: time unavailable", text)
        self.assertIn("Last successful scheduled import: 20 Dec 2026, 10:05 AM IST", text)
        self.assertEqual(files.get.call_count, 2)
        files.get.assert_any_call(
            fileId="test-district", fields="modifiedTime,trashed", supportsAllDrives=True,
        )
        files.get_media.assert_not_called()

    async def test_dates_command_shows_backup_changes_without_running_jobs(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(type="private"),
            effective_user=SimpleNamespace(id=100),
            effective_message=message,
        )
        run = {
            "status": "SUCCESS",
            "finished_at": datetime(2026, 12, 20, 4, 35, tzinfo=timezone.utc),
            "changes": [{
                "cino": f"TEST{n:012d}", "case_number": f"CS/{n}/2026",
                "before": "2026-12-23", "after": "2027-01-08",
            } for n in range(123, 143)],
            "has_more": True, "total_changes": 246, "offset": 20, "run_id": 42,
        }
        with (
            patch.object(schedule_status, "resolve_identity", return_value=SimpleNamespace(level="admin")),
            patch.object(schedule_status, "latest_scheduled_hearing_date_changes", return_value=run) as read,
        ):
            await schedule_status.schedule_status(update, SimpleNamespace(args=["dates", "2", "42"]))
        read.assert_called_once_with(2, 42)
        text = message.reply_text.call_args.args[0]
        self.assertIn("Successful · 20 Dec 2026, 10:05 AM IST", text)
        self.assertIn("CS/123/2026: 2026-12-23 → 2027-01-08", text)
        self.assertIn("Page 2 · Showing 21–40 of 246 changes", text)
        self.assertIn("Next page: /schedule dates 3 42", text)
        self.assertIn("Previous page: /schedule dates 1 42", text)
        self.assertIn("scheduled import #42", text)
        self.assertIn("changes in the eCourts backup", text)

    def test_dates_view_distinguishes_failure_from_no_changes(self):
        finished = datetime(2026, 12, 20, 4, 35, tzinfo=timezone.utc)
        run = {"finished_at": finished, "changes": [], "has_more": False, "total_changes": 0, "run_id": 42}
        self.assertIn(
            "No completed import",
            schedule_status._render_hearing_date_changes({**run, "status": "FAILED"}),
        )
        self.assertIn(
            "No next hearing date changes recorded",
            schedule_status._render_hearing_date_changes({**run, "status": "SUCCESS"}),
        )
        self.assertIn(
            "No changes on page 99. This import recorded 246 changes.",
            schedule_status._render_hearing_date_changes({**run, "status": "SUCCESS", "total_changes": 246}, 99),
        )

    def test_failed_attempt_keeps_the_last_success_visible(self):
        finished = datetime(2026, 12, 21, 4, 38, tzinfo=timezone.utc)
        success = datetime(2026, 12, 20, 4, 39, tzinfo=timezone.utc)
        lines = schedule_status._sync_status_lines({
            "status": "FAILED", "finished_at": finished, "last_success_at": success,
            "district_count": 0, "high_court_count": 0, "matched_count": 0, "conflict_count": 0,
        })
        self.assertIn("Failed · 21 Dec 2026, 10:08 AM IST", lines)
        self.assertIn("Last successful import: 20 Dec 2026, 10:09 AM IST", lines)
        self.assertFalse(any(line.startswith("Backup records:") for line in lines))

    async def test_import_history_shows_failures_and_successes_without_job_queue(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(type="private"),
            effective_user=SimpleNamespace(id=100),
            effective_message=message,
        )
        failed = datetime(2026, 12, 21, 4, 36, tzinfo=timezone.utc)
        success = datetime(2026, 12, 20, 4, 35, tzinfo=timezone.utc)
        runs = [
            {
                "status": "FAILED", "finished_at": failed, "last_success_at": success,
                "error_message": "private error", "failure_hint": "Check the backup files.",
            },
            {
                "status": "SUCCESS", "finished_at": success, "district_count": 1523,
                "high_court_count": 7, "matched_count": 280, "conflict_count": 0,
                "changed_cases": 4, "next_hearing_date_changes": 2, "run_id": 42,
            },
        ]
        runs.append({**runs[-1], "changed_cases": 0, "next_hearing_date_changes": 0, "run_id": 41})
        with (
            patch.object(schedule_status, "resolve_identity", return_value=SimpleNamespace(level="admin")),
            patch.object(schedule_status, "recent_scheduled_backup_runs", return_value=runs),
        ):
            await schedule_status.schedule_status(update, SimpleNamespace(args=["imports"], job_queue=None))
        text = message.reply_text.call_args.args[0]
        self.assertIn(
            "⚠️ The latest scheduled import failed.\nLast successful scheduled import: 20 Dec 2026, 10:05 AM IST",
            text,
        )
        self.assertIn(
            "• Failed · 21 Dec 2026, 10:06 AM IST\n\n• Successful · 20 Dec 2026, 10:05 AM IST",
            text,
        )
        self.assertIn("Reconciliation: 280 matched · 0 conflicts", text)
        self.assertEqual(text.count("Recorded changes:"), 2)
        self.assertIn("Recorded changes: 4 cases · 2 next hearing date changes", text)
        self.assertEqual(text.count("Review hearing dates:"), 1)
        self.assertIn("Review hearing dates: /schedule dates 1 42", text)
        self.assertNotIn("private error", text)
        self.assertIn("Next check: Check the backup files.", text)

    def test_import_history_flags_unfinished_latest_and_latest_conflicts(self):
        now = datetime(2026, 12, 21, 4, 35, tzinfo=timezone.utc)
        running = {"status": "RUNNING", "started_at": now, "last_success_at": None}
        text = schedule_status._render_import_history([running])
        self.assertIn("latest scheduled import has no recorded finish", text)
        self.assertIn("Last successful scheduled import: none recorded", text)
        success = {
            "status": "SUCCESS", "finished_at": now, "district_count": 1523,
            "high_court_count": 7, "matched_count": 280, "conflict_count": 2,
            "changed_cases": 0, "next_hearing_date_changes": 0, "run_id": 42,
        }
        text = schedule_status._render_import_history([success])
        self.assertIn("⚠️ Latest import: 2 reconciliation conflicts", text)
        text = schedule_status._render_import_history([{**success, "conflict_count": 0}, success])
        self.assertNotIn("⚠️", text)

    async def test_database_failure_keeps_upcoming_times_visible(self):
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(type="private"),
            effective_user=SimpleNamespace(id=100),
            effective_message=message,
        )
        job = SimpleNamespace(
            name="morning_dashboard_1005am", removed=False,
            next_t=datetime(2026, 12, 21, 4, 35, tzinfo=timezone.utc),
        )
        with (
            patch.object(schedule_status, "resolve_identity", return_value=SimpleNamespace(level="admin")),
            patch.object(schedule_status, "latest_scheduled_backup_run", side_effect=RuntimeError("internal detail")),
            self.assertLogs("commands.schedule_status", level="WARNING"),
        ):
            await schedule_status.schedule_status(update, SimpleNamespace(job_queue=SimpleNamespace(jobs=lambda: [job])))
        text = message.reply_text.call_args.args[0]
        self.assertIn("history unavailable", text)
        self.assertIn("Mon, 21 Dec 2026\n• 10:05 AM — Morning Dashboard", text)
        self.assertNotIn("internal detail", text)


class ScheduledBackupRunTests(unittest.TestCase):
    def test_date_details_reader_limits_changes_and_only_reads_latest_scheduled_run(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = [
            (42, "SUCCESS", "start", "end", 246, f"TEST{i}", None, None, "2027-01-08") for i in range(20)
        ]
        with patch.object(ecourts, "_conn", return_value=conn):
            run = ecourts.latest_scheduled_hearing_date_changes(2, 42)
        self.assertEqual(len(run["changes"]), 20)
        self.assertTrue(run["has_more"])
        self.assertEqual(run["total_changes"], 246)
        query, params = cur.execute.call_args.args
        self.assertIn("WHERE triggered_by IS NULL", query)
        self.assertIn("WHERE sync_run_id = run.id", query)
        self.assertIn("field_name = 'next_hearing_date'", query)
        self.assertEqual(params, (42, 42, 20, 20))
        conn.set_session.assert_called_once_with(readonly=True)

    def test_reader_uses_a_read_only_session_and_excludes_manual_runs(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = [("SUCCESS", "start", "end", "end", 1515, 7, 271, 0, 4, 2, 42, None)]
        with patch.object(ecourts, "_conn", return_value=conn):
            run = ecourts.latest_scheduled_backup_run()
        self.assertEqual(run["last_success_at"], "end")
        self.assertEqual((run["changed_cases"], run["next_hearing_date_changes"]), (4, 2))
        self.assertEqual(
            (run["district_count"], run["high_court_count"], run["matched_count"], run["conflict_count"]),
            (1515, 7, 271, 0),
        )
        self.assertEqual(run["status"], "SUCCESS")
        conn.set_session.assert_called_once_with(readonly=True)
        queries = [call.args[0] for call in cur.execute.call_args_list]
        self.assertEqual(len(queries), 2)
        self.assertEqual(queries[1].count("triggered_by IS NULL"), 2)
        self.assertEqual(cur.execute.call_args.args[1], (1,))
        conn.commit.assert_not_called()
        conn.close.assert_called_once()

    def test_recent_reader_requests_five_newest_scheduled_attempts(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = [
            ("FAILED", "new start", "new finish", "previous finish", 0, 0, 0, 0, None, None, 43,
             "HttpError: private file URL"),
            ("SUCCESS", "previous start", "previous finish", "previous finish", 1515, 7, 271, 0, 0, 0, 42, None),
        ]
        with patch.object(ecourts, "_conn", return_value=conn):
            runs = ecourts.recent_scheduled_backup_runs()
        self.assertEqual([run["status"] for run in runs], ["FAILED", "SUCCESS"])
        self.assertEqual([run["run_id"] for run in runs], [43, 42])
        self.assertIn("/schedule sources", runs[0]["failure_hint"])
        self.assertNotIn("private file URL", repr(runs))
        self.assertNotIn("failure_hint", runs[1])
        query, params = cur.execute.call_args.args
        self.assertEqual(params, (5,))
        self.assertIn("ORDER BY id DESC", query)
        self.assertIn("WHERE triggered_by IS NULL", query)
        conn.set_session.assert_called_once_with(readonly=True)

    def test_failure_hint_distinguishes_bad_exports_from_unknown_errors(self):
        self.assertIn("valid eCourts backup exports", ecourts._scheduled_import_failure_hint("JSONDecodeError: payload"))
        for error in (None, "OperationalError: private database URL"):
            with self.subTest(error=error):
                hint = ecourts._scheduled_import_failure_hint(error)
                self.assertIn("Railway deploy logs", hint)
                self.assertNotIn("private database URL", hint)

    def test_reader_handles_absent_history_table_without_creating_it(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.execute.side_effect = [None, ecourts.psycopg2.errors.UndefinedTable()]
        with patch.object(ecourts, "_conn", return_value=conn):
            self.assertIsNone(ecourts.latest_scheduled_backup_run())
        conn.close.assert_called_once()
