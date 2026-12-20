import sys
import types
import unittest
from unittest.mock import patch
config = sys.modules.setdefault('config', types.ModuleType('config'))
config.DATABASE_URL = 'unused'
psycopg2 = sys.modules.setdefault('psycopg2', types.ModuleType('psycopg2'))
psycopg2.connect = unittest.mock.Mock()
extras = sys.modules.setdefault('psycopg2.extras', types.ModuleType('psycopg2.extras'))
extras.RealDictCursor = object
from services import staff_notification_delivery as delivery

class RecipientTests(unittest.TestCase):
    def test_exact_active_recipient_selection(self):
        rows = [{'staff_name': 'Priya'}, {'staff_name': 'Preet'}, {'staff_name': 'Preeti'}, {'staff_name': 'Samar'}]
        conn = unittest.mock.MagicMock()
        conn.cursor.return_value.__enter__.return_value.fetchall.return_value = rows
        with patch.object(delivery.psycopg2, 'connect', return_value=conn):
            self.assertEqual([r['staff_name'] for r in delivery.staff_recipients(('Priya', 'Preet'))], ['Priya', 'Preet'])
            self.assertEqual(len(delivery.staff_recipients()), 4)
        self.assertIn('is_active', conn.cursor.return_value.__enter__.return_value.execute.call_args[0][0])

    def test_closed_window_keeps_queue_and_sends_nothing(self):
        conn = unittest.mock.MagicMock()
        conn.cursor.return_value.__enter__.return_value.fetchone.return_value = None
        cloud = types.ModuleType('services.whatsapp_cloud')
        cloud.normalize_phone = lambda p: p
        cloud.send_text_message = unittest.mock.Mock()
        with patch.dict(sys.modules, {'services.whatsapp_cloud': cloud}), patch.object(delivery.psycopg2, 'connect', return_value=conn):
            self.assertEqual(delivery.flush_staff_notifications('919999999999'), 'QUEUED')
        cloud.send_text_message.assert_not_called()

    def test_file_event_changes_with_selection_and_date(self):
        self.assertNotEqual(delivery.file_event_key('2026-10-10', 'case A'), delivery.file_event_key('2026-10-10', 'case B'))
        self.assertNotEqual(delivery.file_event_key('2026-10-10', 'case A'), delivery.file_event_key('2026-10-11', 'case A'))

    def test_duplicate_name_with_missing_number_appears_only_once(self):
        rows = [
            {'staff_name': 'Happy', 'whatsapp_phone': None},
            {'staff_name': ' happy ', 'whatsapp_phone': '919999999999'},
        ]
        conn = unittest.mock.MagicMock()
        cloud = types.ModuleType('services.whatsapp_cloud')
        cloud.normalize_phone = lambda p: p
        with patch.dict(sys.modules, {'services.whatsapp_cloud': cloud}), \
             patch.object(delivery, 'staff_recipients', return_value=rows), \
             patch.object(delivery.psycopg2, 'connect', return_value=conn), \
             patch.object(delivery, '_event_status', side_effect=['queued', 'sent']), \
             patch.object(delivery, 'flush_staff_notifications') as flush:
            result = delivery.deliver_staff_whatsapp('File list', 'today')
        self.assertEqual(result, {'sent': ['Happy'], 'queued': [], 'missing': [], 'failed': []})
        flush.assert_called_once_with('919999999999')

    def test_phone_level_flush_does_not_mean_this_event_was_sent(self):
        row = {'staff_name': 'Isha', 'whatsapp_phone': '919999999999'}
        conn = unittest.mock.MagicMock()
        conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (False, False)
        cloud = types.ModuleType('services.whatsapp_cloud')
        cloud.normalize_phone = lambda p: p
        with patch.dict(sys.modules, {'services.whatsapp_cloud': cloud}), \
             patch.object(delivery, 'staff_recipients', return_value=[row]), \
             patch.object(delivery.psycopg2, 'connect', return_value=conn), \
             patch.object(delivery, 'flush_staff_notifications', return_value='SENT'):
            result = delivery.deliver_staff_whatsapp('File list', 'today')
        self.assertEqual(result['queued'], ['Isha'])
        self.assertEqual(result['sent'], [])

    def test_disagreeing_valid_numbers_do_not_send_case_information(self):
        rows = [
            {'staff_name': 'Happy', 'whatsapp_phone': '919999999999'},
            {'staff_name': 'happy', 'whatsapp_phone': '919888888888'},
        ]
        cloud = types.ModuleType('services.whatsapp_cloud')
        cloud.normalize_phone = lambda p: p
        with patch.dict(sys.modules, {'services.whatsapp_cloud': cloud}), \
             patch.object(delivery, 'staff_recipients', return_value=rows), \
             patch.object(delivery, 'flush_staff_notifications') as flush:
            result = delivery.deliver_staff_whatsapp('File list', 'today')
        self.assertEqual(result['failed'], ['Happy'])
        flush.assert_not_called()

if __name__ == '__main__':
    unittest.main()
