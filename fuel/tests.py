import json
import random
from itertools import combinations
from unittest import mock

import numpy as np
import requests
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from .models import Place, Station
from .services import routing, stations
from .services.errors import LocationError
from .services.geocoding import geocode
from .services.optimizer import _fill_amounts, optimise

RANGE, MPG = 500, 10


def brute_force(miles, prices, distance, penalty):
    """Cheapest total over every possible set of stops."""
    best = None
    for size in range(1, len(miles) + 1):
        for stops in combinations(range(len(miles)), size):
            points = [0] + [miles[i] for i in stops] + [distance]
            if miles[stops[0]] > 0 or max(np.diff(points)) > RANGE - 1:
                continue
            bought = _fill_amounts(list(stops), miles, prices, distance, RANGE - 1, MPG, 0)
            total = sum(p.cost for p in bought) + penalty * len(bought)
            best = total if best is None else min(best, total)
    return best


class OptimizerTests(SimpleTestCase):
    def test_matches_brute_force(self):
        rng = random.Random(7)
        feasible = 0
        for _ in range(150):
            distance = rng.randint(300, 1800)
            miles = [0] + sorted(rng.sample(range(1, distance), 8))
            prices = [round(rng.uniform(2.7, 4.5), 3) for _ in miles]
            penalty = rng.choice([0, 5, 20])
            plan = optimise(miles, prices, distance, RANGE, MPG, 0, penalty)
            expected = brute_force(miles, prices, distance, penalty)
            if expected is None:
                self.assertIsNone(plan)
                continue
            feasible += 1
            total = sum(p.cost for p in plan) + penalty * len(plan)
            # The final amounts may use the 500th mile that planning holds back.
            self.assertLessEqual(total, expected + 1e-6)
            self.assertGreater(total, expected - 1.5)
            self.assertAlmostEqual(sum(p.gallons for p in plan), distance / MPG)
        self.assertGreater(feasible, 50)

    def test_never_exceeds_range(self):
        rng = random.Random(3)
        for _ in range(100):
            miles = [0.0] + sorted(rng.uniform(0, 2500) for _ in range(60))
            prices = [rng.uniform(2.7, 4.5) for _ in miles]
            plan = optimise(miles, prices, 2500.0, RANGE, MPG, 0, 5)
            if plan is None:
                continue
            fuel = position = 0.0
            for purchase in plan:
                fuel -= miles[purchase.index] - position
                position = miles[purchase.index]
                self.assertGreaterEqual(fuel, -1e-6)
                fuel += purchase.gallons * MPG
                self.assertLessEqual(fuel, RANGE + 1e-6)
            self.assertAlmostEqual(fuel, 2500.0 - position, places=4)

    def test_buys_only_enough_to_reach_cheaper_fuel(self):
        plan = optimise([0, 200], [4.0, 3.0], 600, RANGE, MPG)
        self.assertEqual([round(p.gallons, 6) for p in plan], [20, 40])

    def test_gap_longer_than_range_is_infeasible(self):
        self.assertIsNone(optimise([0, 600], [3.0, 3.0], 900, RANGE, MPG))

    def test_full_tank_covers_short_trip(self):
        self.assertEqual(optimise([0], [3.0], 400, RANGE, MPG, initial_range=500), [])


class PolylineTests(SimpleTestCase):
    def test_decodes_reference_example(self):
        points = routing.decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@")
        np.testing.assert_allclose(
            points, [[38.5, -120.2], [40.7, -120.95], [43.252, -126.453]]
        )


class ApiTests(TestCase):
    """A made-up straight road along latitude 40, about 1,060 miles long."""

    @classmethod
    def setUpTestData(cls):
        def place(key, name, state, lat, lon, country="US", population=1000):
            Place.objects.create(key=key, name=name, state=state, lat=lat, lon=lon,
                                 country=country, population=population)

        place("alpha", "Alpha", "CO", 40, -100)
        place("omega", "Omega", "OH", 40, -80)
        place("saintjohn", "St. John", "KS", 38, -98)
        place("10001", "New York 10001", "NY", 40.75, -73.99, population=0)
        place("springfield", "Springfield", "IL", 39.8, -89.6, population=114000)
        place("springfield", "Springfield", "MO", 37.2, -93.3, population=169000)
        place("toronto", "Toronto", "08", 43.7, -79.4, "CA", 2700000)
        place("toronto", "Toronto", "OH", 40.46, -80.6)
        for number, (lon, price) in enumerate([(-100, 3.5), (-95, 3.0), (-88, 3.2)]):
            Station.objects.create(opis_id=number, name=f"Stop {number}", address="I-1",
                                   city="X", state="CO", price=price, lat=40, lon=lon)

    def setUp(self):
        cache.clear()
        stations._load.cache_clear()
        self.addCleanup(stations._load.cache_clear)
        patcher = mock.patch.object(routing._session, "get", side_effect=self.osrm)
        self.get = patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def osrm(url, **kwargs):
        points = np.column_stack([np.full(400, 40.0), np.linspace(-100, -80, 400)])
        length = routing.haversine(points[:-1], points[1:]).sum()
        response = mock.Mock()
        response.json.return_value = {
            "code": "Ok",
            "routes": [{"distance": length * routing.METERS_PER_MILE,
                        "duration": 36000, "geometry": encode(points)}],
        }
        return response

    def test_plan(self):
        response = self.client.get("/api/route/", {"start": "Alpha, CO", "finish": "Omega, OH"})
        self.assertEqual(response.status_code, 200)
        plan = response.json()
        self.assertEqual([s["name"] for s in plan["fuel_stops"]], ["Stop 0", "Stop 1", "Stop 2"])
        self.assertAlmostEqual(plan["fuel_purchased_gallons"], plan["distance_miles"] / 10, delta=0.02)
        self.assertAlmostEqual(
            plan["total_fuel_cost_usd"], sum(s["cost_usd"] for s in plan["fuel_stops"]), delta=0.03)
        self.assertEqual(plan["routing_api_calls"], 1)

    def test_post_and_map_reuse_the_cached_route(self):
        body = {"start": "Alpha, Colorado", "finish": "Omega OH, USA"}
        first = self.client.post("/api/route/", json.dumps(body), content_type="application/json")
        page = self.client.get(first.json()["map_url"])
        self.assertContains(page, "Stop 1")
        self.assertEqual(self.get.call_count, 1)

    def test_estimates_first_price_when_no_station_is_near(self):
        Station.objects.filter(lon=-100).update(lon=-102)  # about 106 miles west
        response = self.client.get("/api/route/", {"start": "Alpha, CO", "finish": "Omega, OH"})
        first = response.json()["fuel_stops"][0]
        self.assertTrue(first["price_is_estimate"])
        self.assertEqual((first["lon"], first["price_per_gallon"]), (-100, 3.5))

    def test_falls_back_to_second_server(self):
        good = self.osrm("")
        self.get.side_effect = [requests.ConnectionError("down"), good]
        response = self.client.get("/api/route/", {"start": "Alpha, CO", "finish": "Omega, OH"})
        self.assertEqual(response.json()["routing_api_calls"], 2)

    def test_reports_outage(self):
        self.get.side_effect = requests.ConnectionError("down")
        response = self.client.get("/api/route/", {"start": "Alpha, CO", "finish": "Omega, OH"})
        self.assertEqual(response.status_code, 502)

    def test_bad_input(self):
        ok = {"start": "Alpha, CO", "finish": "Omega, OH"}
        for bad in ({"finish": ""}, {"initial_range": "501"}, {"stop_penalty": "nan"},
                    {"start": "Toronto"}, {"start": "43.7,-79.4"}, {"start": "00000"}):
            with self.subTest(bad):
                response = self.client.get("/api/route/", {**ok, **bad})
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json())
        response = self.client.post("/api/route/", "{", content_type="application/json")
        self.assertEqual(response.status_code, 400)

    def test_geocoding(self):
        self.assertEqual(geocode("Saint John, KS").lat, 38)
        self.assertEqual(geocode("10001-1234").lon, -73.99)
        self.assertEqual(geocode("Springfield").label, "Springfield, MO")
        self.assertEqual(geocode("Toronto, OH").lat, 40.46)
        self.assertEqual(geocode("40.1, -99.9").lat, 40.1)
        with self.assertRaises(LocationError):
            geocode("51.5, -0.1")


def encode(points):
    out, previous = [], np.zeros(2, dtype=np.int64)
    for point in np.round(points * 1e5).astype(np.int64):
        for delta in point - previous:
            value = ~(int(delta) << 1) if delta < 0 else int(delta) << 1
            while value >= 0x20:
                out.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            out.append(chr(value + 63))
        previous = point
    return "".join(out)
