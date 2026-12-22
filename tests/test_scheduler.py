import os
import unittest
from datetime import datetime, time
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from telegram.ext import JobQueue

from scheduler import SchedulerRegistrationError, register_scheduler

IST = ZoneInfo("Asia/Kolkata")


class Callbacks(dict):
    def get(self, name, default=None):
        if name not in self:
            async def callback(context):
                pass

            callback.__name__ = name
            self[name] = callback
        return self[name]


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.queue = Mock()
        self.app = SimpleNamespace(job_queue=self.queue)
        self.callbacks = Callbacks()
        self.custom_morning_time = time(7, 25, tzinfo=IST)

    def register(self, env=None):
        with patch.dict(os.environ, env or {}, clear=True):
            register_scheduler(
                self.app, self.callbacks,
                whatsapp_morning_time=self.custom_morning_time,
            )

    def test_drive_jobs_remain_scheduled_when_paid_api_is_off(self):
        self.register({"ECOURTSINDIA_PAID_API_ALLOWED": "false"})
        self.queue.run_daily.assert_any_call(
            self.callbacks["ecourts_backup_sync_job"],
            name="ecourts_drive_backup_reconciliation_next_day_1005",
            time=time(10, 5, tzinfo=IST),
        )
        self.queue.run_repeating.assert_any_call(
            self.callbacks["ecourts_order_inbox_job"],
            name="ecourts_drive_order_inbox",
            interval=900,
            first=240,
        )

    def test_configured_whatsapp_time_is_used(self):
        self.register()
        self.queue.run_daily.assert_any_call(
            self.callbacks["whatsapp_staff_morning_job"],
            name="whatsapp_staff_morning_1005am",
            time=self.custom_morning_time,
        )

    def test_work_assignment_job_is_opt_in_and_has_a_minimum_interval(self):
        self.register()
        self.assertFalse(any(c.kwargs["name"] == "advocate_diaries_work_assignment"
                             for c in self.queue.run_repeating.call_args_list))
        self.register({"AD_WORK_AUTO_ASSIGN_ENABLED": "true", "AD_WORK_AUTO_ASSIGN_MINUTES": "1"})
        self.queue.run_repeating.assert_any_call(
            self.callbacks["advocate_diaries_work_assignment_job"],
            name="advocate_diaries_work_assignment", interval=900, first=120,
        )

    def test_weekend_jobs_have_no_weekday_trigger(self):
        queue = JobQueue()
        register_scheduler(
            SimpleNamespace(job_queue=queue), self.callbacks,
            whatsapp_morning_time=self.custom_morning_time,
        )
        monday = datetime(2026, 12, 21, 8, tzinfo=IST)
        expected = {
            "working_saturday_judge_leave_alert_1230pm": (26, 12, 30),
            "working_saturday_monday_files_100pm": (26, 13, 0),
            "sunday_monday_file_arrival_200pm": (27, 14, 0),
            "sunday_missing_monday_files_515pm": (27, 17, 15),
            "sunday_final_monday_readiness_545pm": (27, 17, 45),
            "ecourts_drive_backup_reconciliation_next_day_1005": (21, 10, 5),
        }
        for name, (day, hour, minute) in expected.items():
            with self.subTest(job=name):
                (job,) = queue.get_jobs_by_name(name)
                self.assertEqual(
                    job.trigger.get_next_fire_time(None, monday),
                    datetime(2026, 12, day, hour, minute, tzinfo=IST),
                )

    def test_poll_configuration_keeps_bounds_and_falls_back_on_invalid_values(self):
        with self.assertLogs("scheduler", level="WARNING"):
            self.register({
                "ADVOCATE_DIARIES_STATUS_POLL_MINUTES": "45",
                "ECOURTS_ORDER_POLL_SECONDS": "5",
                "EMAIL_ALERT_POLL_SECONDS": "bad",
            })
        poll_intervals = {
            call.kwargs["name"]: call.kwargs["interval"]
            for call in self.queue.run_repeating.call_args_list
        }
        self.assertEqual(poll_intervals["advocate_diaries_lightweight_status_poll"], 2700)
        self.assertEqual(poll_intervals["ecourts_drive_order_inbox"], 300)
        self.assertEqual(poll_intervals["office_email_monitor"], 300)

    def test_missing_callbacks_fail_before_registering_any_job(self):
        with self.assertRaisesRegex(SchedulerRegistrationError, "ecourts_backup_sync_job"):
            register_scheduler(self.app, {}, whatsapp_morning_time=self.custom_morning_time)
        self.assertEqual(self.queue.mock_calls, [])
