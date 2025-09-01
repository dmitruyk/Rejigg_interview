from math import radians, sin, cos, asin, sqrt
from typing import List, Optional, Tuple

EARTH_RADIUS_MILES = 3958.7613
RADIUS_LADDER = [1, 5, 10, 25, 50, 100, 500]


def haversine_miles(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """
    Great-circle distance between two points (in miles).
    """
    lat1, lng1, lat2, lng2 = map(radians, (lat1, lng1, lat2, lng2))
    dlat, dlng = lat2 - lat1, lng2 - lng1
    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlng / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * asin(sqrt(a))


def build_radius_sequence(initial_radius: Optional[float]) -> List[float]:
    """
    Returns the expansion sequence of radii per spec.
    Starts with the provided radius (if any), then expands through the ladder.
    """
    if initial_radius is None:
        return RADIUS_LADDER[:]
    initial_radius = float(initial_radius)
    seq = [initial_radius]
    seq.extend(r for r in RADIUS_LADDER if r > initial_radius)
    return seq


def parse_locations(raw_locs) -> Tuple[List[str], List[Tuple[float, float]]]:
    """
    Splits a locations payload into a list of state codes and a list of (lat, lng) tuples.
    """
    states, centers = [], []
    for loc in (raw_locs or []):
        st = (loc.get("state") or "").strip().upper()
        if st:
            states.append(st)
        if "lat" in loc and "lng" in loc:
            centers.append((float(loc["lat"]), float(loc["lng"])))
    return states, centers
