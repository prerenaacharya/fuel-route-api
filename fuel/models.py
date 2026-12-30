from django.db import models


class Station(models.Model):
    """A US truck stop from the price file, placed at its city's coordinates."""

    opis_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=200)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    price = models.FloatField(help_text="USD per gallon")
    lat = models.FloatField()
    lon = models.FloatField()


class Place(models.Model):
    """Offline gazetteer: cities and ZIP codes, so geocoding needs no API call.

    Canadian and Mexican cities are kept only to recognise non-US input.
    """

    key = models.CharField(max_length=200, help_text="Normalised name, or ZIP code")
    name = models.CharField(max_length=200)
    state = models.CharField(max_length=10)
    country = models.CharField(max_length=2)
    population = models.PositiveIntegerField(default=0)
    lat = models.FloatField()
    lon = models.FloatField()

    class Meta:
        indexes = [
            models.Index(fields=["key", "state"]),
            models.Index(fields=["lat", "lon"]),
        ]
