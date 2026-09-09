"""Spherical KD-tree queries, including poles and the antimeridian."""

import math
import numpy as np
from scipy.spatial import KDTree

from camera_db import SpeedCamera
from geo_utils import haversine_m

EARTH_RADIUS_M = 6_371_000


def _unit_point(lat: float, lon: float):
    if not math.isfinite(lat) or not math.isfinite(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("Coordinates must be finite latitude/longitude in degrees")
    phi, lam = math.radians(lat), math.radians(lon)
    return [math.cos(phi) * math.cos(lam), math.cos(phi) * math.sin(lam), math.sin(phi)]


class CameraIndex:
    def __init__(self, cameras: list[SpeedCamera]):
        self._cameras = list(cameras)
        self._tree = KDTree([_unit_point(c.lat, c.lon) for c in cameras]) if cameras else None

    def query_radius(self, lat: float, lon: float, radius_m: float = 600.0):
        point = _unit_point(lat, lon)
        if not math.isfinite(radius_m) or radius_m < 0:
            raise ValueError("radius_m must be finite and non-negative")
        if self._tree is None:
            return []
        angle = min(radius_m / EARTH_RADIUS_M, math.pi)
        chord = 2 * math.sin(angle / 2)
        indices = self._tree.query_ball_point(point, r=chord + 1e-14)
        results = [(self._cameras[i], haversine_m(lat, lon, self._cameras[i].lat, self._cameras[i].lon)) for i in indices]
        return sorted((item for item in results if item[1] <= radius_m), key=lambda item: item[1])

    def nearest(self, lat: float, lon: float, k: int = 1):
        point = _unit_point(lat, lon)
        if isinstance(k, bool) or not isinstance(k, int) or k < 1:
            raise ValueError("k must be a positive integer")
        if self._tree is None:
            return []
        _, indices = self._tree.query(point, k=min(k, len(self._cameras)))
        results = [(self._cameras[int(i)], haversine_m(lat, lon, self._cameras[int(i)].lat, self._cameras[int(i)].lon)) for i in np.atleast_1d(indices)]
        return sorted(results, key=lambda item: item[1])

    @property
    def count(self) -> int:
        return len(self._cameras)
