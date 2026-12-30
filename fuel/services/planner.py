"""Combine geocoding, routing, station matching and optimisation."""

from django.conf import settings

from .errors import NoRouteError
from .geocoding import geocode
from .optimizer import optimise
from .routing import get_route
from .stations import near_route, near_start


def plan_trip(start_text, finish_text, initial_range=0.0, penalty=None):
    if penalty is None:
        penalty = settings.DEFAULT_STOP_PENALTY
    start, finish = geocode(start_text), geocode(finish_text)
    route, api_calls = get_route(start, finish)
    candidates, purchases = _find_plan(route, initial_range, penalty)

    stops = [
        _describe(number, candidates[p.index], p, start)
        for number, p in enumerate(purchases, start=1)
    ]
    gallons = sum(p.gallons for p in purchases)
    cost = sum(p.cost for p in purchases)
    return {
        "start": _point(start),
        "finish": _point(finish),
        "distance_miles": round(route.distance_miles, 1),
        "duration_hours": round(route.duration_hours, 1),
        "total_fuel_cost_usd": round(cost, 2),
        "fuel_purchased_gallons": round(gallons, 2),
        "fuel_used_gallons": round(route.distance_miles / settings.VEHICLE_MPG, 2),
        "average_price_per_gallon": round(cost / gallons, 3) if gallons else None,
        "fuel_stops": stops,
        "assumptions": {
            "max_range_miles": settings.VEHICLE_RANGE_MILES,
            "mpg": settings.VEHICLE_MPG,
            "initial_range_miles": initial_range,
            "stop_penalty_usd": penalty,
        },
        "routing_api_calls": api_calls,
        "route": {
            "type": "LineString",  # GeoJSON order: longitude, latitude
            "coordinates": route.points[:, ::-1].round(5).tolist(),
        },
    }


def _find_plan(route, initial_range, penalty):
    if route.distance_miles <= initial_range:
        return [], []
    first = near_start(route)
    for corridor in settings.CORRIDOR_MILES:
        candidates = ([first] if first else []) + near_route(route, corridor)
        purchases = optimise(
            [c.mile for c in candidates],
            [c.station.price for c in candidates],
            route.distance_miles,
            settings.VEHICLE_RANGE_MILES,
            settings.VEHICLE_MPG,
            initial_range,
            penalty,
        )
        if purchases is not None:
            return candidates, purchases
    raise NoRouteError(
        "The price list has no stations close enough together to complete this route "
        f"with a {settings.VEHICLE_RANGE_MILES}-mile range."
    )


def _describe(number, candidate, purchase, start):
    station = candidate.station
    stop = {
        "stop": number,
        "name": station.name,
        "address": station.address,
        "city": station.city,
        "state": station.state,
        "lat": station.lat,
        "lon": station.lon,
        "mile": round(candidate.mile, 1),
        "miles_from_route": round(candidate.offset, 1),
        "price_per_gallon": round(station.price, 3),
        "gallons": round(purchase.gallons, 2),
        "cost_usd": round(purchase.cost, 2),
        "price_is_estimate": candidate.estimated,
    }
    if candidate.estimated:
        stop |= {
            "name": "Any station near the start",
            "address": f"Price from the nearest listed station: {station.name}, "
            f"{station.city}, {station.state} ({candidate.offset:.0f} miles away)",
            "city": start.label,
            "state": "",
            "lat": start.lat,
            "lon": start.lon,
            "miles_from_route": 0.0,
        }
    return stop


def _point(location):
    return {"label": location.label, "lat": location.lat, "lon": location.lon}
