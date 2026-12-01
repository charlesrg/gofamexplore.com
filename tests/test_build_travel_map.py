import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image
from PIL.ExifTags import IFD

from scripts import build_travel_map


GPX = b"""\
<gpx xmlns="http://www.topografix.com/GPX/1/1">
  <trk><name>sample</name><trkseg>
    <trkpt lat="29.0" lon="-95.0"><time>2026-01-01T10:00:00Z</time></trkpt>
    <trkpt lat="29.001" lon="-95.001"><time>2026-01-01T10:01:00Z</time></trkpt>
    <trkpt lat="29.002" lon="-95.002"><time>2026-01-01T10:02:00Z</time></trkpt>
  </trkseg></trk>
</gpx>
"""

KML = b"""\
<kml xmlns="http://www.opengis.net/kml/2.2"
     xmlns:gx="http://www.google.com/kml/ext/2.2">
  <Document><name>sample</name><Placemark><gx:Track>
    <when>2026-01-01T10:00:00Z</when><gx:coord>-95.0 29.0 0</gx:coord>
    <when>2026-01-01T10:01:00Z</when><gx:coord>-95.001 29.001 0</gx:coord>
    <when>2026-01-01T10:02:00Z</when><gx:coord>-95.002 29.002 0</gx:coord>
  </gx:Track></Placemark></Document>
</kml>
"""

SINGLE_POINT_GPX = b"""\
<gpx xmlns="http://www.topografix.com/GPX/1/1">
  <trk><trkseg>
    <trkpt lat="29.0" lon="-95.0"><time>2026-01-01T10:00:00Z</time></trkpt>
  </trkseg></trk>
</gpx>
"""

TRUNCATED_GPX = GPX.replace(
    b"</gpx>", b'<trkpt lat="29.003" lon="-95.003">', 1
)
TRUNCATED_KML = KML.replace(
    b"</kml>", b"<when>2026-01-01T10:03:00Z</when><gx", 1
)


def gpx_with_offset(latitude_offset: float) -> bytes:
    return GPX.replace(
        b'lat="29.001"',
        f'lat="{29.001 + latitude_offset}"'.encode("ascii"),
    )


def photo_with_gps(path: Path) -> None:
    image = Image.new("RGB", (20, 10), "navy")
    exif = Image.Exif()
    exif[36867] = "2026:01:02 03:04:05"
    exif[IFD.GPSInfo] = {
        1: "N",
        2: (29.0, 30.0, 0.0),
        3: "W",
        4: (95.0, 15.0, 0.0),
    }
    image.save(path, exif=exif)


class RouteParsingTests(unittest.TestCase):
    def test_parses_gpx_and_kml(self):
        gpx = build_travel_map.parse_gpx(GPX, "sample.gpx")
        kml = build_travel_map.parse_kml(KML, "sample.kml")

        self.assertEqual(len(gpx), 1)
        self.assertEqual(len(kml), 1)
        self.assertEqual(
            [(point.longitude, point.latitude) for point in gpx[0].points],
            [(point.longitude, point.latitude) for point in kml[0].points],
        )

    def test_reads_gpx_members_from_zip(self):
        with tempfile.TemporaryDirectory(
            dir=build_travel_map.REPOSITORY_ROOT
        ) as temporary:
            gps_root = Path(temporary)
            (gps_root / "sample.gpx").write_bytes(GPX)
            (gps_root / "gpslogger_test.xml").write_text("<test/>", encoding="utf-8")
            with zipfile.ZipFile(gps_root / "sample.zip", "w") as archive:
                archive.writestr("nested/sample.gpx", GPX)

            routes, skipped = build_travel_map.collect_routes(gps_root)

            self.assertEqual(len(routes), 2)
            self.assertTrue(any("!/" in route.source for route in routes))
            self.assertTrue(any("gpslogger_test.xml" in value for value in skipped))

    def test_reports_single_point_gpx_as_omitted_line(self):
        with tempfile.TemporaryDirectory(
            dir=build_travel_map.REPOSITORY_ROOT
        ) as temporary:
            gps_root = Path(temporary)
            (gps_root / "single.gpx").write_bytes(SINGLE_POINT_GPX)

            routes, skipped = build_travel_map.collect_routes(gps_root)

            self.assertEqual(routes, [])
            self.assertIn("single.gpx", skipped[0])

    def test_recovers_complete_points_from_truncated_gpx(self):
        routes = build_travel_map.parse_gpx(TRUNCATED_GPX, "truncated.gpx")

        self.assertEqual(len(routes), 1)
        self.assertTrue(routes[0].partial)
        self.assertEqual(len(routes[0].points), 3)

    def test_recovers_complete_points_from_truncated_kml(self):
        routes = build_travel_map.parse_kml(TRUNCATED_KML, "truncated.kml")

        self.assertEqual(len(routes), 1)
        self.assertTrue(routes[0].partial)
        self.assertEqual(len(routes[0].points), 3)


class RouteDeduplicationTests(unittest.TestCase):
    def test_merges_equivalent_gpx_and_kml_routes(self):
        routes = build_travel_map.parse_gpx(GPX, "sample.gpx")
        routes.extend(build_travel_map.parse_kml(KML, "sample.kml"))

        retained, duplicate_count = build_travel_map.deduplicate_routes(routes)

        self.assertEqual(len(retained), 1)
        self.assertEqual(duplicate_count, 1)
        self.assertEqual(set(retained[0].all_sources()), {"sample.gpx", "sample.kml"})

    def test_preserves_distinct_same_day_route(self):
        routes = build_travel_map.parse_gpx(GPX, "sample.gpx")
        routes.extend(
            build_travel_map.parse_gpx(
                gpx_with_offset(1.0), "distinct.gpx"
            )
        )

        retained, duplicate_count = build_travel_map.deduplicate_routes(routes)

        self.assertEqual(len(retained), 2)
        self.assertEqual(duplicate_count, 0)


class RouteSanitizationTests(unittest.TestCase):
    def test_splits_long_jump_but_keeps_valid_sections(self):
        route = build_travel_map.Route(
            name="jump",
            points=[
                build_travel_map.TrackPoint(-95.0000, 29.0000),
                build_travel_map.TrackPoint(-95.0010, 29.0000),
                build_travel_map.TrackPoint(-90.0000, 29.0000),
                build_travel_map.TrackPoint(-90.0010, 29.0000),
            ],
            source="jump.gpx",
            source_format="gpx",
        )

        sanitized = build_travel_map.sanitize_route(route)

        self.assertEqual(len(sanitized.display_segments), 2)
        self.assertEqual(len(sanitized.display_breaks), 1)
        self.assertEqual(sanitized.display_breaks[0]["reasons"], ["distance"])
        self.assertEqual(sanitized.omitted_points, [])

    def test_splits_speed_spike_under_distance_threshold(self):
        route = build_travel_map.parse_gpx(
            b"""\
<gpx xmlns="http://www.topografix.com/GPX/1/1">
  <trk><trkseg>
    <trkpt lat="29.0" lon="-95.0"><time>2026-01-01T10:00:00Z</time></trkpt>
    <trkpt lat="29.0" lon="-94.995"><time>2026-01-01T10:00:01Z</time></trkpt>
  </trkseg></trk>
</gpx>
""",
            "speed.gpx",
        )[0]

        sanitized = build_travel_map.sanitize_route(route)

        self.assertEqual(len(sanitized.display_segments), 0)
        self.assertEqual(len(sanitized.display_breaks), 1)
        self.assertIn("speed", sanitized.display_breaks[0]["reasons"])

    def test_omits_point_isolated_between_jumps(self):
        route = build_travel_map.Route(
            name="isolated",
            points=[
                build_travel_map.TrackPoint(-95.0000, 29.0000),
                build_travel_map.TrackPoint(-95.0010, 29.0000),
                build_travel_map.TrackPoint(-81.0000, 29.0000),
                build_travel_map.TrackPoint(-95.0020, 29.0000),
                build_travel_map.TrackPoint(-95.0030, 29.0000),
            ],
            source="isolated.gpx",
            source_format="gpx",
        )

        sanitized = build_travel_map.sanitize_route(route)

        self.assertEqual(sanitized.omitted_points[0]["index"], 2)
        self.assertEqual(len(sanitized.detected_jumps), 2)
        self.assertEqual(len(sanitized.points), 4)
        self.assertEqual(len(sanitized.display_segments), 1)

    def test_reports_non_positive_timestamps(self):
        route = build_travel_map.parse_gpx(
            b"""\
<gpx xmlns="http://www.topografix.com/GPX/1/1">
  <trk><trkseg>
    <trkpt lat="29.0" lon="-95.0"><time>2026-01-02T10:00:00Z</time></trkpt>
    <trkpt lat="29.0" lon="-95.001"><time>2026-01-01T10:00:00Z</time></trkpt>
  </trkseg></trk>
</gpx>
""",
            "backwards.gpx",
        )[0]

        sanitized = build_travel_map.sanitize_route(route)

        self.assertEqual(len(sanitized.time_issues), 1)
        self.assertEqual(sanitized.time_issues[0]["reason"], "non-positive-time")
        self.assertEqual(len(sanitized.display_segments), 1)

    def test_reports_long_timestamp_gap_and_uses_dominant_window(self):
        route = build_travel_map.parse_gpx(
            b"""\
<gpx xmlns="http://www.topografix.com/GPX/1/1">
  <trk><trkseg>
    <trkpt lat="29.0" lon="-95.0"><time>2024-01-01T10:00:00Z</time></trkpt>
    <trkpt lat="29.0" lon="-95.001"><time>2026-01-01T10:00:00Z</time></trkpt>
    <trkpt lat="29.0" lon="-95.002"><time>2026-01-01T10:01:00Z</time></trkpt>
  </trkseg></trk>
</gpx>
""",
            "old-time.gpx",
        )[0]

        sanitized = build_travel_map.sanitize_route(route)

        self.assertEqual(len(sanitized.time_issues), 1)
        self.assertEqual(
            sanitized.time_issues[0]["reason"], "timestamp-gap-over-24h"
        )
        self.assertEqual(
            sanitized.start_time.isoformat(),
            "2026-01-01T10:00:00+00:00",
        )
        self.assertEqual(
            sanitized.end_time.isoformat(),
            "2026-01-01T10:01:00+00:00",
        )


class PhotoAndOutputTests(unittest.TestCase):
    def test_generates_preview_only_for_geotagged_photo(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pictures = root / "pictures"
            previews = root / "previews"
            pictures.mkdir()
            nested = pictures / "nested"
            nested.mkdir()
            photo_with_gps(nested / "located.jpeg")
            Image.new("RGB", (20, 10), "white").save(pictures / "plain.jpeg")

            with mock.patch.object(build_travel_map, "REPOSITORY_ROOT", root):
                photos, omitted = build_travel_map.collect_photos(
                    pictures, previews
                )

            self.assertEqual(len(photos), 1)
            self.assertAlmostEqual(photos[0]["latitude"], 29.5)
            self.assertAlmostEqual(photos[0]["longitude"], -95.25)
            self.assertTrue((root / photos[0]["preview"]).is_file())
            self.assertTrue(any("plain.jpeg" in value for value in omitted))

    def test_writes_geojson_and_photo_manifest_schemas(self):
        route = build_travel_map.sanitize_route(
            build_travel_map.parse_gpx(GPX, "sample.gpx")[0]
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            route_output = root / "routes.geojson"
            analysis_output = root / "route-analysis.json"
            photo_output = root / "photo-manifest.json"
            build_travel_map.write_routes([route], route_output)
            build_travel_map.write_analysis([route], analysis_output)
            build_travel_map.write_photos([], photo_output)

            route_data = json.loads(route_output.read_text(encoding="utf-8"))
            analysis_data = json.loads(analysis_output.read_text(encoding="utf-8"))
            photo_data = json.loads(photo_output.read_text(encoding="utf-8"))

        self.assertEqual(route_data["type"], "FeatureCollection")
        self.assertEqual(
            route_data["features"][0]["geometry"]["type"], "MultiLineString"
        )
        self.assertEqual(analysis_data["summary"]["sourceRoutesAnalyzed"], 1)
        self.assertEqual(photo_data["photos"], [])


if __name__ == "__main__":
    unittest.main()
