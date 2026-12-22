"""Exercise the real read query with temporary PostgreSQL tables.

Set WORK_QUEUE_TEST_DATABASE_URL to a disposable test database to run this test.
"""
import os
import unittest
from contextlib import closing

from services.work_queue import list_pending


@unittest.skipUnless(os.getenv("WORK_QUEUE_TEST_DATABASE_URL"), "Requires a PostgreSQL test database")
class WorkQueuePostgresTests(unittest.TestCase):
    def test_review_and_personal_views_use_both_pending_sources(self):
        import psycopg2

        with closing(psycopg2.connect(os.environ["WORK_QUEUE_TEST_DATABASE_URL"])) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TEMP TABLE tasks (
                        id integer, assigned_to text, case_number text, task text,
                        due_at timestamp, deadline text, priority text, source_type text,
                        notes text, status text
                    );
                    CREATE TEMP TABLE case_works (
                        id integer, assigned_to text, case_number text, title text,
                        due_date date, priority text, status text
                    );
                    CREATE TEMP TABLE cases (case_number text, case_id text, case_title text);
                    INSERT INTO tasks (id, assigned_to, case_number, task, status)
                    VALUES (1, 'Happy', 'CS/1/2026', 'Draft reply', 'PENDING'),
                           (2, 'Preet', 'CS/2/2026', 'Send notice', 'PENDING'),
                           (3, 'Preet', 'CS/3/2026', 'File reply', 'COMPLETED');
                    INSERT INTO case_works (id, assigned_to, case_number, title, status)
                    VALUES (1, ' Preet ', 'CS/1/2026', 'Draft  reply', 'PENDING');
                    INSERT INTO cases (case_number, case_title) VALUES ('CS/1/2026', 'Example case');
                """)
                review = list_pending(cur, overlaps_only=True, limit=10)
                self.assertEqual([(r["kind"], r["id"], r["case_title"]) for r in review],
                                 [("case", 1, "Example case"), ("task", 1, "Example case")])
                preet = list_pending(cur, staff="Preet", limit=10)
                self.assertEqual([(r["kind"], r["id"], r["overlap"]) for r in preet],
                                 [("case", 1, True), ("task", 2, False)])
            conn.rollback()
