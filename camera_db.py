"""
Camera Database — Fetch, merge, and cache speed camera locations.
Sources: OpenStreetMap (Overpass API), Lufop API, local overrides.
"""

import json
import time
import logging
import math
import os
import re
import tempfile
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

import requests

log = logging.getLogger(__name__)


@dataclass
class SpeedCamera:
    lat: float
    lon: float
    speed_limit_mph: int       # enforced limit
    camera_type: str           # fixed, mobile_zone, average, traffic_light, unknown
    direction: float           # degrees, 0=north, -1=unknown/bidirectional
    road_name: str
    source: str                # osm, lufop, manual
    osm_id: Optional[int] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SpeedCamera":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


# ---------------------------------------------------------------------------
# Overpass API — OpenStreetMap
# ---------------------------------------------------------------------------

OVERPASS_QUERY_TEMPLATE = """
[out:json][timeout:{timeout}];
area["ISO3166-1"="{country}"]->.searchArea;
(
  node["highway"="speed_camera"](area.searchArea);
  node["man_made"="surveillance"]["surveillance:type"="camera"]["enforcement"="maxspeed"](area.searchArea);
  relation["type"="enforcement"]["enforcement"="maxspeed"](area.searchArea);
);
out body;
>;
out skel qt;
"""


def _parse_osm_speed(raw: str | None) -> int:
    """Parse OSM maxspeed tag → mph. Handles '30 mph', '50', '48 km/h'."""
    if not raw:
        return 0
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(mph|km/h)?", str(raw).strip().lower())
    if not match:
        return 0
    speed = float(match[1])
    # OSM's default unit is km/h, regardless of the country's road signs.
    if match[2] != "mph":
        speed /= 1.609344
    return round(speed) if math.isfinite(speed) else 0


def _parse_osm_direction(tags: dict) -> float:
    """Extract direction from OSM tags."""
    d = tags.get("direction", tags.get("camera:direction", ""))
    if not d:
        return -1.0
    # Cardinal directions
    cardinals = {
        "n": 0, "ne": 45, "e": 90, "se": 135,
        "s": 180, "sw": 225, "w": 270, "nw": 315,
        "north": 0, "south": 180, "east": 90, "west": 270,
    }
    if d.lower() in cardinals:
        return float(cardinals[d.lower()])
    try:
        return float(d)
    except ValueError:
        return -1.0


def _classify_camera_type(tags: dict) -> str:
    """Determine camera type from OSM tags."""
    ct = tags.get("enforcement", tags.get("camera:type", "")).lower()
    if "average" in ct or "specs" in ct or "vector" in ct:
        return "average"
    if "traffic" in ct or "red_light" in ct:
        return "traffic_light"
    if "mobile" in ct:
        return "mobile_zone"
    return "fixed"


def fetch_osm_cameras(
    overpass_url: str,
    country_code: str = "GB",
    timeout: int = 120,
) -> list[SpeedCamera]:
    """Fetch all speed cameras from OSM via Overpass API."""
    query = OVERPASS_QUERY_TEMPLATE.format(
        timeout=timeout, country=country_code
    )
    log.info(f"Querying Overpass API for {country_code} cameras...")

    try:
        resp = requests.post(
            overpass_url,
            data={"data": query},
            timeout=timeout + 30,
        )
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        log.error(f"Overpass API request failed: {e}")
        return []

    elements = data.get("elements", [])
    cameras = []
    nodes_by_id = {}

    # First pass: index all nodes
    for el in elements:
        if el["type"] == "node":
            nodes_by_id[el["id"]] = el

    # Second pass: extract cameras from nodes
    for el in elements:
        if el["type"] != "node":
            continue
        tags = el.get("tags", {})
        if not tags.get("highway") == "speed_camera" and not (
            tags.get("enforcement") == "maxspeed"
        ):
            continue

        speed = _parse_osm_speed(
            tags.get("maxspeed", tags.get("maxspeed:enforcement", ""))
        )
        road = tags.get("name", tags.get("ref", tags.get("road_name", "")))
        cam = SpeedCamera(
            lat=el["lat"],
            lon=el["lon"],
            speed_limit_mph=speed,
            camera_type=_classify_camera_type(tags),
            direction=_parse_osm_direction(tags),
            road_name=road,
            source="osm",
            osm_id=el["id"],
        )
        cameras.append(cam)

    log.info(f"Fetched {len(cameras)} cameras from OSM")
    return cameras


# ---------------------------------------------------------------------------
# Lufop API
# ---------------------------------------------------------------------------

def fetch_lufop_cameras(
    api_key: str,
    base_url: str,
    country: str = "GB",
) -> list[SpeedCamera]:
    """Fetch cameras from the Lufop open database."""
    if not api_key:
        log.info("No Lufop API key configured, skipping")
        return []

    log.info("Querying Lufop API...")
    cameras = []

    try:
        resp = requests.get(
            f"{base_url}/radars",
            params={"country": country, "limit": 10000},
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=60,
        )
        resp.raise_for_status()
        data = resp.json()

        rows = data if isinstance(data, list) else data.get("radars", [])
        for r in rows:
            cam_type = "fixed"
            rtype = str(r.get("type", "")).lower()
            if "mobile" in rtype:
                cam_type = "mobile_zone"
            elif "average" in rtype or "troncon" in rtype:
                cam_type = "average"

            speed = int(r.get("speed_limit", r.get("maxspeed", 0)))
            # Lufop may report in km/h — convert if > 80 (UK doesn't have limits above 70mph)
            if speed > 80:
                speed = int(speed * 0.621371)

            cameras.append(SpeedCamera(
                lat=float(r["lat"]),
                lon=float(r["lng"]),
                speed_limit_mph=speed,
                camera_type=cam_type,
                direction=float(r.get("direction", -1)),
                road_name=r.get("road", ""),
                source="lufop",
            ))

        log.info(f"Fetched {len(cameras)} cameras from Lufop")
    except requests.RequestException as e:
        log.error(f"Lufop API request failed: {e}")
    except (KeyError, ValueError) as e:
        log.error(f"Lufop data parse error: {e}")

    return cameras


# ---------------------------------------------------------------------------
# Local Cache
# ---------------------------------------------------------------------------

@dataclass
class CameraDatabase:
    cameras: list[SpeedCamera]
    last_updated: float  # unix timestamp
    source_counts: dict  # {"osm": N, "lufop": M, ...}

    def save(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "last_updated": self.last_updated,
            "source_counts": self.source_counts,
            "cameras": [c.to_dict() for c in self.cameras],
        }
        # A partial write must not destroy the last usable offline database.
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=path.name + ".", suffix=".tmp", delete=False) as f:
                temporary = Path(f.name)
                json.dump(data, f, indent=2, ensure_ascii=False, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        log.info(f"Saved {len(self.cameras)} cameras to {path}")

    @classmethod
    def load(cls, path: Path) -> Optional["CameraDatabase"]:
        if not path.exists():
            return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            cameras = [SpeedCamera.from_dict(c) for c in data["cameras"]]
            return cls(
                cameras=cameras,
                last_updated=data["last_updated"],
                source_counts=data.get("source_counts", {}),
            )
        except Exception as e:
            log.error(f"Failed to load camera DB from {path}: {e}")
            return None


def _deduplicate(cameras: list[SpeedCamera], threshold_m: float = 30.0) -> list[SpeedCamera]:
    """Remove duplicate cameras within threshold distance. Prefer OSM data."""
    from spatial_index import CameraIndex

    if not math.isfinite(threshold_m) or threshold_m < 0:
        raise ValueError("threshold_m must be finite and non-negative")

    # Sort: osm first (preferred), then by lat for determinism
    cameras.sort(key=lambda c: (0 if c.source == "osm" else 1, c.lat))
    kept = []
    used = set()
    index = CameraIndex(cameras)
    positions = {id(cam): i for i, cam in enumerate(cameras)}

    for i, cam in enumerate(cameras):
        if i in used:
            continue
        kept.append(cam)
        # Mark nearby duplicates
        nearby = sorted(index.query_radius(cam.lat, cam.lon, threshold_m),
                        key=lambda item: positions[id(item[0])])
        for duplicate, dist in nearby:
            j = positions[id(duplicate)]
            if j <= i or j in used:
                continue
            if dist < threshold_m:
                used.add(j)
                # Merge: fill in missing speed limit from duplicate
                if cam.speed_limit_mph == 0 and cameras[j].speed_limit_mph > 0:
                    cam.speed_limit_mph = cameras[j].speed_limit_mph

    return kept


def build_database(config) -> CameraDatabase:
    """Fetch from all sources, merge, deduplicate, cache."""
    db_path = config.db.db_path

    # Check if cached DB is fresh enough
    existing = CameraDatabase.load(db_path)
    if existing:
        age_hours = (time.time() - existing.last_updated) / 3600
        if age_hours < config.db.update_interval_hours:
            log.info(
                f"Using cached DB ({len(existing.cameras)} cameras, "
                f"{age_hours:.1f}h old)"
            )
            return existing

    # Fetch fresh data
    all_cameras = []

    osm = fetch_osm_cameras(
        config.db.overpass_url,
        config.db.country_code,
        config.db.overpass_timeout,
    )
    all_cameras.extend(osm)

    lufop = fetch_lufop_cameras(
        config.db.lufop_api_key,
        config.db.lufop_base_url,
        config.db.country_code,
    )
    all_cameras.extend(lufop)

    # Load any manual overrides
    manual_path = Path("data/manual_cameras.json")
    if manual_path.exists():
        try:
            with open(manual_path) as f:
                manual = [SpeedCamera.from_dict(c) for c in json.load(f)]
            all_cameras.extend(manual)
            log.info(f"Loaded {len(manual)} manual camera entries")
        except Exception as e:
            log.warning(f"Failed to load manual cameras: {e}")

    if not all_cameras:
        if existing and existing.cameras:
            log.warning("Refresh returned no cameras; keeping the stale last-good database unchanged")
            return existing
        raise RuntimeError("No cameras retrieved and no usable cache exists; update failed")

    # Deduplicate
    deduped = _deduplicate(all_cameras)

    counts = {}
    for c in deduped:
        counts[c.source] = counts.get(c.source, 0) + 1

    db = CameraDatabase(
        cameras=deduped,
        last_updated=time.time(),
        source_counts=counts,
    )
    db.save(db_path)
    return db
