import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from services import ad_work_auto_assignment as assignment


def work(work_id, case_number="CS/12/2026"):
    return SimpleNamespace(work_id=work_id, description="Draft reply", case_number=case_number,
                           next_hearing="23-12-2026", case_title="Example v Example")


class AutoAssignmentTests(unittest.TestCase):
    def setUp(self):
        self.cur = MagicMock()
        self.counts = dict(status="complete", baseline=0, happy=0, preet=0, existing=0, review=0)

    def inserts(self):
        return [call.args[1] for call in self.cur.execute.call_args_list
                if "INSERT INTO tasks" in call.args[0]]

    def test_first_identifiable_snapshot_baselines_without_assigning_old_work(self):
        self.cur.fetchone.return_value = (False,)
        assignment._process_pending(self.cur, [work("10"), work("11"), work(None)], self.counts)
        self.assertEqual(self.counts["status"], "baselined")
        self.assertEqual(self.counts["baseline"], 2)
        self.assertEqual(self.counts["missing_id"], 1)
        self.assertEqual(self.cur.executemany.call_args.args[1], [("10",), ("11",)])
        self.assertEqual(self.inserts(), [])

    def test_preserves_existing_assignments_and_routes_new_works_once(self):
        self.cur.fetchone.side_effect = [(True,), (True,), (1,), None, None, ("5",),
                                         None, None, None]
        self.cur.fetchall.side_effect = [[("10",)], [("Happy",), ("Preet",)]]
        assignment._process_pending(self.cur, [work("10"), work("11"), work("12"), work("12"),
                                               work("13"), work("14", "Not recorded")], self.counts)
        self.assertEqual([(row[1], row[4]) for row in self.inserts()], [("Happy", "12"), ("Preet", "13")])
        self.assertEqual((self.counts["existing"], self.counts["review"]), (1, 1))

    def test_inactive_staff_and_manual_override_outside_team_are_left_for_review(self):
        self.cur.fetchone.side_effect = [(True,), (True,), None, ("Priya", True, 5), None,
                                         (None, False, 5), None]
        self.cur.fetchall.side_effect = [[], [("Preet",)]]
        assignment._process_pending(self.cur, [work("12"), work("13")], self.counts)
        self.assertEqual(self.inserts(), [])
        self.assertEqual(self.counts["review"], 2)
        self.assertFalse(any("INSERT INTO ad_work_auto_assignment_seen" in call.args[0]
                             for call in self.cur.execute.call_args_list))

    def test_failed_source_read_does_not_initialize_the_baseline(self):
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = self.cur
        self.cur.fetchone.return_value = (True,)
        with patch.object(assignment.psycopg2, "connect", return_value=conn), \
                patch.object(assignment, "AdvocateWeb"), \
                patch.object(assignment, "fetch_works", return_value=([], 503)):
            result = assignment.import_new_works()
        self.assertEqual(result["status"], "source_http_503")
        self.assertEqual(self.cur.execute.call_count, 1)
