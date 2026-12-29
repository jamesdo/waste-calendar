import datetime as dt
import unittest

from waste_calendar import build_ics, normalize, split_seasons


class WasteCalendarTest(unittest.TestCase):
    def test_same_day_pickups_share_an_event_and_note_moves(self):
        ics = build_ics({dt.date(2027, 1, 2): {"Fibers": True, "Glass, Cans": False}})
        self.assertEqual(ics.count("BEGIN:VEVENT"), 1)
        self.assertIn("SUMMARY:Fibers + Glass\\, Cans\r\n", ics)
        self.assertIn("DTEND;VALUE=DATE:20270103\r\n", ics)
        self.assertIn("DESCRIPTION:Moved from the usual day: Fibers\r\n", ics)

    def test_daily_season_is_merged_across_weekends(self):
        days = [dt.date(2027, 11, d) for d in (8, 9, 10, 11, 12, 15, 16)]
        regular, seasons = split_seasons({day: {"Leaf": False} for day in days})
        self.assertEqual(regular, {})
        self.assertEqual(seasons, [("Leaf", days[0], days[-1])])

    def test_frequent_pickups_are_not_a_season(self):
        pickups = {dt.date(2027, 3, d): {"Trash": False} for d in (1, 3, 5, 8, 10, 12)}
        self.assertEqual(split_seasons(pickups), (pickups, []))

    def test_normalize_treats_abbreviations_alike(self):
        self.assertEqual(normalize("12 North Main Street, Town"), normalize("12 N. Main St"))


if __name__ == "__main__":
    unittest.main()
