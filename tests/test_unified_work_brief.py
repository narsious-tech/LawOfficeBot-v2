import unittest
from datetime import date, datetime
from unittest.mock import MagicMock, patch

from commands import dashboard
from services import workspace_v13_service
from services.work_queue import list_pending


def work(kind, number, **values):
    return dict(dict(kind=kind, id=number, assigned_to="Preet", case_number="CS/40/2026",
                     title="Prepare reply", due_at=None, deadline=None, priority="NORMAL",
                     source_type=None, case_title=None, overlap=False), **values)


class UnifiedWorkBriefTests(unittest.TestCase):
    def test_case_work_counts_as_due_but_ad_hearing_is_not_a_deadline(self):
        rows = [
            work("case", 5, due_at=datetime(2026, 12, 22), source_type="case_work"),
            work("task", 5, deadline="2026-12-01", source_type="advocate_diaries_work", overlap=True),
        ]
        brief = dashboard._render_staff_work_brief("Preet", 21, rows, date(2026, 12, 22))
        self.assertIn("Pending work: 2", brief["message"])
        self.assertIn("Due today: 1", brief["message"])
        self.assertIn("Hearing: 2026-12-01", brief["message"])
        self.assertIn("overlap", brief["message"])
        self.assertEqual(brief["overdue_count"], 0)
        actions = [button.callback_data for row in brief["reply_markup"].inline_keyboard for button in row]
        self.assertEqual(actions, ["s13:complete:5", "taskdetails:5", "completetask:5"])

    def test_brief_groups_normalized_names_and_never_includes_other_staff(self):
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value.fetchall.return_value = [("Preet", 21), ("Happy", 22)]
        with patch.object(dashboard.psycopg2, "connect", return_value=conn), \
                patch.object(dashboard, "list_pending", return_value=[
                    work("case", 9, assigned_to=" PREET ", title="Only Preet's work"),
                    work("task", 6, assigned_to="Happy", title="Only Happy's work"),
                ]):
            preet, happy = dashboard.build_staff_morning_briefs()
        self.assertIn("Only Preet's work", preet["message"])
        self.assertNotIn("Only Happy's work", preet["message"])
        self.assertIn("Only Happy's work", happy["message"])
        self.assertNotIn("Only Preet's work", happy["message"])

    def test_preview_counts_every_entry_and_links_to_full_queue(self):
        rows = [work("task", k) for k in range(12)]
        brief = dashboard._render_staff_work_brief("Happy", 10, rows, date(2026, 12, 22))
        self.assertIn("Showing 8 of 12", brief["message"])
        self.assertIn("/work mine", brief["message"])
        self.assertEqual(len(brief["tasks"]), 12)

    def test_overlap_view_is_paged_and_does_not_write(self):
        cur = MagicMock()
        cur.fetchall.return_value = []
        list_pending(cur, overlaps_only=True, limit=11, offset=10)
        query, parameters = cur.execute.call_args.args
        self.assertIn("COUNT(DISTINCT owner_key) > 1", query)
        self.assertIn("WHERE o.case_key IS NOT NULL", query)
        self.assertNotIn("UPDATE", query)
        self.assertEqual(parameters, (11, 10))

    def test_case_completion_rejects_other_owners_and_closed_rows(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        with patch.object(workspace_v13_service, "ensure_schema"), \
                patch.object(workspace_v13_service, "_connect", return_value=conn):
            for row in ({"status": "PENDING", "assigned_to": "Happy"},
                        {"status": "COMPLETED", "assigned_to": "Preet"}):
                cur.reset_mock()
                cur.fetchone.return_value = row
                self.assertIsNone(workspace_v13_service.complete_work(5, 21, assigned_staff="Preet"))
                cur.execute.assert_called_once()
                self.assertIn("FOR UPDATE", cur.execute.call_args.args[0])
            conn.commit.assert_not_called()
