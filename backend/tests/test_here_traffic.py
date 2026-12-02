import unittest
from unittest.mock import patch

from app.services.here_traffic import parse_flow, normalize_incidents, choose_incident_interval


def _flow(jam_factors, closed_indexes=()):
    results = []
    for i, jam in enumerate(jam_factors):
        results.append({
            "currentFlow": {
                "jamFactor": jam,
                "traversability": "closed" if i in closed_indexes else "open",
            }
        })
    return {"results": results}


class TestHereTraffic(unittest.TestCase):
    def test_parse_flow_idle(self):
        parsed = parse_flow(_flow([0, 1.5, 3.9]))
        self.assertEqual(parsed["level"], "idle")
        self.assertEqual(parsed["jams"], 0)
        self.assertEqual(parsed["slow"], 0)
        self.assertAlmostEqual(parsed["max_jam"], 3.9)

    def test_parse_flow_slow(self):
        parsed = parse_flow(_flow([0, 4, 5.5]))
        self.assertEqual(parsed["level"], "slow")
        self.assertEqual(parsed["slow"], 2)
        self.assertEqual(parsed["jams"], 0)

    def test_parse_flow_congested(self):
        parsed = parse_flow(_flow([2, 7, 8]))
        self.assertEqual(parsed["level"], "congested")
        self.assertEqual(parsed["jams"], 2)

    def test_parse_flow_closed(self):
        parsed = parse_flow(_flow([1], closed_indexes={0}))
        self.assertEqual(parsed["level"], "congested")
        self.assertEqual(parsed["jams"], 1)

    def test_normalize_incident(self):
        payload = {"results": [{
            "incidentDetails": {"type": "trafficJam", "description": "Heavy traffic"},
            "location": {"shape": {"links": [{"points": [
                {"lat": 32.66, "lng": 35.10},
                {"lat": 32.67, "lng": 35.11},
            ]}]}},
        }]}
        normalized = normalize_incidents(payload)
        self.assertEqual(len(normalized), 1)
        self.assertEqual(normalized[0]["geometry"]["type"], "LineString")
        self.assertEqual(normalized[0]["geometry"]["coordinates"][0], [35.10, 32.66])
        self.assertEqual(normalized[0]["properties"]["iconCategory"], 6)
        self.assertEqual(normalized[0]["properties"]["magnitudeOfDelay"], 3)

    @patch("app.services.here_traffic.here_usage.snapshot")
    def test_choose_interval_normal(self, mock_snapshot):
        mock_snapshot.return_value = {"count": 10, "daily_cap": 1000, "low": False}
        self.assertEqual(choose_incident_interval("idle"), 1800)
        self.assertEqual(choose_incident_interval("slow"), 600)
        self.assertEqual(choose_incident_interval("congested"), 300)

    @patch("app.services.here_traffic.here_usage.snapshot")
    def test_choose_interval_low(self, mock_snapshot):
        mock_snapshot.return_value = {"count": 950, "daily_cap": 1000, "low": True}
        self.assertEqual(choose_incident_interval("congested"), 1800)

    @patch("app.services.here_traffic.here_usage.snapshot")
    def test_choose_interval_cap(self, mock_snapshot):
        mock_snapshot.return_value = {"count": 1000, "daily_cap": 1000, "low": True}
        self.assertEqual(choose_incident_interval("slow"), 1800)


if __name__ == "__main__":
    unittest.main()
