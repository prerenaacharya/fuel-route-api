import csv
from collections import defaultdict

import geonamescache
import zipcodes
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from fuel.models import Place, Station
from fuel.services.geocoding import STATE_CODES, normalise


class Command(BaseCommand):
    help = "Build the offline place table and load the fuel prices (run once)."

    @transaction.atomic
    def handle(self, *args, **options):
        places = self.build_places()
        Place.objects.all().delete()
        Place.objects.bulk_create(places, batch_size=2000)

        stations, unlocated = self.build_stations(places)
        Station.objects.all().delete()
        Station.objects.bulk_create(stations, batch_size=2000)
        self.stdout.write(
            self.style.SUCCESS(
                f"Loaded {len(places)} places and {len(stations)} US stations "
                f"({unlocated} US stations could not be located)."
            )
        )

    def build_places(self):
        places, known = [], set()
        cities = geonamescache.GeonamesCache(min_city_population=500).get_cities()
        for city in cities.values():
            if city["countrycode"] not in ("US", "CA", "MX"):
                continue
            place = Place(
                key=normalise(city["name"]),
                name=city["name"],
                state=city["admin1code"],
                country=city["countrycode"],
                population=city["population"],
                lat=city["latitude"],
                lon=city["longitude"],
            )
            places.append(place)
            known.add((place.key, place.state))
            if place.key == "newyorkcity":  # GeoNames has no plain "New York"
                known.add(("newyork", "NY"))
                places.append(
                    Place(
                        key="newyork", name="New York", state="NY", country="US",
                        population=place.population, lat=place.lat, lon=place.lon,
                    )
                )

        # ZIP codes, plus the postal towns GeoNames lacks (centre of their ZIPs).
        towns = defaultdict(list)
        for row in zipcodes.list_all():
            if row["state"] not in STATE_CODES or not float(row["lat"] or 0):
                continue
            lat, lon = float(row["lat"]), float(row["long"])
            places.append(
                Place(
                    key=row["zip_code"], name=f"{row['city']} {row['zip_code']}",
                    state=row["state"], country="US", lat=lat, lon=lon,
                )
            )
            for name in {row["city"], *row["acceptable_cities"]}:
                towns[normalise(name), row["state"]].append((name, lat, lon))
        for (key, state), rows in towns.items():
            if (key, state) not in known:
                places.append(
                    Place(
                        key=key, name=rows[0][0], state=state, country="US",
                        lat=sum(r[1] for r in rows) / len(rows),
                        lon=sum(r[2] for r in rows) / len(rows),
                    )
                )
        return places

    def build_stations(self, places):
        located = {}
        for place in sorted(places, key=lambda p: p.population):
            if place.country == "US":
                located[place.key, place.state] = place  # most populous wins

        stations, unlocated = {}, set()
        with open(settings.FUEL_PRICES_CSV, encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                state = row["State"].strip()
                if state not in STATE_CODES:
                    continue  # Canadian station
                opis_id = int(row["OPIS Truckstop ID"])
                price = float(row["Retail Price"])
                if opis_id in stations:
                    # The file repeats stations with different prices and no date.
                    stations[opis_id].price = min(stations[opis_id].price, price)
                    continue
                place = located.get((normalise(row["City"]), state))
                if place is None:
                    unlocated.add(opis_id)
                    continue
                stations[opis_id] = Station(
                    opis_id=opis_id,
                    name=" ".join(row["Truckstop Name"].split()),
                    address=" ".join(row["Address"].split()),
                    city=row["City"].strip(),
                    state=state,
                    price=price,
                    lat=place.lat,
                    lon=place.lon,
                )
        return list(stations.values()), len(unlocated)
