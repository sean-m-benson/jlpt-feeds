import unittest

from app import parse_levels


class ParseLevelsTest(unittest.TestCase):
    def test_single(self):
        self.assertEqual(parse_levels("N4 grammar practice"), {"N4"})

    def test_bracketed_range(self):
        self.assertEqual(parse_levels("【N5-N4】Ep282 Friends"), {"N5", "N4"})

    def test_en_dash_range(self):
        self.assertEqual(parse_levels("Easy Japanese (N5–N4)"), {"N5", "N4"})

    def test_tilde_range(self):
        self.assertEqual(parse_levels("N5〜N4 special"), {"N5", "N4"})

    def test_wide_range(self):
        self.assertEqual(parse_levels("N5 - N3 special"), {"N5", "N4", "N3"})

    def test_fullwidth(self):
        self.assertEqual(parse_levels("Ｎ４＆Ｎ５"), {"N4", "N5"})

    def test_out_of_range_clamped(self):
        self.assertEqual(parse_levels("N6–N5 Listening Practice"), {"N5"})

    def test_no_level(self):
        self.assertEqual(parse_levels("No 231 Why We Feel Connected"), set())


if __name__ == "__main__":
    unittest.main()
