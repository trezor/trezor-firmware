# flake8: noqa: F403,F405
from common import *  # isort:skip

from trezor import strings


class TestStrings(unittest.TestCase):
    def test_format_amount(self):
        VECTORS = [
            (123456, 3, "123.456"),
            (4242, 7, "0.0004242"),
            (-123456, 3, "-123.456"),
            (-4242, 7, "-0.0004242"),
            (123, 5, "0.00123"),
            (100, 5, "0.001"),
            (123456789, 0, "123,456,789"),
            (100000000, 5, "1,000"),
            (100000001, 5, "1,000.00001"),
            (100001000, 5, "1,000.01"),
            (-100001000, 5, "-1,000.01"),
            (123_456_789_123_456_789_123_456_789, 18, "123,456,789.123456789123456789"),
        ]
        for v in VECTORS:
            self.assertEqual(strings.format_amount(v[0], v[1]), v[2])

    def test_format_plural_english(self):
        VECTORS = [
            ("We need {count} more {plural}", 1, "share", "We need 1 more share"),
            ("We need {count} more {plural}", 3, "share", "We need 3 more shares"),
            ("We need {count} more {plural}", 1, "candy", "We need 1 more candy"),
            ("We need {count} more {plural}", 7, "candy", "We need 7 more candies"),
            ("We need {count} more {plural}", 1, "key", "We need 1 more key"),
            ("We need {count} more {plural}", 5, "key", "We need 5 more keys"),
            ("We need {count} more {plural}", 1, "hash", "We need 1 more hash"),
            ("We need {count} more {plural}", 2, "hash", "We need 2 more hashes"),
            ("We need {count} more {plural}", 1, "fuzz", "We need 1 more fuzz"),
            ("We need {count} more {plural}", 2, "fuzz", "We need 2 more fuzzes"),
        ]
        for v in VECTORS:
            self.assertEqual(strings.format_plural_english(v[0], v[1], v[2]), v[3])

        with self.assertRaises(ValueError):
            strings.format_plural_english("Hello", 1, "share")

    def test_format_plural(self):
        VECTORS = [
            (
                "You are about to sign {count} {plural}",
                0,
                "action|actions",
                "You are about to sign 0 actions",
            ),
            (
                "You are about to sign {count} {plural}",
                1,
                "action|actions",
                "You are about to sign 1 action",
            ),
            (
                "You are about to sign {count} {plural}",
                3,
                "action|actions",
                "You are about to sign 3 actions",
            ),
            (
                "You are about to sign {count} {plural}",
                15,
                "action|actions",
                "You are about to sign 15 actions",
            ),
            (
                "Chystáte se podepsat {count} {plural}",
                0,
                "akci|akce|akcí",
                "Chystáte se podepsat 0 akcí",
            ),
            (
                "Chystáte se podepsat {count} {plural}",
                1,
                "akci|akce|akcí",
                "Chystáte se podepsat 1 akci",
            ),
            (
                "Chystáte se podepsat {count} {plural}",
                3,
                "akci|akce|akcí",
                "Chystáte se podepsat 3 akce",
            ),
            (
                "Chystáte se podepsat {count} {plural}",
                15,
                "akci|akce|akcí",
                "Chystáte se podepsat 15 akcí",
            ),
        ]
        for v in VECTORS:
            self.assertEqual(strings.format_plural(v[0], v[1], v[2]), v[3])

        with self.assertRaises(ValueError):
            strings.format_plural("Hello", 1, "share")

    def test_format_duration_ms(self):
        VECTORS = [
            (0, "0 milliseconds"),
            (1, "1 millisecond"),
            (999, "999 milliseconds"),
            (1000, "1 second"),
            (2345, "2 seconds"),
            (59999, "59 seconds"),
            (60 * 1000, "1 minute"),
            (119 * 1000, "1 minute"),
            (120 * 1000, "2 minutes"),
            (59 * 60 * 1000, "59 minutes"),
            (60 * 60 * 1000, "1 hour"),
            (119 * 60 * 1000, "1 hour"),
            (3 * 60 * 60 * 1000, "3 hours"),
            (23 * 60 * 60 * 1000, "23 hours"),
            (24 * 60 * 60 * 1000, "1 day"),
            (47 * 60 * 60 * 1000, "1 day"),
            (48 * 60 * 60 * 1000, "2 days"),
        ]

        for v in VECTORS:
            self.assertEqual(strings.format_duration_ms(v[0]), v[1])

    def test_format_duration(self):
        VECTORS = [
            (0, "0 seconds"),
            (1, "1 second"),
            (59, "59 seconds"),
            (60, "1 minute"),
            (61, "1 minute 1 second"),
            (60 * 60, "1 hour"),
            # zero components are omitted, even in the middle
            (60 * 60 + 1, "1 hour 1 second"),
            (60 * 60 + 61, "1 hour 1 minute 1 second"),
            (24 * 60 * 60, "1 day"),
            (
                2 * 24 * 60 * 60 + 3 * 60 * 60 + 4 * 60 + 5,
                "2 days 3 hours 4 minutes 5 seconds",
            ),
            (365 * 24 * 60 * 60, "365 days"),
        ]
        for value, expected in VECTORS:
            self.assertEqual(strings.format_duration(value), expected)

    def test_format_timestamp(self):
        VECTORS = [
            (0, "1970-01-01 00:00:00Z"),
            (123456, "1970-01-02 10:17:36Z"),
            (246912, "1970-01-03 20:35:12Z"),
            (370368, "1970-01-05 06:52:48Z"),
            (493824, "1970-01-06 17:10:24Z"),
            (10000, "1970-01-01 02:46:40Z"),
            (12355678, "1970-05-24 00:07:58Z"),
            (24701356, "1970-10-13 21:29:16Z"),
            (37047034, "1971-03-05 18:50:34Z"),
            (49392712, "1971-07-26 16:11:52Z"),
            (1610057224, "2021-01-07 22:07:04Z"),
            (1610806549, "2021-01-16 14:15:49Z"),
            (1611555874, "2021-01-25 06:24:34Z"),
            (1612305199, "2021-02-02 22:33:19Z"),
            (1613054524, "2021-02-11 14:42:04Z"),
            (1613803849, "2021-02-20 06:50:49Z"),
            (1614553174, "2021-02-28 22:59:34Z"),
            (1615302499, "2021-03-09 15:08:19Z"),
            (1616051824, "2021-03-18 07:17:04Z"),
            (1616801149, "2021-03-26 23:25:49Z"),
            (1617550474, "2021-04-04 15:34:34Z"),
            (1618299799, "2021-04-13 07:43:19Z"),
            (1619049124, "2021-04-21 23:52:04Z"),
            (1619798449, "2021-04-30 16:00:49Z"),
            (1620547774, "2021-05-09 08:09:34Z"),
            (1621297099, "2021-05-18 00:18:19Z"),
            (1622046424, "2021-05-26 16:27:04Z"),
            (1622795749, "2021-06-04 08:35:49Z"),
            (1623545074, "2021-06-13 00:44:34Z"),
            (1624294399, "2021-06-21 16:53:19Z"),
            (1625043724, "2021-06-30 09:02:04Z"),
            (1625793049, "2021-07-09 01:10:49Z"),
            (1626542374, "2021-07-17 17:19:34Z"),
            (1627291699, "2021-07-26 09:28:19Z"),
            (1628041024, "2021-08-04 01:37:04Z"),
            (1628790349, "2021-08-12 17:45:49Z"),
            (1629539674, "2021-08-21 09:54:34Z"),
            (1630288999, "2021-08-30 02:03:19Z"),
            (1631038324, "2021-09-07 18:12:04Z"),
            (1631787649, "2021-09-16 10:20:49Z"),
            (1632536974, "2021-09-25 02:29:34Z"),
            (1633286299, "2021-10-03 18:38:19Z"),
            (1634035624, "2021-10-12 10:47:04Z"),
            (1634784949, "2021-10-21 02:55:49Z"),
            (1635534274, "2021-10-29 19:04:34Z"),
            (1636283599, "2021-11-07 11:13:19Z"),
            (1637032924, "2021-11-16 03:22:04Z"),
            (1637782249, "2021-11-24 19:30:49Z"),
            (1638531574, "2021-12-03 11:39:34Z"),
            (1639280899, "2021-12-12 03:48:19Z"),
            (1640030224, "2021-12-20 19:57:04Z"),
            (1640779549, "2021-12-29 12:05:49Z"),
            (1641528874, "2022-01-07 04:14:34Z"),
            (976838400, "2000-12-15 00:00:00Z"),
            (976838399, "2000-12-14 23:59:59Z"),
            (976838401, "2000-12-15 00:00:01Z"),
            (1119398400, "2005-06-22 00:00:00Z"),
            (1119398399, "2005-06-21 23:59:59Z"),
            (1119398401, "2005-06-22 00:00:01Z"),
            (1261958400, "2009-12-28 00:00:00Z"),
            (1261958399, "2009-12-27 23:59:59Z"),
            (1261958401, "2009-12-28 00:00:01Z"),
            (1404518400, "2014-07-05 00:00:00Z"),
            (1404518399, "2014-07-04 23:59:59Z"),
            (1404518401, "2014-07-05 00:00:01Z"),
            (1547078400, "2019-01-10 00:00:00Z"),
            (1547078399, "2019-01-09 23:59:59Z"),
            (1547078401, "2019-01-10 00:00:01Z"),
            (1689638400, "2023-07-18 00:00:00Z"),
            (1689638399, "2023-07-17 23:59:59Z"),
            (1689638401, "2023-07-18 00:00:01Z"),
            (1832198400, "2028-01-23 00:00:00Z"),
            (1832198399, "2028-01-22 23:59:59Z"),
            (1832198401, "2028-01-23 00:00:01Z"),
            (1891987200, "2029-12-15 00:00:00Z"),
            (1891987199, "2029-12-14 23:59:59Z"),
            (1891987201, "2029-12-15 00:00:01Z"),
            (2747347200, "2057-01-22 00:00:00Z"),
            (2747347199, "2057-01-21 23:59:59Z"),
            (2747347201, "2057-01-22 00:00:01Z"),
            (3602707200, "2084-03-01 00:00:00Z"),
            (3602707199, "2084-02-29 23:59:59Z"),
            (3602707201, "2084-03-01 00:00:01Z"),
            (7982409599, "2222-12-14 23:59:59Z"),
            (7982409600, "2222-12-15 00:00:00Z"),
            (7982409601, "2222-12-15 00:00:01Z"),
        ]

        for v in VECTORS:
            self.assertEqual(strings.format_timestamp(v[0]), v[1])

        strings.format_timestamp(1616057224)

    def test_format_timestamp_range(self):
        TESTS = [
            (0, "1970-01-01 00:00:00Z"),
            (253402300799, "9999-12-31 23:59:59Z"),
            # out of the date range: a note and the number with grouped digits
            (-1, "Before year 1970:\n-1"),
            (-123456, "Before year 1970:\n-123 456"),
            (-(2**63), "Before year 1970:\n-9 223 372 036 854 775 808"),
            # 10000-01-01 00:00:00
            (253402300800, "After year 9999:\n253 402 300 800"),
            # 67562-10-23 12:00:00, `utime.gmtime1970()` would show 2026-10-23
            (2069909121600, "After year 9999:\n2 069 909 121 600"),
            (2**64 - 1, "After year 9999:\n18 446 744 073 709 551 615"),
            (2**256 - 1, "After year 9999:\n" + strings.chunkify_number(2**256 - 1)),
        ]
        for timestamp, expected in TESTS:
            self.assertEqual(strings.format_timestamp(timestamp), expected)

        # a custom separator, as used for Stellar
        self.assertEqual(
            strings.format_timestamp(-1, note_sep=" "), "Before year 1970: -1"
        )


if __name__ == "__main__":
    unittest.main()
