import unittest
from unittest.mock import Mock, patch

from database import schema


class DatabaseSchemaTests(unittest.TestCase):
    def test_startup_keeps_the_callers_connection_open(self):
        conn = Mock()
        schema.apply_database_schema(conn)

        conn.cursor.return_value.execute.assert_called()
        conn.commit.assert_called()
        conn.cursor.return_value.close.assert_called_once()
        conn.close.assert_not_called()
        conn.rollback.assert_not_called()

    def test_setup_failure_rolls_back_and_releases_the_cursor(self):
        conn = Mock()
        conn.cursor.return_value.execute.side_effect = RuntimeError("schema error")

        with self.assertLogs("database.schema", level="ERROR"):
            with self.assertRaisesRegex(RuntimeError, "schema error"):
                schema.apply_database_schema(conn)

        conn.rollback.assert_called_once()
        conn.cursor.return_value.close.assert_called_once()
        conn.close.assert_not_called()
        conn.commit.assert_not_called()

    def test_standalone_initialization_closes_its_connection_on_error(self):
        with patch.object(schema.psycopg2, "connect") as connect, patch.object(
            schema, "apply_database_schema", side_effect=RuntimeError("schema error")
        ):
            with self.assertRaisesRegex(RuntimeError, "schema error"):
                schema.initialize_database()

        connect.return_value.close.assert_called_once()
