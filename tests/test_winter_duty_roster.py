import unittest
from datetime import timedelta

from services.winter_duty_roster import START, END, ROSTERS, render_winter_duty_roster


class WinterDutyRosterTests(unittest.TestCase):
    def test_every_section_has_exactly_one_assignment_per_day(self):
        for section, spans in ROSTERS.items():
            for day in range((END - START).days + 1):
                with self.subTest(section=section, day=START + timedelta(days=day)):
                    self.assertEqual(sum(first <= day <= last for first, last, _ in spans), 1)

    def test_date_lookup_uses_amended_samrala_entry_and_superior_roster(self):
        reply = render_winter_duty_roster("30-12-2026")
        self.assertIn("Sumit Bhalla; Manav", reply)
        self.assertIn("Samrala\n• Rajinder Pal Singh Gill", reply)
        self.assertNotIn("Devnoor Singh", reply)

    def test_year_boundary_and_outside_dates(self):
        self.assertIn("Raman Kumar; Manav", render_winter_duty_roster("01-01-2027"))
        self.assertIn("outside", render_winter_duty_roster("02-01-2027"))
        self.assertTrue(render_winter_duty_roster("31-02-2027").startswith("Use /dutyroster"))
        self.assertLess(len(render_winter_duty_roster()), 4096)
