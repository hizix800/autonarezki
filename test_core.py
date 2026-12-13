import unittest

import core


class CoreHelpersTests(unittest.TestCase):
    def test_parse_seconds(self):
        self.assertEqual(core.parse_t("90"), 90)

    def test_parse_minutes_seconds(self):
        self.assertEqual(core.parse_t("12:30"), 750)

    def test_parse_hours_minutes_seconds(self):
        self.assertEqual(core.parse_t("1:02:03"), 3723)

    def test_empty_time(self):
        self.assertIsNone(core.parse_t(""))

    def test_reject_invalid_time(self):
        for value in ("1:60", "-1", "1:2:3:4", "abc"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    core.parse_t(value)

    def test_heatmap_offset(self):
        self.assertEqual(core.shift_heat(
            [{"start_time": 10, "end_time": 20, "value": 0.8}], 5
        ), [(5, 15, 0.8)])

    def test_format_time(self):
        self.assertEqual(core.hms(3661), "1:01:01")

    def test_bundled_font_can_be_loaded(self):
        font = core.load_font("Montserrat", 32)
        self.assertIsNotNone(font)

    def test_smoothing_short_signal_keeps_length(self):
        signal = [1.0, 2.0, 3.0]
        self.assertEqual(len(core._smooth(signal, 31)), len(signal))

    def test_normalize_scores_relative_scale(self):
        self.assertEqual(core.normalize_scores([2, 4, 6]), [0.0, 50.0, 100.0])

    def test_normalize_scores_equal_values(self):
        self.assertEqual(core.normalize_scores([3, 3]), [50.0, 50.0])

    def test_russian_keyboard_layout(self):
        self.assertEqual(core.russian_layout_to_latin("руддщ"), "hello")
        self.assertEqual(core.russian_layout_to_latin("https://"), "https://")


if __name__ == "__main__":
    unittest.main()
