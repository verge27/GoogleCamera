"""Google Routes API adapter; returns the planner's existing route schema.

No retries or implicit fallback: one user request must not silently make two paid calls.
"""

import math
from datetime import datetime, timezone
import requests

URL = 'https://routes.googleapis.com/directions/v2:computeRoutes'
FIELDS = 'routes.description,routes.distanceMeters,routes.duration,routes.polyline.encodedPolyline'


def waypoint(value):
    try:
        lat, lon = map(float, value.split(','))
    except (ValueError, AttributeError):
        return {'address': value}
    if not math.isfinite(lat) or not math.isfinite(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError('Invalid waypoint coordinates')
    return {'location': {'latLng': {'latitude': lat, 'longitude': lon}}}


def fetch_routes(origin, destination, api_key, alternatives=True, avoid='', departure_time='now'):
    choices = set(avoid.replace('|', ',').split(',')) - {''}
    if choices - {'tolls', 'highways', 'ferries'}:
        raise ValueError('Unsupported avoid option')
    payload = {
        'origin': waypoint(origin), 'destination': waypoint(destination),
        'travelMode': 'DRIVE', 'routingPreference': 'TRAFFIC_AWARE',
        'computeAlternativeRoutes': alternatives, 'polylineQuality': 'HIGH_QUALITY',
        'languageCode': 'en-GB', 'units': 'METRIC',
        'routeModifiers': {key: value in choices for key, value in
                           [('avoidTolls', 'tolls'), ('avoidHighways', 'highways'), ('avoidFerries', 'ferries')]},
    }
    if departure_time != 'now':
        payload['departureTime'] = datetime.fromtimestamp(float(departure_time), timezone.utc).isoformat()
    try:
        response = requests.post(URL, json=payload, headers={
            'X-Goog-Api-Key': api_key, 'X-Goog-FieldMask': FIELDS,
        }, timeout=30)
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError):
        raise ValueError('Routes API request failed; check API access, credentials and inputs') from None
    try:
        if not isinstance(data, dict) or not isinstance(data.get('routes'), list):
            raise ValueError('Missing routes array')
        routes = []
        for row in data['routes']:
            duration = row['duration']
            if not isinstance(duration, str) or not duration.endswith('s'):
                raise ValueError('Invalid duration')
            seconds, metres = float(duration[:-1]), row['distanceMeters']
            polyline = row['polyline']['encodedPolyline']
            if (not isinstance(metres, (int, float)) or isinstance(metres, bool)
                    or not math.isfinite(metres) or metres < 0
                    or not math.isfinite(seconds) or seconds < 0 or not isinstance(polyline, str) or not polyline):
                raise ValueError('Invalid route')
            routes.append({'summary': row.get('description', ''),
                           'legs': [{'distance': {'value': metres}, 'duration': {'value': seconds}}],
                           'overview_polyline': {'points': polyline}})
        return routes
    except (KeyError, TypeError, ValueError):
        raise ValueError('Routes API returned an invalid route schema') from None
