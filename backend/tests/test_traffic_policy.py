import unittest
from unittest.mock import patch

from app.services.traffic_poller import choose_interval, classify_incidents


class TestTrafficPolicy(unittest.TestCase):
    def test_classify_incidents_empty(self):
        self.assertEqual(classify_incidents([]), (0, 0))

    def test_classify_incidents_severe_magnitude_of_delay(self):
        incidents = [
            {"properties": {"magnitudeOfDelay": 3, "iconCategory": 1}},
            {"properties": {"magnitudeOfDelay": 4, "iconCategory": 0}},
        ]
        self.assertEqual(classify_incidents(incidents), (2, 2))

    def test_classify_incidents_severe_icon_categories(self):
        incidents = [
            {"properties": {"magnitudeOfDelay": 1, "iconCategory": 6}},
            {"properties": {"magnitudeOfDelay": 0, "iconCategory": 8}},
        ]
        self.assertEqual(classify_incidents(incidents), (2, 2))

    def test_classify_incidents_non_severe(self):
        incidents = [
            {"properties": {"magnitudeOfDelay": 0, "iconCategory": 0}},
            {"properties": {"magnitudeOfDelay": 1, "iconCategory": 1}},
            {"properties": {"magnitudeOfDelay": 2, "iconCategory": 3}},
        ]
        self.assertEqual(classify_incidents(incidents), (0, 3))

    def test_classify_incidents_missing_and_invalid_properties(self):
        incidents = [
            {},
            {"properties": None},
            {"properties": {}},
            {"properties": {"magnitudeOfDelay": "bad", "iconCategory": "bad"}},
            {"properties": {"magnitudeOfDelay": True, "iconCategory": False}},
            None,
            "not-a-dict",
        ]
        self.assertEqual(classify_incidents(incidents), (0, len(incidents)))

    @patch("app.services.traffic_poller.tomtom_usage.snapshot")
    def test_choose_interval_normal_quota(self, mock_snapshot):
        mock_snapshot.return_value = {
            "date": "2026-12-02",
            "count": 10,
            "budget": 200,
            "remaining": 190,
            "low": False,
            "blocked_until": 0.0,
            "last_status": 200,
        }
        self.assertEqual(choose_interval(0, 0), 1800)
        self.assertEqual(choose_interval(0, 1), 600)
        self.assertEqual(choose_interval(1, 1), 300)

    @patch("app.services.traffic_poller.tomtom_usage.snapshot")
    def test_choose_interval_low_quota(self, mock_snapshot):
        mock_snapshot.return_value = {
            "date": "2026-12-02",
            "count": 160,
            "budget": 200,
            "remaining": 40,
            "low": True,
            "blocked_until": 0.0,
            "last_status": 200,
        }
        self.assertEqual(choose_interval(0, 0), 1800)
        self.assertEqual(choose_interval(0, 1), 1800)
        self.assertEqual(choose_interval(1, 1), 1800)

    @patch("app.services.traffic_poller.tomtom_usage.snapshot")
    def test_choose_interval_exhausted_quota(self, mock_snapshot):
        mock_snapshot.return_value = {
            "date": "2026-12-02",
            "count": 200,
            "budget": 200,
            "remaining": 0,
            "low": True,
            "blocked_until": 0.0,
            "last_status": 200,
        }
        self.assertEqual(choose_interval(2, 5), 1800)


if __name__ == "__main__":
    unittest.main()
