# GoogleCamera

Camera-location awareness, route comparison and KML/GPX export. Camera data can
be incomplete or stale; proximity does not prove that a camera applies to your
carriageway. Follow posted limits. This software is not a safety system.

## Install (Python 3.11 or later)

Use a separate virtual environment; do not install CameraKit into the same one.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
python route_planner.py --help
```

On Windows, activate with `.venv\\Scripts\\Activate.ps1`.

## Camera database

Fetch OpenStreetMap camera data with `python update_db.py --force --stats`, or
provide an existing CameraKit JSON database using `--database path/to/cameras.json`.
The included historical KML is not a current camera database and is not used as
fresh routing evidence. No camera-count claim is made.

Empty updates cannot replace an existing usable database; it is retained with its
original timestamp and a warning. Non-empty partial source outages still need
operator review. Lufop's schema and speed-unit convention have not been verified
against a live account; its existing speed heuristic is not certified.

## Routes

Set your own `GOOGLE_MAPS_API_KEY` in the environment. Enable Google's Routes API
on that key's project; API calls can incur charges. The legacy key-file fallback
`data/google_api_key.txt` remains supported and is ignored by git.

```bash
python route_planner.py "Brighton" "London"
python route_planner.py "Brighton" "London" --json
python route_planner.py "Brighton" "London" --api legacy
python route_planner.py --export-kml
python update_db.py --export-gpx
```

The default is now the current Routes API; `--api legacy` explicitly selects
Directions API for projects with legacy access. There is no automatic paid
fallback or retry. Existing analysis output fields are preserved.

References:
- https://developers.google.com/maps/documentation/routes/compute_route_directions
- https://developers.google.com/maps/documentation/routes/alternative-routes
- https://wiki.openstreetmap.org/wiki/Units

Coordinates without explicit OSM speed units use km/h, converted to rounded mph.
Scoring now checks the full returned polyline rather than skipping vertices;
the route itself is still the provider's geometry, not surveyed carriageway data.
The `sample_interval` Python argument remains accepted but no longer drops segments.

`--open-maps` prints an endpoints-only navigation link. Google Maps can choose a
different route: this link does **not** reproduce or guarantee the ranked route.

## Verify locally

```bash
python -m unittest discover -s tests -v
python -m pip check
python -m pip wheel --no-deps . -w dist
```

Tests cover the current API request/response contract with fixtures, malformed
polylines, segment proximity, closest-hit selection, multi-leg totals and XML
escaping. No live paid Google request or hardware run is claimed.

See SHARED-MODULES.md for provenance of the bundled CameraKit modules.
Source is MIT licensed; map data and Google services have their own terms.
