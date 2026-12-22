import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from services import ad_work_auto_assignment as assignment


def work(work_id=None, case_number="CS/12/2026", title="Example v Example",
         description="Draft reply", details=""):
    return SimpleNamespace(work_id=work_id, description=description, case_number=case_number,
                           next_hearing="23-12-2026", case_title=title, case_details=details)


class AutoAssignmentTests(unittest.TestCase):
    def setUp(self):
        self.cur = MagicMock()
        self.counts = dict(status="complete", happy=0, preet=0, existing=0, review=0)

    def inserts(self):
        return [call.args[1] for call in self.cur.execute.call_args_list
                if "INSERT INTO tasks" in call.args[0]]

    def test_pending_without_ids_routes_to_both_staff_and_keeps_source_ids_empty(self):
        works = [work(), work(case_number="CS/13/2026", description="Draft rejoinder")]
        self.cur.fetchall.side_effect = [[], [("Happy",), ("Preet",)]]
        self.cur.fetchone.side_effect = [(1,), (51,), (52,)]
        with patch.object(assignment, "_resolve_case_floor", side_effect=[("CS/12/2026", 5), ("CS/13/2026", 3)]), \
                patch.object(assignment, "find_linked_task", return_value=None), \
                patch.object(assignment, "has_pending_case_work_match", return_value=False), \
                patch.object(assignment, "link_local_task") as link:
            assignment._process_pending(self.cur, works, self.counts)
        self.assertEqual([(r[1], r[4]) for r in self.inserts()], [("Happy", None), ("Preet", None)])
        self.assertEqual((self.counts["happy"], self.counts["preet"]), (1, 1))
        self.assertTrue(all(call.args[1].startswith("local:") for call in link.call_args_list))

    def test_same_pending_row_in_later_poll_does_not_create_a_second_task(self):
        record = work()
        key = assignment.local_work_key(record.case_number, record.case_title, record.description)
        self.cur.fetchall.side_effect = [[(key,)], [("Happy",), ("Preet",)]]
        with patch.object(assignment, "_resolve_case_floor") as resolve:
            assignment._process_pending(self.cur, [record], self.counts)
        resolve.assert_not_called()
        self.assertEqual(self.inserts(), [])

    def test_identical_rows_without_ids_and_ambiguous_floors_stay_for_review(self):
        self.cur.fetchall.side_effect = [[], [("Happy",)]]
        with patch.object(assignment, "_resolve_case_floor", return_value=None) as resolve:
            assignment._process_pending(self.cur, [work(), work(), work("id23")], self.counts)
        resolve.assert_called_once()
        self.assertEqual(self.counts["review"], 3)
        self.assertEqual(self.inserts(), [])

    def test_title_only_requires_one_case_and_one_floor(self):
        day = date(2026, 12, 23)
        self.cur.fetchall.return_value = [("CS/12/2026", day, "5"), ("CS/13/2026", day, "5")]
        self.assertIsNone(assignment._resolve_case_floor(self.cur, work(case_number="")))
        self.cur.fetchall.return_value = [("CS/12/2026", day, "5"), ("CS/12/2026", day, "4")]
        self.assertIsNone(assignment._resolve_case_floor(self.cur, work(case_number="")))
        self.cur.fetchall.return_value = [("CS/12/2026", day, None)]
        self.assertEqual(assignment._resolve_case_floor(self.cur, work(case_number="", details="Floor: 5")),
                         ("CS/12/2026", 5))
        self.cur.fetchall.return_value = [("CS/12/2026", day, "4")]
        self.assertIsNone(assignment._resolve_case_floor(self.cur, work(case_number="", details="Floor: 5")))

    def test_inactive_staff_are_not_assigned_and_existing_tasks_are_preserved(self):
        self.cur.fetchall.side_effect = [[], [("Preet",)]]
        with patch.object(assignment, "_resolve_case_floor", side_effect=[("CS/12/2026", 5), ("CS/13/2026", 5)]), \
                patch.object(assignment, "find_linked_task", side_effect=[None, (21, "Priya", True)]), \
                patch.object(assignment, "link_local_task") as link:
            assignment._process_pending(self.cur, [work("12"), work("13")], self.counts)
        self.assertEqual(self.inserts(), [])
        self.assertEqual((self.counts["existing"], self.counts["review"]), (1, 1))
        link.assert_any_call(self.cur, "13", 21)

    def test_pending_case_work_match_is_held_for_review_without_creating_an_assignment(self):
        self.cur.fetchall.side_effect = [[], [("Happy",)]]
        with patch.object(assignment, "_resolve_case_floor", return_value=("CS/12/2026", 5)), \
                patch.object(assignment, "find_linked_task", return_value=None), \
                patch.object(assignment, "has_pending_case_work_match", return_value=True) as match:
            assignment._process_pending(self.cur, [work()], self.counts)
        match.assert_called_once_with(self.cur, "CS/12/2026", "Draft reply")
        self.assertEqual(self.inserts(), [])
        self.assertEqual(self.counts["review"], 1)

    def test_failed_source_read_does_not_process_pending_works(self):
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = self.cur
        self.cur.fetchone.return_value = (True,)
        with patch.object(assignment.psycopg2, "connect", return_value=conn), \
                patch.object(assignment, "AdvocateWeb"), \
                patch.object(assignment, "fetch_works", return_value=([], 503)):
            result = assignment.import_new_works()
        self.assertEqual(result["status"], "source_http_503")
        self.assertEqual(self.cur.execute.call_count, 1)
