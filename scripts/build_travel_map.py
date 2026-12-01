#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable
from xml.etree import ElementTree

from PIL import Image, ImageOps, UnidentifiedImageError
from PIL.ExifTags import IFD


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
TRAVEL_ROOT = REPOSITORY_ROOT / "assets" / "family" / "travels"
GPS_ROOT = TRAVEL_ROOT / "gpslogger"
PICTURE_ROOT = TRAVEL_ROOT / "pictures"
PREVIEW_ROOT = TRAVEL_ROOT / "previews"
ROUTES_OUTPUT = TRAVEL_ROOT / "routes.geojson"
PHOTO_OUTPUT = TRAVEL_ROOT / "photo-manifest.json"
ANALYSIS_OUTPUT = TRAVEL_ROOT / "route-analysis.json"

GPS_EXTENSIONS = {".jpg", ".jpeg"}
DUPLICATE_DISTANCE_METERS = 10.0
DUPLICATE_COVERAGE = 0.98
EARTH_RADIUS_METERS = 6_371_000.0
MAX_COMPARISON_POINTS = 300
JUMP_DISTANCE_KM = 2.0
JUMP_SPEED_KMH = 150.0
TIMESTAMP_CLUSTER_GAP_SECONDS = 24 * 60 * 60
TRKPT_PATTERN = re.compile(rb"<trkpt\b([^>]*)>(.*?)</trkpt>", re.DOTALL)


class GenerationError(RuntimeError):
    pass


@dataclass
class TrackPoint:
    longitude: float
    latitude: float
    time: datetime | None = None


@dataclass
class Route:
    name: str
    points: list[TrackPoint]
    source: str
    source_format: str
    sources: list[str] = field(default_factory=list)
    duplicate_count: int = 0
    partial: bool = False
    original_point_count: int = 0
    display_segments: list[list[TrackPoint]] = field(default_factory=list)
    detected_jumps: list[dict] = field(default_factory=list)
    display_breaks: list[dict] = field(default_factory=list)
    omitted_points: list[dict] = field(default_factory=list)
    time_issues: list[dict] = field(default_factory=list)

    @property
    def start_time(self) -> datetime | None:
        window = dominant_time_window(self.points)
        return window[0] if window else None

    @property
    def end_time(self) -> datetime | None:
        window = dominant_time_window(self.points)
        return window[1] if window else None

    def all_sources(self) -> list[str]:
        return sorted(set([self.source, *self.sources]))


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise GenerationError(f"Invalid timestamp {value!r}") from exc


def parse_coordinates(
    longitude: str, latitude: str, timestamp: str | None = None
) -> TrackPoint:
    try:
        lon = float(longitude)
        lat = float(latitude)
    except ValueError as exc:
        raise GenerationError(
            f"Invalid coordinates: longitude={longitude!r}, latitude={latitude!r}"
        ) from exc

    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        raise GenerationError(
            f"Coordinates outside valid range: longitude={lon}, latitude={lat}"
        )
    return TrackPoint(lon, lat, parse_datetime(timestamp))


def child_text(element: ElementTree.Element, child_name: str) -> str | None:
    for child in element:
        if local_name(child.tag) == child_name:
            return child.text
    return None


def recover_gpx_points(data: bytes, source: str) -> list[TrackPoint]:
    points: list[TrackPoint] = []
    for attributes, contents in TRKPT_PATTERN.findall(data):
        latitude = re.search(rb'\blat="([^"]+)"', attributes)
        longitude = re.search(rb'\blon="([^"]+)"', attributes)
        timestamp = re.search(rb"<time>([^<]+)</time>", contents)
        if not latitude or not longitude:
            raise GenerationError(
                f"Complete GPX point lacks latitude or longitude in {source}"
            )
        points.append(
            parse_coordinates(
                longitude.group(1).decode("ascii"),
                latitude.group(1).decode("ascii"),
                timestamp.group(1).decode("ascii") if timestamp else None,
            )
        )
    return points


def parse_gpx(data: bytes, source: str) -> list[Route]:
    if not data.strip():
        return []
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as original_error:
        points = recover_gpx_points(data, source)
        if len(points) < 2:
            raise GenerationError(
                f"Could not recover a line from malformed GPX source {source}: "
                f"{original_error}"
            ) from original_error
        name_match = re.search(rb"<name>([^<]+)</name>", data)
        return [
            Route(
                name=(
                    name_match.group(1).decode("utf-8", errors="replace")
                    if name_match
                    else Path(source).stem
                ),
                points=points,
                source=source,
                source_format="gpx",
                partial=True,
            )
        ]

    routes: list[Route] = []
    for track in (
        element for element in root.iter() if local_name(element.tag) == "trk"
    ):
        track_name = child_text(track, "name") or Path(source).stem
        segments = [
            element for element in track if local_name(element.tag) == "trkseg"
        ]
        for segment_index, segment in enumerate(segments, start=1):
            points = []
            for point in segment:
                if local_name(point.tag) != "trkpt":
                    continue
                points.append(
                    parse_coordinates(
                        point.attrib["lon"],
                        point.attrib["lat"],
                        child_text(point, "time"),
                    )
                )
            if len(points) >= 2:
                suffix = "" if len(segments) == 1 else f" segment {segment_index}"
                routes.append(
                    Route(
                        name=f"{track_name}{suffix}",
                        points=points,
                        source=source,
                        source_format="gpx",
                    )
                )

    return routes


def parse_kml(data: bytes, source: str) -> list[Route]:
    if not data.strip():
        return []
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as original_error:
        times = re.findall(rb"<when>([^<]+)</when>", data)
        coordinates = re.findall(
            rb"<(?:[A-Za-z_][\w.-]*:)?coord>([^<]+)</(?:[A-Za-z_][\w.-]*:)?coord>",
            data,
        )
        paired_count = min(len(times), len(coordinates))
        if paired_count < 2:
            raise GenerationError(
                f"Could not recover a line from malformed KML source {source}: "
                f"{original_error}"
            ) from original_error
        points = []
        for index in range(paired_count):
            coordinate = coordinates[index].decode("ascii").split()
            if len(coordinate) < 2:
                raise GenerationError(f"Invalid KML coordinate in {source}: {coordinate}")
            points.append(
                parse_coordinates(
                    coordinate[0],
                    coordinate[1],
                    times[index].decode("ascii"),
                )
            )
        name_match = re.search(rb"<name>([^<]+)</name>", data)
        return [
            Route(
                name=(
                    name_match.group(1).decode("utf-8", errors="replace")
                    if name_match
                    else Path(source).stem
                ),
                points=points,
                source=source,
                source_format="kml",
                partial=True,
            )
        ]

    routes: list[Route] = []
    document_name = next(
        (
            element.text
            for element in root.iter()
            if local_name(element.tag) == "name" and element.text
        ),
        Path(source).stem,
    )

    tracks = [element for element in root.iter() if local_name(element.tag) == "Track"]
    for track_index, track in enumerate(tracks, start=1):
        times = [
            (element.text or "").strip()
            for element in track
            if local_name(element.tag) == "when"
        ]
        coordinates = [
            (element.text or "").strip().split()
            for element in track
            if local_name(element.tag) == "coord"
        ]
        if times and len(times) != len(coordinates):
            raise GenerationError(
                f"KML track {source} has {len(times)} times for "
                f"{len(coordinates)} coordinates"
            )

        points = []
        for index, coordinate in enumerate(coordinates):
            if len(coordinate) < 2:
                raise GenerationError(f"Invalid KML coordinate in {source}: {coordinate}")
            points.append(
                parse_coordinates(
                    coordinate[0],
                    coordinate[1],
                    times[index] if times else None,
                )
            )
        if len(points) >= 2:
            suffix = "" if len(tracks) == 1 else f" track {track_index}"
            routes.append(
                Route(
                    name=f"{document_name}{suffix}",
                    points=points,
                    source=source,
                    source_format="kml",
                )
            )

    if routes:
        return routes

    line_strings = [
        element
        for element in root.iter()
        if local_name(element.tag) == "LineString"
    ]
    for line_index, line_string in enumerate(line_strings, start=1):
        coordinate_text = child_text(line_string, "coordinates")
        if not coordinate_text:
            continue
        points = []
        for value in coordinate_text.split():
            coordinate = value.split(",")
            if len(coordinate) < 2:
                raise GenerationError(f"Invalid KML coordinate in {source}: {value}")
            points.append(parse_coordinates(coordinate[0], coordinate[1]))
        if len(points) >= 2:
            suffix = "" if len(line_strings) == 1 else f" line {line_index}"
            routes.append(
                Route(
                    name=f"{document_name}{suffix}",
                    points=points,
                    source=source,
                    source_format="kml",
                )
            )

    return routes


def collect_routes(gps_root: Path) -> tuple[list[Route], list[str]]:
    routes: list[Route] = []
    skipped: list[str] = []

    for path in sorted(gps_root.iterdir()):
        if not path.is_file():
            continue
        relative = relative_url(path)
        suffix = path.suffix.lower()
        if suffix == ".gpx":
            parsed = parse_gpx(path.read_bytes(), relative)
            if not parsed:
                skipped.append(f"{relative} (no line segments)")
            routes.extend(parsed)
        elif suffix == ".kml":
            parsed = parse_kml(path.read_bytes(), relative)
            if not parsed:
                skipped.append(f"{relative} (no line segments)")
            routes.extend(parsed)
        elif suffix == ".zip":
            try:
                with zipfile.ZipFile(path) as archive:
                    gpx_members = sorted(
                        member
                        for member in archive.infolist()
                        if not member.is_dir()
                        and Path(member.filename).suffix.lower() == ".gpx"
                    )
                    if not gpx_members:
                        skipped.append(f"{relative} (no GPX members)")
                        continue
                    for member in gpx_members:
                        source = f"{relative}!/{member.filename}"
                        parsed = parse_gpx(archive.read(member), source)
                        if not parsed:
                            skipped.append(f"{source} (no line segments)")
                        routes.extend(parsed)
            except zipfile.BadZipFile as exc:
                raise GenerationError(f"Could not read GPS archive {relative}: {exc}") from exc
        elif path.name == "gpslogger_test.xml":
            skipped.append(f"{relative} (test artifact)")
        else:
            skipped.append(f"{relative} (unsupported file type)")

    return routes, skipped


def relative_url(path: Path) -> str:
    return path.resolve().relative_to(REPOSITORY_ROOT).as_posix()


def distance_meters(a: TrackPoint, b: TrackPoint) -> float:
    lat1 = math.radians(a.latitude)
    lat2 = math.radians(b.latitude)
    delta_lat = lat2 - lat1
    delta_lon = math.radians(b.longitude - a.longitude)
    haversine = (
        math.sin(delta_lat / 2.0) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_METERS * math.asin(min(1.0, math.sqrt(haversine)))


def sample_points(points: list[TrackPoint]) -> list[TrackPoint]:
    if len(points) <= MAX_COMPARISON_POINTS:
        return points
    indexes = {
        round(index * (len(points) - 1) / (MAX_COMPARISON_POINTS - 1))
        for index in range(MAX_COMPARISON_POINTS)
    }
    return [points[index] for index in sorted(indexes)]


def covered_ratio(path: list[TrackPoint], reference: list[TrackPoint]) -> float:
    matches = sum(
        min(distance_meters(point, other) for other in reference)
        <= DUPLICATE_DISTANCE_METERS
        for point in path
    )
    return matches / len(path)


def time_windows_overlap(left: Route, right: Route) -> bool:
    if not all(
        [left.start_time, left.end_time, right.start_time, right.end_time]
    ):
        return False
    return left.start_time <= right.end_time and right.start_time <= left.end_time


def routes_are_duplicates(left: Route, right: Route) -> bool:
    if not time_windows_overlap(left, right):
        return False

    left_points = sample_points(left.points)
    right_points = sample_points(right.points)
    return (
        covered_ratio(left_points, right_points) >= DUPLICATE_COVERAGE
        and covered_ratio(right_points, left_points) >= DUPLICATE_COVERAGE
    )


def route_source_priority(route: Route) -> tuple[int, int, str]:
    if route.source_format == "gpx" and "!/" not in route.source:
        format_priority = 0
    elif route.source_format == "gpx":
        format_priority = 1
    else:
        format_priority = 2
    return (format_priority, len(route.points) * -1, route.source)


def deduplicate_routes(routes: Iterable[Route]) -> tuple[list[Route], int]:
    retained: list[Route] = []
    duplicate_count = 0
    for candidate in sorted(routes, key=route_source_priority):
        existing = next(
            (route for route in retained if routes_are_duplicates(route, candidate)),
            None,
        )
        if existing:
            existing.sources.extend(candidate.all_sources())
            existing.duplicate_count += 1
            duplicate_count += 1
        else:
            retained.append(candidate)
    return (
        sorted(
            retained,
            key=lambda route: (
                route.start_time.isoformat() if route.start_time else "9999-12-31",
                route.source,
            ),
        ),
        duplicate_count,
    )


def iso_time(value: datetime | None) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if value else None


def dominant_time_window(
    points: Iterable[TrackPoint],
) -> tuple[datetime, datetime] | None:
    times = sorted(point.time for point in points if point.time)
    if not times:
        return None
    clusters: list[list[datetime]] = []
    current = [times[0]]
    for timestamp in times[1:]:
        if (timestamp - current[-1]).total_seconds() <= TIMESTAMP_CLUSTER_GAP_SECONDS:
            current.append(timestamp)
        else:
            clusters.append(current)
            current = [timestamp]
    clusters.append(current)
    dominant = max(clusters, key=lambda cluster: (len(cluster), cluster[-1]))
    return dominant[0], dominant[-1]


def point_details(point: TrackPoint, index: int) -> dict:
    return {
        "index": index,
        "latitude": point.latitude,
        "longitude": point.longitude,
        "time": iso_time(point.time),
    }


def jump_details(
    from_index: int,
    to_index: int,
    from_point: TrackPoint,
    to_point: TrackPoint,
) -> dict | None:
    distance_km = distance_meters(from_point, to_point) / 1000.0
    elapsed_seconds = (
        (to_point.time - from_point.time).total_seconds()
        if from_point.time and to_point.time
        else None
    )
    speed_kmh = (
        distance_km * 3600.0 / elapsed_seconds
        if elapsed_seconds is not None and elapsed_seconds > 0
        else None
    )
    reasons = []
    if distance_km > JUMP_DISTANCE_KM:
        reasons.append("distance")
    if speed_kmh is not None and speed_kmh > JUMP_SPEED_KMH:
        reasons.append("speed")
    if not reasons:
        return None
    return {
        "from": point_details(from_point, from_index),
        "to": point_details(to_point, to_index),
        "distanceKm": round(distance_km, 6),
        "elapsedSeconds": elapsed_seconds,
        "speedKmh": round(speed_kmh, 3) if speed_kmh is not None else None,
        "reasons": reasons,
    }


def time_issue(
    from_index: int,
    to_index: int,
    from_point: TrackPoint,
    to_point: TrackPoint,
) -> dict | None:
    if not from_point.time or not to_point.time:
        return None
    elapsed_seconds = (to_point.time - from_point.time).total_seconds()
    if elapsed_seconds <= 0:
        reason = "non-positive-time"
    elif elapsed_seconds > TIMESTAMP_CLUSTER_GAP_SECONDS:
        reason = "timestamp-gap-over-24h"
    else:
        return None
    return {
        "from": point_details(from_point, from_index),
        "to": point_details(to_point, to_index),
        "elapsedSeconds": elapsed_seconds,
        "reason": reason,
    }


def sanitize_route(route: Route) -> Route:
    indexed_points = list(enumerate(route.points))
    route.original_point_count = len(indexed_points)
    route.detected_jumps = []
    route.display_breaks = []
    route.omitted_points = []
    route.time_issues = []

    bad_edges: set[int] = set()
    for edge_index, ((from_index, from_point), (to_index, to_point)) in enumerate(
        zip(indexed_points, indexed_points[1:])
    ):
        issue = time_issue(from_index, to_index, from_point, to_point)
        if issue:
            route.time_issues.append(issue)
        jump = jump_details(from_index, to_index, from_point, to_point)
        if jump:
            bad_edges.add(edge_index)
            route.detected_jumps.append(jump)

    omitted_indexes = {
        point_index
        for point_index in range(1, len(indexed_points) - 1)
        if point_index - 1 in bad_edges and point_index in bad_edges
    }
    for point_index in sorted(omitted_indexes):
        point = route.points[point_index]
        route.omitted_points.append(
            {
                **point_details(point, point_index),
                "incomingJump": next(
                    jump
                    for jump in route.detected_jumps
                    if jump["to"]["index"] == point_index
                ),
                "outgoingJump": next(
                    jump
                    for jump in route.detected_jumps
                    if jump["from"]["index"] == point_index
                ),
                "reason": "isolated-between-jumps",
            }
        )

    retained = [
        indexed_point
        for point_index, indexed_point in enumerate(indexed_points)
        if point_index not in omitted_indexes
    ]
    route.points = [point for _, point in retained]
    segments: list[list[TrackPoint]] = []
    current_segment: list[TrackPoint] = []
    for retained_index, (original_index, point) in enumerate(retained):
        if not current_segment:
            current_segment.append(point)
            continue

        previous_original_index, previous_point = retained[retained_index - 1]
        jump = jump_details(
            previous_original_index,
            original_index,
            previous_point,
            point,
        )
        if jump:
            route.display_breaks.append(
                {**jump, "kind": "display-segment-break"}
            )
            if len(current_segment) >= 2:
                segments.append(current_segment)
            current_segment = [point]
        else:
            current_segment.append(point)

    if len(current_segment) >= 2:
        segments.append(current_segment)
    route.display_segments = segments
    return route


def sanitize_routes(routes: Iterable[Route]) -> list[Route]:
    return [sanitize_route(route) for route in routes]


def route_feature(route: Route, index: int) -> dict:
    segments = route.display_segments or [route.points]
    rendered_point_count = sum(len(segment) for segment in segments)
    return {
        "type": "Feature",
        "id": f"route-{index:04d}",
        "properties": {
            "name": route.name,
            "startTime": iso_time(route.start_time),
            "endTime": iso_time(route.end_time),
            "pointCount": rendered_point_count,
            "originalPointCount": route.original_point_count or len(route.points),
            "segmentCount": len(segments),
            "detectedJumpCount": len(route.detected_jumps),
            "displayBreakCount": len(route.display_breaks),
            "omittedPointCount": len(route.omitted_points),
            "sources": route.all_sources(),
            "duplicatesMerged": route.duplicate_count,
            "sourcePartial": route.partial,
        },
        "geometry": {
            "type": "MultiLineString",
            "coordinates": [
                [
                    [point.longitude, point.latitude]
                    for point in segment
                ]
                for segment in segments
                if len(segment) >= 2
            ],
        },
    }


def write_routes(routes: list[Route], output: Path) -> None:
    collection = {
        "type": "FeatureCollection",
        "source": "assets/family/travels/gpslogger/",
        "deduplication": {
            "timeWindowsMustOverlap": True,
            "pointCoverage": DUPLICATE_COVERAGE,
            "distanceMeters": DUPLICATE_DISTANCE_METERS,
        },
        "jumpFiltering": {
            "distanceKm": JUMP_DISTANCE_KM,
            "speedKmh": JUMP_SPEED_KMH,
            "timestampGapHours": TIMESTAMP_CLUSTER_GAP_SECONDS / 3600,
            "isolatedPointsOmitted": True,
        },
        "features": [route_feature(route, index) for index, route in enumerate(routes, 1)],
    }
    output.write_text(
        json.dumps(collection, ensure_ascii=True, separators=(",", ":")),
        encoding="utf-8",
    )


def repeated_omitted_coordinates(routes: Iterable[Route]) -> list[dict]:
    repeated: dict[tuple[float, float], list[dict]] = {}
    for route in routes:
        for omitted in route.omitted_points:
            coordinate = (
                round(omitted["latitude"], 5),
                round(omitted["longitude"], 5),
            )
            repeated.setdefault(coordinate, []).append(
                {
                    "source": route.source,
                    "route": route.name,
                    "pointIndex": omitted["index"],
                    "time": omitted["time"],
                }
            )
    return [
        {
            "latitude": coordinate[0],
            "longitude": coordinate[1],
            "occurrences": sorted(
                occurrences,
                key=lambda item: (
                    item["source"],
                    item["route"],
                    item["pointIndex"],
                ),
            ),
        }
        for coordinate, occurrences in sorted(
            repeated.items(),
            key=lambda item: (-len(item[1]), item[0]),
        )
        if len(occurrences) > 1
    ]


def repeated_jump_coordinates(routes: Iterable[Route]) -> list[dict]:
    repeated: dict[tuple[float, float], list[dict]] = {}
    for route in routes:
        for jump in route.detected_jumps:
            for endpoint in ("from", "to"):
                point = jump[endpoint]
                coordinate = (
                    round(point["latitude"], 5),
                    round(point["longitude"], 5),
                )
                repeated.setdefault(coordinate, []).append(
                    {
                        "source": route.source,
                        "route": route.name,
                        "pointIndex": point["index"],
                        "time": point["time"],
                    }
                )
    return [
        {
            "latitude": coordinate[0],
            "longitude": coordinate[1],
            "occurrences": sorted(
                occurrences,
                key=lambda item: (
                    item["source"],
                    item["route"],
                    item["pointIndex"],
                ),
            ),
        }
        for coordinate, occurrences in sorted(
            repeated.items(),
            key=lambda item: (-len(item[1]), item[0]),
        )
        if len(occurrences) > 1
    ]


def write_analysis(routes: list[Route], output: Path) -> None:
    affected_routes = [
        route
        for route in routes
        if route.detected_jumps or route.time_issues
    ]
    report = {
        "source": "assets/family/travels/gpslogger/",
        "thresholds": {
            "distanceKm": JUMP_DISTANCE_KM,
            "speedKmh": JUMP_SPEED_KMH,
            "timestampGapHours": TIMESTAMP_CLUSTER_GAP_SECONDS / 3600,
        },
        "summary": {
            "sourceRoutesAnalyzed": len(routes),
            "affectedSourceRoutes": len(affected_routes),
            "detectedJumps": sum(len(route.detected_jumps) for route in routes),
            "displayBreaks": sum(len(route.display_breaks) for route in routes),
            "omittedIsolatedPoints": sum(
                len(route.omitted_points) for route in routes
            ),
            "timeIssues": sum(len(route.time_issues) for route in routes),
        },
        "repeatedJumpCoordinates": repeated_jump_coordinates(routes),
        "repeatedOmittedCoordinates": repeated_omitted_coordinates(routes),
        "routes": [
            {
                "source": route.source,
                "name": route.name,
                "sourceFormat": route.source_format,
                "originalPointCount": route.original_point_count,
                "renderedPointCount": sum(
                    len(segment) for segment in route.display_segments
                ),
                "segmentCount": len(route.display_segments),
                "detectedJumps": route.detected_jumps,
                "displayBreaks": route.display_breaks,
                "omittedPoints": route.omitted_points,
                "timeIssues": route.time_issues,
            }
            for route in affected_routes
        ],
    }
    output.write_text(
        json.dumps(report, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
    )


def rational_to_float(value: object) -> float:
    if hasattr(value, "numerator") and hasattr(value, "denominator"):
        return float(value.numerator / value.denominator)
    return float(value)


def gps_coordinate(parts: Iterable[object], reference: str) -> float:
    values = [rational_to_float(part) for part in parts]
    if len(values) != 3:
        raise GenerationError(f"GPS coordinate does not have three parts: {values}")
    coordinate = values[0] + values[1] / 60.0 + values[2] / 3600.0
    return coordinate if reference.upper() in {"N", "E"} else coordinate * -1.0


def photo_gps(image: Image.Image) -> tuple[float, float] | None:
    exif = image.getexif()
    if not exif:
        return None
    gps = exif.get_ifd(IFD.GPSInfo)
    if not gps:
        return None

    required = (1, 2, 3, 4)
    if any(key not in gps for key in required):
        return None

    latitude = gps_coordinate(gps[2], str(gps[1]))
    longitude = gps_coordinate(gps[4], str(gps[3]))
    if not (-90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0):
        raise GenerationError(f"Photo GPS coordinates are outside valid range: {latitude}, {longitude}")
    return latitude, longitude


def photo_captured(image: Image.Image) -> str | None:
    exif = image.getexif()
    if not exif:
        return None
    value = exif.get(36867) or exif.get(306)
    if not value:
        return None
    captured = str(value).strip()
    try:
        return datetime.strptime(captured, "%Y:%m:%d %H:%M:%S").isoformat(
            timespec="seconds"
        )
    except ValueError:
        return captured


def preview_filename(source: Path) -> str:
    stem = re.sub(r"[^a-zA-Z0-9]+", "-", source.stem).strip("-").lower() or "photo"
    digest = hashlib.sha256(source.as_posix().encode("utf-8")).hexdigest()[:10]
    return f"{stem}-{digest}.jpg"


def generate_preview(image: Image.Image, destination: Path) -> None:
    preview = ImageOps.exif_transpose(image).convert("RGB")
    preview.thumbnail((480, 480), Image.Resampling.LANCZOS)
    destination.parent.mkdir(parents=True, exist_ok=True)
    preview.save(destination, format="JPEG", quality=82, optimize=True)


def collect_photos(
    picture_root: Path, preview_root: Path
) -> tuple[list[dict], list[str]]:
    photos: list[dict] = []
    omitted: list[str] = []
    expected_previews: set[Path] = set()

    candidates = sorted(
        path
        for path in picture_root.rglob("*")
        if path.is_file()
        and path.suffix.lower() in GPS_EXTENSIONS
        and "previews" not in path.parts
    )

    for path in candidates:
        source = relative_url(path)
        try:
            with Image.open(path) as image:
                coordinates = photo_gps(image)
                if not coordinates:
                    omitted.append(f"{source} (no complete GPS metadata)")
                    continue
                captured = photo_captured(image)
                preview_path = preview_root / preview_filename(path.relative_to(picture_root))
                generate_preview(image, preview_path)
                expected_previews.add(preview_path.resolve())
        except (OSError, UnidentifiedImageError, ValueError) as exc:
            raise GenerationError(f"Could not read photo {source}: {exc}") from exc
        except GenerationError as exc:
            raise GenerationError(f"Could not process photo {source}: {exc}") from exc

        latitude, longitude = coordinates
        photos.append(
            {
                "file": source,
                "preview": relative_url(preview_path),
                "latitude": round(latitude, 8),
                "longitude": round(longitude, 8),
                "captured": captured,
                "alt": (
                    f"Travel photo captured {captured}"
                    if captured
                    else "Geotagged family travel photo"
                ),
            }
        )

    if preview_root.exists():
        for old_preview in preview_root.rglob("*.jpg"):
            if old_preview.resolve() not in expected_previews:
                old_preview.unlink()
        for directory in sorted(preview_root.rglob("*"), reverse=True):
            if directory.is_dir():
                try:
                    directory.rmdir()
                except OSError:
                    pass

    return photos, omitted


def write_photos(photos: list[dict], output: Path) -> None:
    manifest = {
        "source": "assets/family/travels/pictures/",
        "generatedFrom": "Embedded EXIF GPSInfo and DateTime fields in loose JPEG files",
        "photos": photos,
    }
    output.write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
    )


def build(gps_root: Path, picture_root: Path, preview_root: Path) -> dict:
    source_routes, skipped_sources = collect_routes(gps_root)
    analyzed_routes = sanitize_routes(source_routes)
    renderable_routes = [
        route for route in analyzed_routes if route.display_segments
    ]
    routes, duplicate_count = deduplicate_routes(renderable_routes)
    photos, omitted_photos = collect_photos(picture_root, preview_root)
    write_routes(routes, ROUTES_OUTPUT)
    write_analysis(analyzed_routes, ANALYSIS_OUTPUT)
    write_photos(photos, PHOTO_OUTPUT)
    return {
        "sourceRoutes": len(analyzed_routes),
        "renderedRoutes": len(routes),
        "duplicatesMerged": duplicate_count,
        "detectedJumps": sum(
            len(route.detected_jumps) for route in analyzed_routes
        ),
        "displayBreaks": sum(
            len(route.display_breaks) for route in analyzed_routes
        ),
        "omittedPoints": sum(
            len(route.omitted_points) for route in analyzed_routes
        ),
        "skippedSources": skipped_sources,
        "partialSources": sorted(
            {route.source for route in routes if route.partial}
        ),
        "photos": len(photos),
        "omittedPhotos": omitted_photos,
    }


def parse_args() -> argparse.Namespace:
    return argparse.ArgumentParser(
        description="Generate local travel map data from GPS and photo sources."
    ).parse_args()


def main() -> int:
    parse_args()
    if not GPS_ROOT.is_dir():
        raise GenerationError(f"GPS source directory does not exist: {GPS_ROOT}")
    if not PICTURE_ROOT.is_dir():
        raise GenerationError(f"Photo source directory does not exist: {PICTURE_ROOT}")

    summary = build(GPS_ROOT, PICTURE_ROOT, PREVIEW_ROOT)
    print(
        "Generated travel map data: "
        f"{summary['renderedRoutes']} routes "
        f"({summary['duplicatesMerged']} duplicates merged), "
        f"{summary['displayBreaks']} GPS jumps split, "
        f"{summary['omittedPoints']} isolated points omitted, "
        f"{summary['photos']} geotagged photos."
    )
    for skipped in summary["skippedSources"]:
        print(f"Skipped GPS source: {skipped}")
    for partial in summary["partialSources"]:
        print(f"Warning: recovered complete points from truncated GPX source: {partial}")
    for omitted in summary["omittedPhotos"]:
        print(f"Omitted photo: {omitted}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except GenerationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
