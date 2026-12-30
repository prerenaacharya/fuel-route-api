"""All stations held in memory, matched to a route with one matrix product."""

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from ..models import Station
from .errors import PlannerError
from .routing import haversine


@dataclass(frozen=True)
class Candidate:
    station: Station
    mile: float  # position along the route
    offset: float  # straight-line miles from the route
    estimated: bool = False  # no station here; price borrowed from the nearest one


@lru_cache(maxsize=1)
def _load():
    stations = list(Station.objects.all())
    if not stations:
        error = PlannerError("No fuel prices loaded. Run: python manage.py load_data")
        error.status = 503
        raise error
    coords = np.array([(s.lat, s.lon) for s in stations])
    return stations, coords, _unit_vectors(coords)


def _unit_vectors(coords):
    lat, lon = np.radians(coords).T
    return np.column_stack(
        [np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)]
    ).astype(np.float32)


def near_route(route, max_offset):
    """Candidates within max_offset miles of the route, in driving order."""
    stations, coords, vectors = _load()
    margin = max_offset / 40  # degrees; generous at any US latitude
    low, high = route.points.min(axis=0) - margin, route.points.max(axis=0) + margin
    inside = np.flatnonzero(((coords >= low) & (coords <= high)).all(axis=1))
    if not inside.size:
        return []
    # On a unit sphere the nearest point has the largest dot product.
    nearest = (vectors[inside] @ _unit_vectors(route.points).T).argmax(axis=1)
    offsets = haversine(coords[inside], route.points[nearest])
    found = [
        Candidate(stations[i], float(route.miles[n]), float(offset))
        for i, n, offset in zip(inside, nearest, offsets)
        if offset <= max_offset
    ]
    return sorted(found, key=lambda c: (c.mile, c.station.price))


def near_start(route, radii=(10, 25, 50), estimate_within=250):
    """The cheapest station around the start, where the first fill-up happens.

    The price file has almost no Californian stations, so for starts such as San
    Francisco the nearest listed price is used and marked as an estimate.
    """
    stations, coords, _ = _load()
    distances = haversine(coords, route.points[0])
    for radius in radii:
        close = np.flatnonzero(distances <= radius)
        if close.size:
            best = min(close, key=lambda i: (stations[i].price, distances[i]))
            return Candidate(stations[best], 0.0, float(distances[best]))
    nearest = int(distances.argmin())
    if distances[nearest] <= estimate_within:
        return Candidate(stations[nearest], 0.0, float(distances[nearest]), True)
    return None
