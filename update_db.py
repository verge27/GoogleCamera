#!/usr/bin/env python3
"""
Standalone database update tool.
Run periodically (e.g. weekly cron) to refresh camera locations.

Usage:
    python update_db.py                  # Standard update
    python update_db.py --force          # Force refresh even if cache is fresh
    python update_db.py --stats          # Show database statistics
    python update_db.py --export-gpx     # Export cameras to GPX file
"""

import json
import argparse
import logging
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, ElementTree

from config import Config
from camera_db import build_database, CameraDatabase

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)


def show_stats(db: CameraDatabase):
    """Print database statistics."""
    print(f"\n{'='*50}")
    print(f"Camera Database Statistics")
    print(f"{'='*50}")
    print(f"Total cameras: {len(db.cameras)}")
    print(f"Last updated: {db.last_updated}")
    print(f"\nBy source:")
    for source, count in sorted(db.source_counts.items()):
        print(f"  {source}: {count}")

    # By type
    type_counts = {}
    for cam in db.cameras:
        type_counts[cam.camera_type] = type_counts.get(cam.camera_type, 0) + 1
    print(f"\nBy type:")
    for ctype, count in sorted(type_counts.items(), key=lambda x: -x[1]):
        print(f"  {ctype}: {count}")

    # Speed limit distribution
    limit_counts = {}
    for cam in db.cameras:
        limit = cam.speed_limit_mph
        if limit > 0:
            limit_counts[limit] = limit_counts.get(limit, 0) + 1
    print(f"\nBy speed limit:")
    for limit, count in sorted(limit_counts.items()):
        print(f"  {limit}mph: {count}")

    unknown = sum(1 for c in db.cameras if c.speed_limit_mph == 0)
    print(f"  unknown: {unknown}")
    print()


def export_gpx(db: CameraDatabase, output: str = "data/cameras.gpx"):
    """Export cameras to GPX format for import into GPS devices/apps."""
    gpx = Element("gpx", {
        "version": "1.1",
        "creator": "speed-camera-detector",
        "xmlns": "http://www.topografix.com/GPX/1/1",
    })

    for cam in db.cameras:
        wpt = SubElement(gpx, "wpt", {
            "lat": f"{cam.lat:.7f}",
            "lon": f"{cam.lon:.7f}",
        })
        name = SubElement(wpt, "name")
        limit_str = f"{cam.speed_limit_mph}mph" if cam.speed_limit_mph > 0 else "?"
        name.text = f"{cam.camera_type} {limit_str}"

        desc = SubElement(wpt, "desc")
        desc.text = f"{cam.camera_type} camera on {cam.road_name or 'unknown road'}"

        sym = SubElement(wpt, "sym")
        sym.text = "Danger Area"

    tree = ElementTree(gpx)
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    tree.write(output, xml_declaration=True, encoding="utf-8")
    log.info(f"Exported {len(db.cameras)} cameras to {output}")


def main():
    parser = argparse.ArgumentParser(description="Camera Database Updater")
    parser.add_argument("--force", action="store_true",
                        help="Force refresh")
    parser.add_argument("--stats", action="store_true",
                        help="Show statistics")
    parser.add_argument("--export-gpx", action="store_true",
                        help="Export to GPX file")
    args = parser.parse_args()

    Path("data").mkdir(exist_ok=True)
    config = Config()

    if args.force:
        config.db.update_interval_hours = 0

    db = build_database(config)

    if args.stats:
        show_stats(db)

    if args.export_gpx:
        export_gpx(db)


if __name__ == "__main__":
    main()
