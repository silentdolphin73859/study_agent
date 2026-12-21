import unittest
from datetime import date

from timetable.errors import ParseError
from timetable.normalize import (
    date_of_week,
    monday_of,
    parse_periods,
    parse_term,
    parse_weekday,
    parse_weeks,
    term_start_date,
    to_xn_xq,
    to_xnm_xqm,
    to_xqh,
)


class TestWeekday(unittest.TestCase):
    def test_numeric_and_chinese(self):
        self.assertEqual(parse_weekday(1), 1)
        self.assertEqual(parse_weekday("7"), 7)
        self.assertEqual(parse_weekday("星期一"), 1)
        self.assertEqual(parse_weekday("周三"), 3)
        self.assertEqual(parse_weekday("星期日"), 7)
        self.assertEqual(parse_weekday("MONDAY"), 1)
        self.assertEqual(parse_weekday("fri"), 5)
        self.assertEqual(parse_weekday(0), 7)

    def test_invalid(self):
        with self.assertRaises(ParseError):
            parse_weekday("")
        with self.assertRaises(ParseError):
            parse_weekday(9)


class TestPeriods(unittest.TestCase):
    def test_various(self):
        self.assertEqual(parse_periods("1-2"), (1, 2))
        self.assertEqual(parse_periods("第1-2节"), (1, 2))
        self.assertEqual(parse_periods("1~2"), (1, 2))
        self.assertEqual(parse_periods([1, 2]), (1, 2))
        self.assertEqual(parse_periods(3), (3, 3))
        self.assertEqual(parse_periods("1,2"), (1, 2))
        self.assertEqual(parse_periods("3-4"), (3, 4))

    def test_invalid(self):
        with self.assertRaises(ParseError):
            parse_periods("")
        with self.assertRaises(ParseError):
            parse_periods("abc")


class TestWeeks(unittest.TestCase):
    def test_range(self):
        self.assertEqual(parse_weeks("1-16周").weeks, list(range(1, 17)))

    def test_odd(self):
        self.assertEqual(parse_weeks("1-16周(单)").weeks, [1, 3, 5, 7, 9, 11, 13, 15])

    def test_even(self):
        self.assertEqual(parse_weeks("2-10周（双）").weeks, [2, 4, 6, 8, 10])

    def test_multi_range(self):
        self.assertEqual(parse_weeks("1-8,10-16周").weeks, list(range(1, 9)) + list(range(10, 17)))

    def test_list_and_all(self):
        self.assertEqual(parse_weeks([3, 1, 2]).weeks, [1, 2, 3])
        self.assertEqual(len(parse_weeks("全周", default_weeks=10).weeks), 10)
        self.assertEqual(len(parse_weeks(None, default_weeks=8).weeks), 8)

    def test_invalid(self):
        with self.assertRaises(ParseError):
            parse_weeks("abc周")  # 无法解析的片段
        with self.assertRaises(ParseError):
            parse_weeks("1-16周单双")

    def test_chinese_numeral(self):
        # 「第一周」这类写法按中文数字可解析
        self.assertEqual(parse_weeks("第一周").weeks, [1])


class TestTerm(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(parse_term("2026-2027-1"), (2026, 1))
        self.assertEqual(parse_term("2026-2027-2"), (2026, 2))
        self.assertEqual(parse_term("20261"), (2026, 1))
        self.assertEqual(parse_term("2026-1"), (2026, 1))
        self.assertEqual(parse_term("2026秋"), (2026, 1))

    def test_codes(self):
        self.assertEqual(to_xqh("2026-2027-1"), "20261")
        self.assertEqual(to_xnm_xqm("2026-2027-1"), ("2026", "3"))
        self.assertEqual(to_xnm_xqm("2026-2027-2"), ("2026", "12"))
        self.assertEqual(to_xn_xq("2026-2027-1"), ("2026", "1"))

    def test_invalid(self):
        with self.assertRaises(ParseError):
            parse_term("")
        with self.assertRaises(ParseError):
            parse_term("abc")


class TestDates(unittest.TestCase):
    def test_term_start(self):
        self.assertEqual(term_start_date("2026-09-07"), date(2026, 9, 7))
        self.assertIsNone(term_start_date(None))
        with self.assertRaises(ParseError):
            term_start_date("not-a-date")

    def test_offsets(self):
        start = date(2026, 9, 7)  # 周一
        self.assertEqual(monday_of(start), start)
        self.assertEqual(date_of_week(start, 1, 1), date(2026, 9, 7))
        self.assertEqual(date_of_week(start, 1, 3), date(2026, 9, 9))
        self.assertEqual(date_of_week(start, 2, 1), date(2026, 9, 14))


if __name__ == "__main__":
    unittest.main()
