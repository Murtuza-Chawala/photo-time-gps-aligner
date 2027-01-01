"""End-to-end GPS-only checks using synthetic TIFF RAW bytes, never personal media."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import photo_time_gps as app
from examples.make_photos import write_tiff


def synthetic_raw(path, stamp, seed=0):
    write_tiff(path, seed=seed)
    subprocess.run(
        [
            "exiftool",
            "-overwrite_original",
            f"-DateTimeOriginal={stamp}",
            "-OffsetTimeOriginal=-05:00",
            str(path),
        ],
        capture_output=True,
        check=True,
    )


class SyntheticFixtureTests(unittest.TestCase):
    def test_seed_changes_only_pixel_strip(self):
        with tempfile.TemporaryDirectory() as directory:
            default = Path(directory) / "default.ARW"
            seeded = Path(directory) / "seeded.ARW"
            integration = Path(directory) / "integration.ARW"
            write_tiff(default)
            for seed in (0, 1, 42, 248):
                with self.subTest(seed=seed):
                    write_tiff(seeded, seed=seed)
                    self.assertEqual(
                        seeded.read_bytes()[:-8], default.read_bytes()[:-8]
                    )
                    self.assertEqual(
                        seeded.read_bytes()[-8:], bytes(range(seed, seed + 8))
                    )
                    # Inspect the same bytes before ExifTool attaches metadata.
                    with patch("test_integration.subprocess.run"):
                        synthetic_raw(integration, "2030:07:09 20:00:00", seed=seed)
                    self.assertEqual(integration.read_bytes(), seeded.read_bytes())


@unittest.skipUnless(shutil.which("exiftool"), "ExifTool required for integration test")
class IntegrationTests(unittest.TestCase):
    def test_case_only_rename_preserves_and_restores_synthetic_raw(self):
        for name in ("DSC0001.arw", "dsc0001.arw"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                photos = root / "photos"
                photos.mkdir()
                original = photos / name
                synthetic_raw(original, "2030:07:09 20:00:00")
                original_bytes = original.read_bytes()
                backup = root / "recovery"

                def cli(*args):
                    result = subprocess.run(
                        [sys.executable, app.__file__, *map(str, args)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(
                        result.returncode, 0, result.stdout + result.stderr
                    )

                cli("plan", photos, "--rename", "--backup", backup)
                self.assertEqual(original.read_bytes(), original_bytes)
                manifest = app.load(backup)
                self.assertEqual(manifest["records"][0]["original"], name)
                self.assertEqual(
                    {
                        key: manifest[key]
                        for key in (
                            "max_gap",
                            "timeline_max_gap",
                            "stationary_radius",
                            "stationary_max_gap",
                            "max_accuracy",
                            "gpx_gap_policy",
                        )
                    },
                    {
                        "max_gap": 60,
                        "timeline_max_gap": 600,
                        "stationary_radius": 50,
                        "stationary_max_gap": 3600,
                        "max_accuracy": 50,
                        "gpx_gap_policy": "auto",
                    },
                )
                cli("apply", "--backup", backup)
                self.assertEqual((photos / "DSC0001.ARW").read_bytes(), original_bytes)
                self.assertEqual(
                    [
                        path.name
                        for path in photos.iterdir()
                        if path.suffix.lower() == ".arw"
                    ],
                    ["DSC0001.ARW"],
                )
                cli("verify", "--backup", backup)
                self.assertEqual(
                    json.loads((backup / "verification.json").read_text())["failures"],
                    [],
                )
                cli("restore", "--backup", backup, "--output", root / "restored")
                self.assertEqual(
                    (root / "restored" / name).read_bytes(), original_bytes
                )

    def test_apply_ignores_non_photo_entries_but_rejects_new_real_photo(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            photos = root / "photos"
            photos.mkdir()
            original = photos / "camera.ARW"
            synthetic_raw(original, "2030:07:09 20:00:00")
            original_bytes = original.read_bytes()
            outside = root / "outside.ARW"
            outside.write_bytes(b"unselected target")
            alias = photos / "alias.ARW"
            alias.symlink_to(outside)
            subfolder = photos / "backup.arw"
            subfolder.mkdir()
            sentinel = subfolder / "keep.txt"
            sentinel.write_bytes(b"unselected directory")
            backup = root / "recovery"

            def cli(*args):
                return subprocess.run(
                    [sys.executable, app.__file__, *map(str, args)],
                    capture_output=True,
                    text=True,
                    check=False,
                )

            result = cli("plan", photos, "--rename", "--backup", backup)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(
                [record["original"] for record in app.load(backup)["records"]],
                [original.name],
            )
            extra = photos / "new.ARW"
            extra.write_bytes(original_bytes)
            result = cli("apply", "--backup", backup)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("New photos appeared after planning", result.stderr)
            self.assertIn(extra.name, result.stderr)
            self.assertEqual(extra.read_bytes(), original_bytes)
            self.assertEqual(original.read_bytes(), original_bytes)
            extra.unlink()

            for command in ("apply", "verify"):
                result = cli(command, "--backup", backup)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(alias.is_symlink())
            self.assertEqual(alias.readlink(), outside)
            self.assertEqual(outside.read_bytes(), b"unselected target")
            self.assertEqual(sentinel.read_bytes(), b"unselected directory")
            cli_restore = cli(
                "restore", "--backup", backup, "--output", root / "restored"
            )
            self.assertEqual(
                cli_restore.returncode, 0, cli_restore.stdout + cli_restore.stderr
            )
            self.assertEqual(
                (root / "restored" / original.name).read_bytes(), original_bytes
            )

    def test_fractional_actual_survives_plan_apply_verify_and_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            photos = root / "photos"
            photos.mkdir()
            original = photos / "reference.ARW"
            synthetic_raw(original, "2030:07:09 21:00:00")
            original_bytes = original.read_bytes()
            backup = root / "recovery"

            def cli(*args):
                result = subprocess.run(
                    [sys.executable, app.__file__, *map(str, args)],
                    capture_output=True,
                    check=False,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            cli(
                "plan",
                photos,
                "--reference",
                "reference.ARW",
                "--actual",
                "2030-07-09T20:59:58.27-05:00",
                "--timezone",
                "America/Chicago",
                "--backup",
                backup,
            )
            manifest = app.load(backup)
            self.assertEqual(manifest["actual"], "2030-07-09T20:59:58.27-05:00")
            self.assertEqual(
                manifest["records"][0]["corrected"], "2030-07-09T20:59:58.270000-05:00"
            )
            cli("apply", "--backup", backup)
            cli("verify", "--backup", backup)
            self.assertEqual(
                json.loads((backup / "verification.json").read_text())["failures"], []
            )
            cli("restore", "--backup", backup, "--output", root / "restored")
            self.assertEqual(
                (root / "restored" / original.name).read_bytes(), original_bytes
            )

    def test_gps_match_with_altitude_clears_stale_accuracy_in_exif_and_xmp(self):
        self._gps_match_with_altitude_and_xmp("Other synthetic toolkit 1.0")

    def test_gps_match_preserves_absent_toolkit_with_other_xmp(self):
        self._gps_match_with_altitude_and_xmp("")

    def _gps_match_with_altitude_and_xmp(self, toolkit):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            photos = root / "photos"
            photos.mkdir()
            photo = photos / "photo.ARW"
            synthetic_raw(photo, "2030:07:09 20:00:00")
            subprocess.run(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-GPS:GPSHPositioningError=50",
                    "-XMP-exif:GPSHPositioningError=50",
                    "-GPS:GPSDOP=42",
                    "-GPS:GPSStatus#=A",
                    "-GPS:GPSMeasureMode=3",
                    "-GPS:GPSSatellites=08",
                    "-GPS:GPSDifferential#=1",
                    "-XMP-exif:GPSDOP=42",
                    "-XMP-exif:GPSStatus#=A",
                    "-XMP-exif:GPSMeasureMode=3",
                    "-XMP-exif:GPSSatellites=08",
                    "-XMP-exif:GPSDifferential#=1",
                    "-GPS:GPSDestLatitude=19",
                    "-GPS:GPSDestLatitudeRef=N",
                    "-GPS:GPSSpeed=12",
                    "-GPS:GPSSpeedRef=K",
                    "-XMP-exif:GPSLatitude=-1.5",
                    "-XMP-exif:GPSLongitude=-2.5",
                    "-XMP-exif:GPSAltitude=50",
                    "-XMP-exif:GPSAltitudeRef#=1",
                    "-XMP-exif:GPSDateTime=2029:01:01 12:00:00Z",
                    "-XMP-exif:GPSMapDatum=Old",
                    "-XMP-exif:GPSProcessingMethod=MANUAL",
                    "-XMP-dc:Description=keep this synthetic description",
                    f"-XMP-x:XMPToolkit={toolkit}",
                    "-XMP-iptcExt:LocationCreatedGPSLatitude=45.5",
                    "-XMP-iptcExt:LocationCreatedGPSLongitude=65",
                    "-XMP-iptcExt:LocationCreatedGPSAltitude=5",
                    "-XMP-iptcExt:LocationCreatedGPSAltitudeRef#=1",
                    "-XMP-iptcExt:LocationCreatedCity=Bern",
                    "-XMP-iptcExt:LocationShownGPSLatitude=47",
                    "-XMP-exif:GPSDestLatitude=12.5",
                    "-XMP-exif:GPSDestLongitude=22.5",
                    str(photo),
                ],
                capture_output=True,
                check=True,
            )
            original = photo.read_bytes()
            orig_tags = app.exif([photo], all_tags=True)[0]
            self.assertTrue(app.XMP_CAPTURE_FIX_KEYS <= orig_tags.keys())
            self.assertEqual(orig_tags.get("XMP-x:XMPToolkit"), toolkit or None)
            gpx = root / "track.gpx"
            gpx.write_text(
                '<gpx><trk><trkseg><trkpt lat="10" lon="20"><ele>424</ele><time>2030-07-10T00:59:59Z</time></trkpt><trkpt lat="10" lon="20"><ele>424</ele><time>2030-07-10T01:00:01Z</time></trkpt></trkseg></trk></gpx>'
            )
            backup = root / "recovery"
            for args in [
                ("plan", photos, "--gps-only", "--gpx", gpx, "--backup", backup),
                ("apply", "--backup", backup),
                ("verify", "--backup", backup),
            ]:
                result = subprocess.run(
                    [sys.executable, app.__file__, *map(str, args)],
                    capture_output=True,
                    check=False,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            tags = app.exif([photo], all_tags=True)[0]
            self.assertEqual(tags["GPS:GPSAltitude"], 424)
            self.assertEqual(tags["GPS:GPSMapDatum"], "WGS-84")
            self.assertEqual(tags.get("XMP-x:XMPToolkit"), toolkit or None)
            self.assertEqual([k for k in tags if "GPSHPositioningError" in k], [])
            self.assertFalse(app.XMP_CAPTURE_FIX_KEYS & tags.keys())
            self.assertEqual(tags["XMP-iptcExt:LocationCreatedCity"], "Bern")
            self.assertEqual(tags["XMP-iptcExt:LocationShownGPSLatitude"], 47)
            self.assertEqual(
                tags["XMP-dc:Description"], "keep this synthetic description"
            )
            self.assertEqual(tags["XMP-exif:GPSDestLatitude"], 12.5)
            self.assertEqual(tags["XMP-exif:GPSDestLongitude"], 22.5)
            for tag in app.GPS_FIX_QUALITY_TAGS:
                self.assertNotIn("GPS:" + tag, tags)
                self.assertNotIn("XMP-exif:" + tag, tags)
            self.assertEqual(tags["GPS:GPSDestLatitude"], 19)
            self.assertEqual(tags["GPS:GPSSpeed"], 12)
            # Verify notices a later change to a GPS tag it never writes.
            subprocess.run(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-P",
                    "-GPS:GPSDestLatitude=1",
                    str(photo),
                ],
                capture_output=True,
                check=True,
            )
            result = subprocess.run(
                [sys.executable, app.__file__, "verify", "--backup", str(backup)],
                capture_output=True,
                check=False,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            failures = json.loads((backup / "verification.json").read_text())[
                "failures"
            ]
            self.assertIn("GPS:GPSDestLatitude", failures[0]["error"])
            result = subprocess.run(
                [
                    sys.executable,
                    app.__file__,
                    "restore",
                    "--backup",
                    str(backup),
                    "--output",
                    str(root / "restored"),
                ],
                capture_output=True,
                check=False,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((root / "restored" / photo.name).read_bytes(), original)

    def test_only_missing_gps_keeps_a_position_stored_only_in_xmp(self):
        for prefix in ("XMP-exif:", "XMP-iptcExt:LocationCreated"):
            with (
                self.subTest(prefix=prefix),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory).resolve()
                photos = root / "photos"
                photos.mkdir()
                tagged, untagged = photos / "tagged.ARW", photos / "untagged.ARW"
                for photo in (tagged, untagged):
                    synthetic_raw(photo, "2030:07:09 20:00:00")
                subprocess.run(
                    [
                        "exiftool",
                        "-overwrite_original",
                        f"-{prefix}GPSLatitude=45",
                        f"-{prefix}GPSLongitude=-75",
                        str(tagged),
                    ],
                    capture_output=True,
                    check=True,
                )
                original = tagged.read_bytes()
                gpx = root / "track.gpx"
                gpx.write_text(
                    '<gpx><trk><trkseg><trkpt lat="10" lon="20"><time>2030-07-10T00:59:59Z</time></trkpt><trkpt lat="10" lon="20"><time>2030-07-10T01:00:01Z</time></trkpt></trkseg></trk></gpx>'
                )

                def cli(*args):
                    return subprocess.run(
                        [sys.executable, app.__file__, *map(str, args)],
                        capture_output=True,
                        check=False,
                        text=True,
                    )

                plan = ("plan", photos, "--gps-only", "--gpx", gpx, "--backup")
                # A plan saved before XMP positions counted selects the tagged photo too.
                self.assertEqual(cli(*plan, root / "old").returncode, 0)
                manifest = app.load(root / "old")
                manifest["only_missing_gps"] = True
                app.save(root / "old" / "manifest.json", manifest)
                result = cli("apply", "--backup", root / "old")
                self.assertIn("Create a new plan", result.stderr)
                self.assertEqual(tagged.read_bytes(), original)

                for args in [
                    (*plan, root / "new", "--only-missing-gps"),
                    ("apply", "--backup", root / "new"),
                    ("verify", "--backup", root / "new"),
                ]:
                    result = cli(*args)
                    self.assertEqual(
                        result.returncode, 0, result.stdout + result.stderr
                    )
                self.assertEqual(tagged.read_bytes(), original)
                tags = app.exif([untagged], all_tags=True)[0]
                self.assertEqual(tags["GPS:GPSLatitude"], 10)

    def test_gps_match_without_altitude_clears_last_xmp_fix_and_restores(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            photos = root / "photos"
            photos.mkdir()
            photo = photos / "photo.ARW"
            synthetic_raw(photo, "2030:07:09 20:00:00")
            subprocess.run(
                [
                    "exiftool",
                    "-overwrite_original",
                    "-XMP-exif:GPSLatitude=1.5",
                    "-XMP-exif:GPSLongitude=2.5",
                    "-XMP-exif:GPSAltitude=50",
                    "-XMP-exif:GPSAltitudeRef#=1",
                    "-XMP-exif:GPSHPositioningError=5",
                    str(photo),
                ],
                capture_output=True,
                check=True,
            )
            original = photo.read_bytes()
            prior_tags = app.exif([photo], all_tags=True)[0]
            self.assertIn("XMP-x:XMPToolkit", prior_tags)
            raw_offset, raw_length = app.strip(prior_tags, len(original))
            original_pixels = original[raw_offset : raw_offset + raw_length]
            gpx = root / "track.gpx"
            gpx.write_text(
                '<gpx><trk><trkseg><trkpt lat="-10" lon="-20"><time>2030-07-10T00:59:59Z</time></trkpt><trkpt lat="-10" lon="-20"><time>2030-07-10T01:00:01Z</time></trkpt></trkseg></trk></gpx>'
            )
            backup = root / "recovery"
            for args in [
                ("plan", photos, "--gps-only", "--gpx", gpx, "--backup", backup),
                ("apply", "--backup", backup),
                ("verify", "--backup", backup),
                ("restore", "--backup", backup, "--output", root / "restored"),
            ]:
                result = subprocess.run(
                    [sys.executable, app.__file__, *map(str, args)],
                    capture_output=True,
                    check=False,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            tags = app.exif([photo], all_tags=True)[0]
            self.assertEqual(tags["GPS:GPSLatitude"], 10)
            self.assertEqual(tags["GPS:GPSLatitudeRef"], "S")
            self.assertEqual(tags["GPS:GPSLongitude"], 20)
            self.assertEqual(tags["GPS:GPSLongitudeRef"], "W")
            self.assertEqual(tags["GPS:GPSMapDatum"], "WGS-84")
            self.assertFalse(app.XMP_CAPTURE_FIX_KEYS & tags.keys())
            self.assertNotIn("GPS:GPSAltitude", tags)
            self.assertNotIn("GPS:GPSAltitudeRef", tags)
            current = photo.read_bytes()
            offset, length = app.strip(tags, len(current))
            self.assertEqual(current[offset : offset + length], original_pixels)
            self.assertEqual((root / "restored" / photo.name).read_bytes(), original)

    def test_gps_only_preserves_dates_names_and_unmatched_bytes_and_can_repeat(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            photos = root / "photos"
            photos.mkdir()
            synthetic_raw(photos / "keep-this-name.ARW", "2030:07:09 20:00:00")
            synthetic_raw(photos / "unmatched.ARW", "2030:07:09 21:00:00")
            originals = {p.name: p.read_bytes() for p in photos.iterdir()}
            times = {p.name: p.stat().st_mtime_ns for p in photos.iterdir()}
            gpx = root / "track.gpx"
            gpx.write_text(
                '<gpx><trk><trkseg><trkpt lat="10" lon="20"><time>2030-07-10T00:59:59Z</time></trkpt><trkpt lat="10" lon="20"><time>2030-07-10T01:00:01Z</time></trkpt></trkseg></trk></gpx>'
            )

            def cli(*args):
                result = subprocess.run(
                    [sys.executable, str(Path(app.__file__)), *map(str, args)],
                    capture_output=True,
                    check=False,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            for name in ["first-backup", "second-backup"]:
                backup = root / name
                cli(
                    "plan",
                    photos,
                    "--gps-only",
                    "--gpx",
                    gpx,
                    "--gpx",
                    gpx,
                    "--backup",
                    backup,
                )
                self.assertEqual(len(app.load(backup)["gpx_sources"]), 2)
                manifest = app.load(backup)
                self.assertFalse(manifest["correct_time"])
                self.assertFalse(manifest["rename"])
                self.assertIsNone(manifest["reference"])
                cli("apply", "--backup", backup)
                cli("verify", "--backup", backup)
                result = json.loads((backup / "verification.json").read_text())
                self.assertEqual(result["checked"], 2)
                self.assertEqual(result["gps_matched"], 1)
                self.assertEqual(result["failures"], [])
                self.assertEqual({p.name for p in photos.glob("*.ARW")}, set(originals))
                for p in photos.glob("*.ARW"):
                    self.assertAlmostEqual(
                        p.stat().st_mtime_ns / 1e9, times[p.name] / 1e9, places=4
                    )
                self.assertEqual(
                    (photos / "unmatched.ARW").read_bytes(), originals["unmatched.ARW"]
                )
                self.assertTrue(Path(result["unmatched_report"]).exists())
            # Fill only the remaining photo; keep the already tagged file byte-identical.
            tagged = photos / "keep-this-name.ARW"
            tagged_bytes = tagged.read_bytes()
            gpx.write_text(
                '<gpx creator="Recorded in Geo Tracker for Android"><trk><trkseg><trkpt lat="10" lon="20"><time>2030-07-10T01:57:00Z</time></trkpt><trkpt lat="10" lon="20"><time>2030-07-10T02:03:00Z</time></trkpt></trkseg></trk></gpx>'
            )
            cli(
                "plan",
                photos,
                "--gps-only",
                "--only-missing-gps",
                "--gpx",
                gpx,
                "--backup",
                root / "fill-backup",
            )
            self.assertEqual(len(app.load(root / "fill-backup")["records"]), 1)
            self.assertEqual(
                app.load(root / "fill-backup")["records"][0]["gps"]["method"],
                "stationary_estimate",
            )
            cli("apply", "--backup", root / "fill-backup")
            cli("verify", "--backup", root / "fill-backup")
            self.assertEqual(tagged.read_bytes(), tagged_bytes)
            cli(
                "restore",
                "--backup",
                root / "first-backup",
                "--output",
                root / "restored",
            )
            for name, data in originals.items():
                self.assertEqual((root / "restored" / name).read_bytes(), data)


@unittest.skipUnless(shutil.which("exiftool"), "ExifTool required for integration test")
class InterruptedRunTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.photos = self.root / "photos"
        self.photos.mkdir()
        self.backup = self.root / "recovery"
        self.originals = {}
        for i in range(3):
            name = f"frame-{i}.ARW"
            photo = self.photos / name
            synthetic_raw(photo, f"2030:07:09 20:00:{i:02d}", seed=i)
            self.originals[name] = photo.read_bytes()
        self.cli(
            "plan",
            self.photos,
            "--reference",
            "frame-0.ARW",
            "--actual",
            "2030-07-09T19:59:00-05:00",
            "--timezone",
            "America/Chicago",
            "--rename",
            "--backup",
            self.backup,
        )
        self.records = app.load(self.backup)["records"]

    def cli(self, *args, succeeds=True):
        result = subprocess.run(
            [sys.executable, app.__file__, *map(str, args)],
            capture_output=True,
            text=True,
            check=False,
        )
        if succeeds:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def journal(self, phase, written, renamed):
        app.save(
            self.backup / "state.json",
            {"phase": phase, "written": written, "renamed": renamed},
        )

    def assert_restored(self):
        restored = self.root / "restored"
        self.cli("restore", "--backup", self.backup, "--output", restored)
        self.assertEqual(
            {p.name: p.read_bytes() for p in restored.iterdir()}, self.originals
        )

    def assert_resumed(self):
        self.cli("apply", "--backup", self.backup, "--workers", 1)
        self.cli("verify", "--backup", self.backup)
        report = json.loads((self.backup / "verification.json").read_text())
        self.assertEqual(report["checked"], 3)
        self.assertEqual(report["failures"], [])
        state = json.loads((self.backup / "state.json").read_text())
        self.assertEqual(state["phase"], "complete")
        self.assertEqual(sorted(state["written"]), [0, 1, 2])
        self.assertEqual(sorted(state["renamed"]), [0, 1, 2])
        expected = {r["target"] for r in self.records}
        self.assertEqual({p.name for p in self.photos.glob("*.ARW")}, expected)
        self.assert_restored()

    def test_resume_interrupted_write(self):
        # Generate real corrected files, then reconstruct a mid-write snapshot:
        # one committed stage, an incomplete stage plus original, and an original.
        self.cli("apply", "--backup", self.backup, "--workers", 1)
        first, second, third = self.records
        first_bytes = (self.photos / first["target"]).read_bytes()
        (self.photos / first["target"]).rename(self.photos / first["stage"])
        for record in (second, third):
            (self.photos / record["target"]).unlink()
            (self.photos / record["original"]).write_bytes(
                self.originals[record["original"]]
            )
        (self.photos / second["stage"]).write_bytes(b"incomplete synthetic stage")
        self.journal("write", [0], [])

        self.assert_resumed()
        # The already committed file must not be corrected a second time.
        self.assertEqual((self.photos / first["target"]).read_bytes(), first_bytes)

    def test_resume_interrupted_rename(self):
        self.cli("apply", "--backup", self.backup, "--workers", 1)
        corrected = {
            r["target"]: (self.photos / r["target"]).read_bytes() for r in self.records
        }
        # First rename journaled, second renamed but not journaled, third staged.
        third = self.records[2]
        (self.photos / third["target"]).rename(self.photos / third["stage"])
        self.journal("rename", [0, 1, 2], [0])

        self.assert_resumed()
        self.assertEqual(
            {name: (self.photos / name).read_bytes() for name in corrected},
            corrected,
        )

    def test_restore_from_mixed_locations(self):
        self.cli("apply", "--backup", self.backup, "--workers", 1)
        _, second, third = self.records
        (self.photos / second["target"]).rename(self.photos / second["stage"])
        (self.photos / third["target"]).unlink()
        (self.photos / third["original"]).write_bytes(self.originals[third["original"]])
        # Restore chooses the valid existing source, independent of the journal.
        self.journal("write", [0, 1], [])
        before = {p.name: p.read_bytes() for p in self.photos.iterdir()}

        self.assert_restored()
        self.assertEqual(
            {p.name: p.read_bytes() for p in self.photos.iterdir()}, before
        )

    def test_apply_rejects_another_run_marker(self):
        other = self.root / "other-recovery"
        other.mkdir()
        marker = self.photos / ".photo-clock-fix.json"
        app.save(marker, {"run_id": "other-run", "backup": str(other)})
        for phase, error in (
            ("write", "Previous run is unfinished"),
            ("complete", "Folder belongs to a different run"),
        ):
            with self.subTest(phase=phase):
                app.save(other / "state.json", {"phase": phase})
                before = {p.name: p.read_bytes() for p in self.photos.iterdir()}

                result = self.cli("apply", "--backup", self.backup, succeeds=False)
                self.assertIn(error, result.stdout + result.stderr)
                self.assertFalse((self.backup / "state.json").exists())
                self.assertEqual(
                    {p.name: p.read_bytes() for p in self.photos.iterdir()}, before
                )
