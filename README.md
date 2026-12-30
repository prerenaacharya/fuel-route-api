# Fuel Route API

Give it a start and a finish in the USA. It returns the driving route, the most
cost-effective places to refuel, the total spent on fuel, and a link to a map.

Built with Django 6.1. Routing comes from [OSRM](https://project-osrm.org/) (free, no API key).

## Run it

```
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py load_data      # once, about 20 seconds
python manage.py runserver
```

Then open <http://localhost:8000/> to plan a trip on the map, call
<http://localhost:8000/api/route/?start=New York, NY&finish=Los Angeles, CA> for JSON, or import `postman_collection.json` into Postman. Run the tests with `python manage.py test`.

## API

`GET /api/route/` with query parameters, or `POST /api/route/` with JSON or form data.

| Parameter | Required | Meaning |
|---|---|---|
| `start`, `finish` | yes | `City, ST`, a ZIP code, `lat,lon`, or a street address |
| `initial_range` | no | Miles of fuel already in the tank, 0 to 500. Default 0 |
| `stop_penalty` | no | Dollars a stop must save to be worth making. Default 5; 0 gives the absolute cheapest plan |
| `alternatives` | no | `1` returns every route OSRM offers (usually two), each with its own fuel plan |

Main response fields:

| Field | Meaning |
|---|---|
| `map_url` | Interactive map of the route and fuel stops |
| `total_fuel_cost_usd` | Total spent on fuel |
| `fuel_stops` | Where to stop, gallons to buy, price and cost, in driving order |
| `route` | GeoJSON line of the route |
| `routing_api_calls` | Routing calls made for this request: 1, or 0 when cached |

With `alternatives=1`, the plan fields move into an `options` list with one entry per route,
marked `is_fastest` and `is_cheapest`. The map lets you switch between them. It is still a
single routing call.

Errors are `{"error": "..."}` with status 400 (bad input), 422 (no possible route),
502 (routing service down) or 503 (data not loaded).

## How it works

1. **Geocode** (`services/geocoding.py`): cities and ZIP codes come from a local table,
   with no network call. Only street addresses use one call to Nominatim.
2. **Route** (`services/routing.py`): one OSRM call, cached for 24 hours. A second free
   server is tried only if the first fails.
3. **Match stations** (`services/stations.py`): all stations are held in memory and compared
   with the route in one NumPy matrix product. Stations within 10 miles qualify; this widens
   to 25, then 50, only if the trip is otherwise impossible.
4. **Optimise** (`services/optimizer.py`): dynamic programming over station and tank level
   finds the cheapest stops and how much to buy at each. The tests check it against brute force.

## Assumptions

- The tank starts empty and is first filled near the start, so the total covers every mile
  driven. Use `initial_range=500` to start full and count only fuel bought on the way.
- The vehicle may arrive empty. Detours to stations are not added to the distance.
- `stop_penalty` only influences which stops are chosen. It is never part of the reported cost.
- **Station positions are approximate.** The price file has no coordinates, so each station is
  placed at the centre of its city.
- **Repeated stations:** the file lists some stations several times at different prices, with no
  date. The lowest price is used.
- Canadian stations in the file are ignored.
- **California is thinly covered:** the file's only stations there are in the far southeast. When
  no station is within 50 miles of the start, the nearest listed price (up to 250 miles away) is
  used for the first fill-up and marked `price_is_estimate`.
- The public OSRM servers are for light use. For production, host OSRM and change `OSRM_URLS`.
