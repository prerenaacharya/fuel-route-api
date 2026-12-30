"""Turn user input into US coordinates, offline whenever possible."""

import re
import unicodedata
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from ..models import Place
from .errors import LocationError, UpstreamError

STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "district of columbia": "DC", "florida": "FL", "georgia": "GA", "hawaii": "HI",
    "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI",
    "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX",
    "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
STATE_CODES = set(STATES.values())

COORDS = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
ZIP = re.compile(r"^(\d{5})(?:-\d{4})?$")
COUNTRY_SUFFIX = re.compile(r"[,\s]+(usa|u\.s\.a\.|us|u\.s\.|united states)\s*$", re.I)
ABBREVIATIONS = {"st": "saint", "ste": "sainte", "ft": "fort", "mt": "mount"}


@dataclass(frozen=True)
class Location:
    label: str
    lat: float
    lon: float


def normalise(name):
    """'St. Louis' and 'Saint Louis' both become 'saintlouis'."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", text.lower().replace("'", ""))
    return "".join(ABBREVIATIONS.get(word, word) for word in words)


def state_code(text):
    text = text.strip().strip(".")
    if text.upper() in STATE_CODES:
        return text.upper()
    return STATES.get(text.lower())


def geocode(text):
    text = " ".join(text.split())
    if match := COORDS.match(text):
        return _from_coordinates(float(match[1]), float(match[2]))

    query = COUNTRY_SUFFIX.sub("", text)
    if match := ZIP.match(query):
        place = Place.objects.filter(key=match[1]).first()
        if place is None:
            raise LocationError(f"Unknown US ZIP code: {text!r}.")
        return _to_location(place)

    for name, state in _split_state(query):
        place = (
            Place.objects.filter(key=normalise(name), state=state, country="US")
            .order_by("-population")
            .first()
        )
        if place:
            return _to_location(place)

    if "," not in query:
        place = Place.objects.filter(key=normalise(query)).order_by("-population").first()
        if place and place.country == "US":
            return _to_location(place)
        if place:
            raise LocationError(
                f"{text!r} looks like a place outside the USA. "
                "If you mean a US city, add its state, e.g. 'Toronto, OH'."
            )
    return _from_nominatim(text)


def _split_state(query):
    """Yield the possible (city, state) readings of the query."""
    if "," in query:
        name, _, region = query.rpartition(",")
        if code := state_code(region):
            yield name, code
        return
    words = query.split()
    for size in (3, 2, 1):
        if len(words) > size and (code := state_code(" ".join(words[-size:]))):
            yield " ".join(words[:-size]), code


def _to_location(place):
    return Location(f"{place.name}, {place.state}", place.lat, place.lon)


def _from_coordinates(lat, lon):
    """Accept the point only if the nearest known town is a US one."""
    for reach in (0.25, 1.0):
        nearby = Place.objects.filter(
            lat__range=(lat - reach, lat + reach), lon__range=(lon - reach, lon + reach)
        )
        nearest = min(
            nearby, key=lambda p: (p.lat - lat) ** 2 + (p.lon - lon) ** 2, default=None
        )
        if nearest:
            if nearest.country == "US":
                return Location(f"{lat}, {lon}", lat, lon)
            break
    raise LocationError(f"Coordinates {lat}, {lon} are not within the USA.")


def _from_nominatim(text):
    cache_key = "geocode:" + normalise(text)
    if found := cache.get(cache_key):
        return found
    try:
        response = requests.get(
            settings.NOMINATIM_URL,
            params={"q": text, "countrycodes": "us", "format": "jsonv2", "limit": 1},
            headers={"User-Agent": settings.HTTP_USER_AGENT},
            timeout=settings.ROUTING_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        results = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise UpstreamError(
            "The address lookup service is unavailable. Try 'City, ST' or a ZIP code."
        ) from exc
    if not results:
        raise LocationError(f"Could not find {text!r} in the USA. Try 'City, ST'.")
    hit = results[0]
    location = Location(hit["display_name"], float(hit["lat"]), float(hit["lon"]))
    cache.set(cache_key, location, settings.ROUTE_CACHE_SECONDS)
    return location
