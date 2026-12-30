"""Driving routes from OSRM: one call per new route, none for a cached one."""

import logging
from dataclasses import dataclass

import numpy as np
import requests
from django.conf import settings
from django.core.cache import cache

from .errors import NoRouteError, UpstreamError

logger = logging.getLogger(__name__)

METERS_PER_MILE = 1609.344
EARTH_RADIUS_MILES = 3958.8
MAX_ROUTE_POINTS = 3000

_session = requests.Session()  # keeps the TLS connection open between requests


@dataclass(frozen=True)
class Route:
    distance_miles: float
    duration_hours: float
    points: np.ndarray  # (n, 2) lat/lon in degrees
    miles: np.ndarray  # (n,) distance from the start at each point


def get_routes(start, finish, alternatives=False):
    """Return (routes, number of routing API calls made), the fastest route first.

    Alternatives come from the same single call. OSRM decides how many exist, so
    the list may still hold only one route.
    """
    kind = "routes" if alternatives else "route"
    cache_key = f"{kind}:{start.lat:.5f},{start.lon:.5f}:{finish.lat:.5f},{finish.lon:.5f}"
    if routes := cache.get(cache_key):
        return routes, 0
    params = {"overview": "full", "geometries": "polyline"}
    if alternatives:
        params["alternatives"] = settings.MAX_ALTERNATIVES
    path = f"{start.lon:.5f},{start.lat:.5f};{finish.lon:.5f},{finish.lat:.5f}"
    for calls, base_url in enumerate(settings.OSRM_URLS, start=1):
        try:
            response = _session.get(
                f"{base_url}/{path}",
                params=params,
                headers={"User-Agent": settings.HTTP_USER_AGENT},
                timeout=settings.ROUTING_TIMEOUT_SECONDS,
            )
            data = response.json()  # OSRM reports "NoRoute" as JSON with HTTP 400
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Routing server %s failed: %s", base_url, exc)
            continue
        code = data.get("code")
        if code in ("NoRoute", "NoSegment"):
            raise NoRouteError("There is no driving route between these locations.")
        if code == "Ok":
            found = data["routes"] if alternatives else data["routes"][:1]
            routes = [_build_route(item) for item in found]
            cache.set(cache_key, routes, settings.ROUTE_CACHE_SECONDS)
            return routes, calls
        logger.warning("Routing server %s answered %s", base_url, code)
    raise UpstreamError("The routing service is unavailable. Please try again shortly.")


def _build_route(data):
    points = decode_polyline(data["geometry"])
    total = data["distance"] / METERS_PER_MILE
    miles = np.concatenate([[0.0], np.cumsum(haversine(points[:-1], points[1:]))])
    if miles[-1] > 0:
        miles *= total / miles[-1]  # agree exactly with OSRM's road distance

    # Thin to evenly spaced points: smaller responses, faster station matching.
    if len(points) > MAX_ROUTE_POINTS:
        targets = np.linspace(0, miles[-1], MAX_ROUTE_POINTS)
        keep = np.unique(np.searchsorted(miles, targets).clip(0, len(points) - 1))
        points, miles = points[keep], miles[keep]
    return Route(total, data["duration"] / 3600, points, miles)


def haversine(a, b):
    """Great-circle miles between arrays of lat/lon pairs in degrees."""
    a, b = np.radians(a), np.radians(b)
    dlat, dlon = b[..., 0] - a[..., 0], b[..., 1] - a[..., 1]
    h = (
        np.sin(dlat / 2) ** 2
        + np.cos(a[..., 0]) * np.cos(b[..., 0]) * np.sin(dlon / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(h))


def decode_polyline(encoded):
    """Decode Google's polyline format (precision 5) into lat/lon rows."""
    deltas, value, shift = [], 0, 0
    for char in encoded.encode():
        char -= 63
        value |= (char & 0x1F) << shift
        shift += 5
        if char < 0x20:
            deltas.append(~(value >> 1) if value & 1 else value >> 1)
            value = shift = 0
    return np.array(deltas, dtype=np.int64).reshape(-1, 2).cumsum(axis=0) / 1e5
