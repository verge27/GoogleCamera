"""
Geo Utilities — Distance, bearing, and direction matching.
"""

import math


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres between two GPS coords."""
    R = 6_371_000  # Earth radius in metres
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)

    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    a = min(1.0, max(0.0, a))
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial bearing in degrees from point 1 to point 2."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)

    x = math.sin(dl) * math.cos(phi2)
    y = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def angle_diff(a: float, b: float) -> float:
    """Smallest angle difference between two bearings (0-180)."""
    diff = abs(a - b) % 360
    return min(diff, 360 - diff)


def is_approaching(
    my_lat: float, my_lon: float, my_heading: float,
    cam_lat: float, cam_lon: float, cam_direction: float,
    heading_tolerance: float = 60.0,
) -> bool:
    """
    Check if we're heading towards a camera AND roughly aligned
    with the camera's enforcement direction.

    Returns True if:
    1. Our bearing to camera is roughly aligned with our heading (we're going towards it)
    2. Camera direction is unknown (-1) OR our heading is within tolerance of camera direction
    """
    # Bearing from us to camera
    bearing_to_cam = bearing_deg(my_lat, my_lon, cam_lat, cam_lon)

    # Are we heading towards it?
    if angle_diff(my_heading, bearing_to_cam) > heading_tolerance:
        return False

    # If camera direction unknown, assume it could be pointing at us
    if cam_direction < 0:
        return True

    # OSM "direction" is ambiguous: it can mean the way the camera physically
    # faces. Rear-facing cameras (Gatso) point same as traffic flow;
    # forward-facing cameras point opposite. Accept EITHER alignment to
    # avoid false negatives — a camera roughly aligned OR roughly opposite
    # to our heading could be enforcing our direction.
    same = angle_diff(my_heading, cam_direction) < heading_tolerance
    opposite = angle_diff(my_heading, (cam_direction + 180) % 360) < heading_tolerance
    return same or opposite


def metres_to_degrees(metres: float, lat: float) -> float:
    """
    Approximate conversion of metres to degrees at given latitude.
    Used for KD-tree radius queries.
    """
    # 1 degree latitude ≈ 111,320m
    # 1 degree longitude ≈ 111,320m * cos(lat)
    # Use average for a rough radius
    lat_deg = metres / 111_320
    lon_deg = metres / (111_320 * math.cos(math.radians(lat)))
    return max(lat_deg, lon_deg)
