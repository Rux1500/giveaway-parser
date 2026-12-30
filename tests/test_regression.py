import unittest

from participant_counts import parse_participant_count


class CountTests(unittest.TestCase):
    def test_counts_with_grouping(self):
        for space in ("", " ", "\u00a0", "\u202f"):
            with self.subTest(space=space):
                self.assertEqual(parse_participant_count(f"1{space}250 участников"), 1250)
                self.assertEqual(parse_participant_count(f"1{space}020{space}005 человек"), 1020005)

    def test_ungrouped_and_adjacent_label(self):
        self.assertEqual(parse_participant_count("125042КАНАЛА"), 125042)
        self.assertEqual(parse_participant_count("3 подписчика"), 3)

    def test_separate_numbers(self):
        self.assertEqual(parse_participant_count("10 призов, 1 250 участников"), 1250)
        self.assertEqual(parse_participant_count("3 25 участников"), 25)
        self.assertEqual(parse_participant_count("25\n300 человек"), 300)
        self.assertEqual(parse_participant_count("1 250 участников, 5 призов"), 1250)

    def test_missing_or_excessive(self):
        for text in (None, "", "Нет данных", "10 призов", "9" * 5000 + " участников"):
            self.assertEqual(parse_participant_count(text), 0)
