"""
Route Planner — Camera-aware routing via Google Directions API.

Fetches alternative routes between origin/destination, scores each by
speed camera exposure, and recommends the cleanest route. Can also
generate optimised waypoints to dodge camera clusters.

Requires: GOOGLE_MAPS_API_KEY environment variable or config.
"""

import os
import json
import logging
import argparse
import math
import sys
from xml.sax.saxutils import escape
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import requests
import numpy as np

from config import Config
from camera_db import CameraDatabase, SpeedCamera
from spatial_index import CameraIndex
from geo_utils import haversine_m, bearing_deg

log = logging.getLogger(__name__)

GOOGLE_DIRECTIONS_URL = "https://maps.googleapis.com/maps/api/directions/json"
GOOGLE_GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"


# ---------------------------------------------------------------------------
# Polyline decoder (Google's encoded polyline format)
# ---------------------------------------------------------------------------

def decode_polyline(encoded: str) -> list[tuple[float, float]]:
    """Decode a bounded Google polyline, rejecting truncated or invalid input."""
    if not isinstance(encoded, str):
        raise ValueError("Polyline must be text")
    points, index, coordinates = [], 0, [0, 0]
    while index < len(encoded):
        for axis in range(2):
            value, shift = 0, 0
            while True:
                if index >= len(encoded) or shift > 30:
                    raise ValueError("Truncated or oversized polyline coordinate")
                byte = ord(encoded[index]) - 63
                index += 1
                if not 0 <= byte <= 63:
                    raise ValueError("Invalid polyline character")
                value |= (byte & 31) << shift
                shift += 5
                if byte < 32:
                    break
            coordinates[axis] += ~(value >> 1) if value & 1 else value >> 1
        lat, lon = coordinates[0] / 1e5, coordinates[1] / 1e5
        if not -90 <= lat <= 90 or not -180 <= lon <= 180:
            raise ValueError("Polyline coordinate outside latitude/longitude bounds")
        points.append((lat, lon))
    return points


# ---------------------------------------------------------------------------
# Route scoring
# ---------------------------------------------------------------------------

@dataclass
class CameraHit:
    """A camera that falls within proximity of a route."""
    camera: SpeedCamera
    distance_to_route_m: float
    nearest_route_point: tuple[float, float]


@dataclass
class ScoredRoute:
    """A route with camera exposure analysis."""
    route_index: int
    summary: str
    distance_km: float
    duration_min: float
    camera_hits: list[CameraHit]
    camera_score: float          # lower = fewer cameras
    weighted_score: float        # factors in camera severity
    polyline_points: list[tuple[float, float]]
    google_route: dict           # raw Google API response

    @property
    def camera_count(self) -> int:
        return len(self.camera_hits)

    @property
    def fixed_count(self) -> int:
        return sum(1 for h in self.camera_hits if h.camera.camera_type == "fixed")

    @property
    def average_count(self) -> int:
        return sum(1 for h in self.camera_hits if h.camera.camera_type == "average")


def _along(start, heading, angle):
    phi, lam = map(math.radians, start)
    new_phi = math.asin(max(-1, min(1, math.sin(phi) * math.cos(angle)
                                  + math.cos(phi) * math.sin(angle) * math.cos(heading))))
    new_lam = lam + math.atan2(math.sin(heading) * math.sin(angle) * math.cos(phi),
                              math.cos(angle) - math.sin(phi) * math.sin(new_phi))
    return math.degrees(new_phi), (math.degrees(new_lam) + 180) % 360 - 180


def score_route(polyline_points, camera_index, proximity_m=100.0, sample_interval=3):
    """Distance to every great-circle segment, not just sparse route vertices.

    sample_interval remains accepted for compatibility but no longer skips geometry.
    Proximity is geographic, not proof of the same carriageway or enforcement direction.
    """
    if isinstance(sample_interval, bool) or not isinstance(sample_interval, int) or sample_interval < 1:
        raise ValueError("sample_interval must be a positive integer")
    if not math.isfinite(proximity_m) or proximity_m <= 0:
        raise ValueError("proximity_m must be finite and positive")
    for lat, lon in polyline_points:
        if not math.isfinite(lat) or not math.isfinite(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
            raise ValueError("Invalid route coordinate")
    if not polyline_points:
        return []
    hits = {}
    segments = list(zip(polyline_points, polyline_points[1:])) or [(polyline_points[0], polyline_points[0])]
    radius = 6_371_000
    for start, end in segments:
        length = haversine_m(*start, *end)
        if length >= math.pi * radius - 1:
            raise ValueError("Antipodal segment has no unique route")
        heading = math.radians(bearing_deg(*start, *end))
        midpoint = _along(start, heading, length / radius / 2)
        for cam, _ in camera_index.query_radius(*midpoint, radius_m=length / 2 + proximity_m):
            delta = haversine_m(*start, cam.lat, cam.lon) / radius
            theta = math.radians(bearing_deg(*start, cam.lat, cam.lon)) - heading
            along = math.atan2(math.sin(delta) * math.cos(theta), math.cos(delta))
            closest = _along(start, heading, min(length / radius, max(0.0, along)))
            distance = haversine_m(*closest, cam.lat, cam.lon)
            key = (cam.source, cam.osm_id, cam.lat, cam.lon, cam.camera_type, cam.direction)
            if distance <= proximity_m and (key not in hits or distance < hits[key].distance_to_route_m):
                hits[key] = CameraHit(cam, distance, closest)
    return list(hits.values())


def compute_weighted_score(hits: list[CameraHit]) -> float:
    """
    Weighted camera score. Higher = worse.
    Average speed cameras penalised more heavily (sustained enforcement).
    """
    score = 0.0
    for hit in hits:
        base = 1.0
        # Weight by camera type
        if hit.camera.camera_type == "average":
            base = 3.0  # avg speed zones are the worst
        elif hit.camera.camera_type == "fixed":
            base = 1.5
        elif hit.camera.camera_type == "mobile_zone":
            base = 1.0
        elif hit.camera.camera_type == "traffic_light":
            base = 0.5

        # Closer to route = higher weight
        proximity_factor = max(0.5, 1.0 - (hit.distance_to_route_m / 200.0))
        score += base * proximity_factor

    return round(score, 2)


# ---------------------------------------------------------------------------
# Google Directions API
# ---------------------------------------------------------------------------

def get_api_key() -> str:
    """Get Google Maps API key from env or config file."""
    key = os.environ.get("GOOGLE_MAPS_API_KEY", "")
    if not key:
        key_file = Path("data/google_api_key.txt")
        if key_file.exists():
            key = key_file.read_text().strip()
    if not key:
        raise ValueError(
            "No Google Maps API key. Set GOOGLE_MAPS_API_KEY env var "
            "or create data/google_api_key.txt"
        )
    return key


def fetch_routes(
    origin: str,
    destination: str,
    api_key: str,
    alternatives: bool = True,
    avoid: str = "",
    departure_time: str = "now",
    backend: str = "routes",
) -> list[dict]:
    """
    Fetch routes from Google Directions API.

    Args:
        origin: Start address or "lat,lon"
        destination: End address or "lat,lon"
        api_key: Google Maps API key
        alternatives: Request alternative routes
        avoid: Comma-separated: tolls, highways, ferries
        departure_time: "now" or unix timestamp

    Returns:
        List of route dicts from Google API
    """
    if backend == "routes":
        from routes_api import fetch_routes as fetch_current
        return fetch_current(origin, destination, api_key, alternatives, avoid, departure_time)
    if backend != "legacy":
        raise ValueError("backend must be routes or legacy")
    params = {
        "origin": origin,
        "destination": destination,
        "key": api_key,
        "alternatives": str(alternatives).lower(),
        "departure_time": departure_time,
        "units": "imperial",
    }
    if avoid:
        params["avoid"] = avoid.replace(',', '|')

    log.info(f"Fetching routes: {origin} → {destination}")

    resp = requests.get(GOOGLE_DIRECTIONS_URL, params=params, timeout=15)
    resp.raise_for_status()
    data = resp.json()

    if data["status"] != "OK":
        raise ValueError(f"Directions API error: {data['status']} — {data.get('error_message', '')}")

    return data["routes"]


def geocode(address: str, api_key: str) -> tuple[float, float]:
    """Geocode an address to (lat, lon)."""
    resp = requests.get(
        GOOGLE_GEOCODE_URL,
        params={"address": address, "key": api_key},
        timeout=10,
    )
    resp.raise_for_status()
    data = resp.json()
    if data["status"] != "OK":
        raise ValueError(f"Geocode error: {data['status']}")
    loc = data["results"][0]["geometry"]["location"]
    return loc["lat"], loc["lng"]


# ---------------------------------------------------------------------------
# Route analysis pipeline
# ---------------------------------------------------------------------------

def analyse_routes(
    origin: str,
    destination: str,
    camera_index: CameraIndex,
    api_key: str,
    proximity_m: float = 100.0,
    avoid: str = "",
    backend: str = "routes",
) -> list[ScoredRoute]:
    """
    Full pipeline: fetch routes, score each by camera exposure, rank.
    Returns routes sorted by weighted camera score (best first).
    """
    routes = fetch_routes(
        origin, destination, api_key,
        alternatives=True, avoid=avoid, backend=backend,
    )

    scored = []
    for i, route in enumerate(routes):
        # Extract route summary
        summary = route.get("summary", f"Route {i+1}")
        distance_km = sum(leg["distance"]["value"] for leg in route["legs"]) / 1000
        duration_min = sum(leg["duration"]["value"] for leg in route["legs"]) / 60

        # Decode the full polyline
        polyline_enc = route["overview_polyline"]["points"]
        points = decode_polyline(polyline_enc)

        # Score against camera database
        hits = score_route(points, camera_index, proximity_m=proximity_m)
        weighted = compute_weighted_score(hits)

        scored.append(ScoredRoute(
            route_index=i,
            summary=summary,
            distance_km=round(distance_km, 1),
            duration_min=round(duration_min, 1),
            camera_hits=hits,
            camera_score=float(len(hits)),
            weighted_score=weighted,
            polyline_points=points,
            google_route=route,
        ))

    # Sort: lowest weighted score first (fewest/least severe cameras)
    scored.sort(key=lambda r: (r.weighted_score, r.camera_count, r.duration_min))
    return scored


# ---------------------------------------------------------------------------
# Google Maps URL generator
# ---------------------------------------------------------------------------

def generate_google_maps_url(
    origin: str,
    destination: str,
    waypoints: list[tuple[float, float]] | None = None,
) -> str:
    """
    Generate a Google Maps navigation URL that opens directly in Maps app.
    Waypoints force the route through specific points (away from cameras).
    """
    base = "https://www.google.com/maps/dir/?api=1"
    url = f"{base}&origin={requests.utils.quote(origin)}&destination={requests.utils.quote(destination)}"
    url += "&travelmode=driving"

    if waypoints:
        wp_str = "|".join(f"{lat},{lon}" for lat, lon in waypoints)
        url += f"&waypoints={requests.utils.quote(wp_str)}"

    return url


# ---------------------------------------------------------------------------
# KML export (for Google My Maps camera overlay)
# ---------------------------------------------------------------------------

def export_cameras_kml(
    cameras: list[SpeedCamera],
    output: str = "data/speed_cameras.kml",
):
    """
    Export cameras to KML for import into Google My Maps.
    This creates a visual overlay — you'll see all cameras on the map
    while navigating, even though it doesn't affect routing.
    """
    type_styles = {
        "fixed": {"color": "ff0000ff", "icon": "http://maps.google.com/mapfiles/kml/paddle/red-circle.png"},
        "average": {"color": "ff00a5ff", "icon": "http://maps.google.com/mapfiles/kml/paddle/orange-circle.png"},
        "mobile_zone": {"color": "ff00ffff", "icon": "http://maps.google.com/mapfiles/kml/paddle/ylw-circle.png"},
        "traffic_light": {"color": "ffff00ff", "icon": "http://maps.google.com/mapfiles/kml/paddle/purple-circle.png"},
        "unknown": {"color": "ff888888", "icon": "http://maps.google.com/mapfiles/kml/paddle/wht-circle.png"},
    }

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        '<Document>',
        '<name>UK Speed Cameras</name>',
        '<description>Speed camera locations from OpenStreetMap + Lufop</description>',
    ]

    # Style definitions
    for type_name, style in type_styles.items():
        lines.append(f'<Style id="style_{type_name}">')
        lines.append('  <IconStyle>')
        lines.append(f'    <color>{style["color"]}</color>')
        lines.append(f'    <Icon><href>{style["icon"]}</href></Icon>')
        lines.append('    <scale>0.8</scale>')
        lines.append('  </IconStyle>')
        lines.append('</Style>')

    # Camera placemarks
    for cam in cameras:
        limit_str = f"{cam.speed_limit_mph}mph" if cam.speed_limit_mph > 0 else "unknown"
        road = cam.road_name or "Unknown road"
        style = f"style_{cam.camera_type}" if cam.camera_type in type_styles else "style_unknown"

        lines.append('<Placemark>')
        lines.append(f'  <name>{escape(cam.camera_type)} — {limit_str}</name>')
        lines.append(f'  <description>{escape(road)} | {escape(cam.source)} | {escape(cam.camera_type)}</description>')
        lines.append(f'  <styleUrl>#{style}</styleUrl>')
        lines.append('  <Point>')
        lines.append(f'    <coordinates>{cam.lon},{cam.lat},0</coordinates>')
        lines.append('  </Point>')
        lines.append('</Placemark>')

    lines.append('</Document>')
    lines.append('</kml>')

    Path(output).parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    log.info(f"Exported {len(cameras)} cameras to KML: {output}")
    return output


# ---------------------------------------------------------------------------
# Report generator
# ---------------------------------------------------------------------------

def print_route_report(scored_routes: list[ScoredRoute]):
    """Print a comparison table of scored routes."""
    print()
    print("=" * 72)
    print("CAMERA-AWARE ROUTE COMPARISON")
    print("=" * 72)

    for i, route in enumerate(scored_routes):
        marker = " ◀ RECOMMENDED" if i == 0 else ""
        print(f"\n{'─' * 72}")
        print(
            f"Route {route.route_index + 1}: {route.summary}{marker}"
        )
        print(
            f"  Distance: {route.distance_km} km | "
            f"Duration: {route.duration_min:.0f} min"
        )
        print(
            f"  Cameras:  {route.camera_count} total "
            f"({route.fixed_count} fixed, {route.average_count} avg speed)"
        )
        print(f"  Score:    {route.weighted_score} (lower = better)")

        if route.camera_hits:
            print(f"  Camera breakdown:")
            for hit in route.camera_hits:
                cam = hit.camera
                limit = f"{cam.speed_limit_mph}mph" if cam.speed_limit_mph > 0 else "?mph"
                road = cam.road_name[:30] if cam.road_name else "unknown"
                print(
                    f"    • {cam.camera_type:<14} {limit:<6} "
                    f"{hit.distance_to_route_m:>4.0f}m from route | {road}"
                )

    if len(scored_routes) > 1:
        best = scored_routes[0]
        worst = scored_routes[-1]
        avoided = worst.camera_count - best.camera_count
        time_diff = best.duration_min - worst.duration_min if worst != best else 0

        print(f"\n{'─' * 72}")
        print(f"Recommendation: Route {best.route_index + 1} ({best.summary})")
        if avoided > 0:
            print(f"  Avoids {avoided} camera(s) vs worst route")
        if abs(time_diff) > 1:
            if time_diff > 0:
                print(f"  Costs {time_diff:.0f} min extra travel time")
            else:
                print(f"  Saves {-time_diff:.0f} min travel time")

    print("=" * 72)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Camera-aware route planner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python route_planner.py "Brighton" "London"
  python route_planner.py "50.8429,-0.1313" "51.5074,-0.1278"
  python route_planner.py "Brighton" "Gatwick Airport" --proximity 150
  python route_planner.py --export-kml
  python route_planner.py "Brighton" "London" --open-maps
        """,
    )
    parser.add_argument("origin", nargs="?", help="Start location")
    parser.add_argument("destination", nargs="?", help="End location")
    parser.add_argument("--proximity", type=float, default=100.0,
                        help="Camera proximity threshold in metres (default: 100)")
    parser.add_argument("--avoid", type=str, default="",
                        help="Google avoid options: tolls,highways,ferries")
    parser.add_argument("--export-kml", action="store_true",
                        help="Export camera overlay KML for Google My Maps")
    parser.add_argument("--open-maps", action="store_true",
                        help="Print endpoints-only Maps link (may select a different route)")
    parser.add_argument("--json", action="store_true",
                        help="Output results as JSON")
    parser.add_argument("--database", type=Path, default=Path("data/cameras.json"),
                        help="CameraKit-compatible JSON database")
    parser.add_argument("--api", choices=['routes', 'legacy'], default='routes',
                        help="Google API (default: current Routes API)")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    config = Config()
    config.db.db_path = args.database
    if not args.export_kml and (not args.origin or not args.destination):
        parser.error("origin and destination are required unless exporting KML")

    # Load camera database
    db = CameraDatabase.load(config.db.db_path)
    if not db:
        log.error("No camera database found. Run: python update_db.py --force")
        return 1

    log.info(f"Loaded {len(db.cameras)} cameras")
    camera_index = CameraIndex(db.cameras)

    # KML export mode
    if args.export_kml:
        export_cameras_kml(db.cameras)
        print("\nKML exported to data/speed_cameras.kml")
        print("Import into Google My Maps: https://www.google.com/maps/d/")
        print("  1. Create new map → Import → Upload speed_cameras.kml")
        print("  2. Enable the layer while navigating to see cameras on map")
        return

    # Route analysis mode
    if not args.origin or not args.destination:
        parser.print_help()
        return

    try:
        api_key = get_api_key()
        scored = analyse_routes(args.origin, args.destination, camera_index, api_key,
                                proximity_m=args.proximity, avoid=args.avoid, backend=args.api)
    except (ValueError, requests.RequestException):
        # Requests exceptions can include the key-bearing legacy URL. Do not log them.
        log.error("Route request failed. Check credentials, API access and route inputs; no route was produced.")
        return 1
    if not scored:
        log.error("No routes returned; no recommendation available")
        return 1

    if args.json:
        output = []
        for r in scored:
            output.append({
                "route_index": r.route_index,
                "summary": r.summary,
                "distance_km": r.distance_km,
                "duration_min": r.duration_min,
                "camera_count": r.camera_count,
                "fixed_cameras": r.fixed_count,
                "average_cameras": r.average_count,
                "weighted_score": r.weighted_score,
                "cameras": [
                    {
                        "type": h.camera.camera_type,
                        "speed_limit_mph": h.camera.speed_limit_mph,
                        "road": h.camera.road_name,
                        "distance_to_route_m": round(h.distance_to_route_m),
                    }
                    for h in r.camera_hits
                ],
            })
        print(json.dumps(output, indent=2))
    else:
        print_route_report(scored)

    # Google Maps URL
    if args.open_maps and scored:
        best = scored[0]
        url = generate_google_maps_url(args.origin, args.destination)
        print("\nGoogle Maps URL (endpoints only; Maps may choose a different route):")
        print(url)


if __name__ == "__main__":
    sys.exit(main())
