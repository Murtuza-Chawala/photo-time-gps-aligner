"""External timestamps retain microseconds and UTC offsets on supported Pythons."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from photo_time_gps import load_track
from timeline import Timeline


class TimestampInputTests(unittest.TestCase):
    def test_fractional_gpx_and_timeline_timestamps(self):
        fractions = {
            "1": 100000,
            "27": 270000,
            "001": 1000,
            "0012": 1200,
            "12345": 123450,
            "123456": 123456,
            "1234567": 123456,
        }
        offsets = {"Z": 0, "+05:30": 330, "-05:00": -300}
        with tempfile.TemporaryDirectory() as directory:
            gpx = Path(directory) / "track.gpx"
            timeline = Path(directory) / "timeline.json"
            for fraction, microsecond in fractions.items():
                for offset, minutes in offsets.items():
                    with self.subTest(fraction=fraction, offset=offset):
                        stamp = f"2030-07-09T19:01:32.{fraction}{offset}"
                        expected = dt.datetime(
                            2030,
                            7,
                            9,
                            19,
                            1,
                            32,
                            microsecond,
                            tzinfo=dt.timezone(dt.timedelta(minutes=minutes)),
                        ).timestamp()
                        gpx.write_text(
                            '<gpx><trk><trkseg><trkpt lat="10" lon="20">'
                            f"<time>{stamp}</time></trkpt></trkseg></trk></gpx>"
                        )
                        timeline.write_text(
                            json.dumps(
                                {
                                    "rawSignals": [
                                        {
                                            "position": {
                                                "timestamp": stamp,
                                                "LatLng": "10°, 20°",
                                                "accuracyMeters": 4,
                                            }
                                        }
                                    ]
                                }
                            )
                        )
                        self.assertEqual(load_track(gpx)[0][0][0], expected)
                        self.assertEqual(Timeline(timeline).times, [expected])

    def test_gpx_time_accepts_surrounding_whitespace_and_lowercase_z(self):
        expected = dt.datetime(
            2030, 1, 1, 0, 0, 0, 123456, tzinfo=dt.timezone.utc
        ).timestamp()
        with tempfile.TemporaryDirectory() as directory:
            gpx = Path(directory) / "track.gpx"
            for stamp in (
                "\n  2030-01-01T00:00:00.1234567Z\n",
                "2030-01-01T00:00:00.1234567z",
                "\t 2030-01-01T00:00:00.1234567z \n",
            ):
                with self.subTest(stamp=stamp):
                    gpx.write_text(
                        '<gpx><trk><trkseg><trkpt lat="10" lon="20">'
                        f"<time>{stamp}</time></trkpt></trkseg></trk></gpx>"
                    )
                    self.assertEqual(load_track(gpx)[0][0][0], expected)

    def test_timeline_counts_non_text_timestamps_as_malformed(self):
        with tempfile.TemporaryDirectory() as directory:
            timeline = Path(directory) / "timeline.json"
            timeline.write_text(
                json.dumps(
                    {
                        "rawSignals": [
                            {
                                "position": {
                                    "timestamp": stamp,
                                    "LatLng": "10°, 20°",
                                    "accuracyMeters": 4,
                                }
                            }
                            for stamp in (None, 1893456000, "2030-01-01T00:00:00Z")
                        ]
                    }
                )
            )
            track = Timeline(timeline)
            self.assertEqual(track.stats["malformed"], 2)
            self.assertEqual(len(track.times), 1)

    def test_invalid_and_offset_free_timestamps_remain_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            gpx = Path(directory) / "track.gpx"
            for stamp in [
                "2030-02-30T19:01:32.27Z",
                "2030-07-09T19:01:32.badZ",
                "2030-07-09T19:01:32.27",
            ]:
                with self.subTest(stamp=stamp):
                    gpx.write_text(
                        '<gpx><trk><trkseg><trkpt lat="10" lon="20">'
                        f"<time>{stamp}</time></trkpt></trkseg></trk></gpx>"
                    )
                    with self.assertRaises(ValueError):
                        load_track(gpx)
