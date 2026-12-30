import json
import math
from urllib.parse import urlencode

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from .services.errors import PlannerError
from .services.planner import plan_trip


@require_http_methods(["GET", "POST"])
def route(request):
    """The cheapest fuel plan as JSON, with a link to the map."""
    try:
        params = _parse(_read(request))
        plan = plan_trip(**params)
    except PlannerError as exc:
        return JsonResponse({"error": str(exc)}, status=exc.status)
    query = {
        "start": params["start_text"],
        "finish": params["finish_text"],
        "initial_range": params["initial_range"],
        "stop_penalty": params["penalty"],
    }
    if params["alternatives"]:
        query["alternatives"] = 1
    map_url = request.build_absolute_uri(f"{reverse('route-map')}?{urlencode(query)}")
    return JsonResponse({"map_url": map_url, **plan})


@require_GET
def route_map(request):
    """A search form and the plan on an interactive map. Reuses the cached route."""
    data = request.GET
    searched = "start" in data or "finish" in data
    form = {
        "start": data.get("start", ""),
        "finish": data.get("finish", ""),
        "alternatives": _flag(data, "alternatives") if searched else True,
    }
    if not searched:
        return render(request, "fuel/map.html", {"form": form})
    try:
        plan = plan_trip(**_parse(data))
    except PlannerError as exc:
        context = {"form": form, "error": str(exc)}
        return render(request, "fuel/map.html", context, status=exc.status)
    trip = {
        "start": plan["start"],
        "finish": plan["finish"],
        "options": plan.get("options") or [plan],
    }
    return render(request, "fuel/map.html", {"form": form, "trip": trip})


def _read(request):
    if request.method == "GET":
        return request.GET
    if request.content_type != "application/json":
        return request.POST
    try:
        data = json.loads(request.body)
    except ValueError as exc:
        raise PlannerError("The request body is not valid JSON.") from exc
    if not isinstance(data, dict):
        raise PlannerError("The request body must be a JSON object.")
    return data


def _parse(data):
    start, finish = (str(data.get(key) or "").strip() for key in ("start", "finish"))
    if not start or not finish:
        raise PlannerError("Both 'start' and 'finish' are required.")
    if max(len(start), len(finish)) > 200:
        raise PlannerError("'start' and 'finish' must be at most 200 characters.")
    return {
        "start_text": start,
        "finish_text": finish,
        "initial_range": _number(data, "initial_range", 0, settings.VEHICLE_RANGE_MILES),
        "penalty": _number(data, "stop_penalty", settings.DEFAULT_STOP_PENALTY, 1000),
        "alternatives": _flag(data, "alternatives"),
    }


def _flag(data, name):
    return str(data.get(name, "")).lower() in ("1", "true", "yes")


def _number(data, name, default, maximum):
    value = data.get(name)
    if value is None or value == "":
        return float(default)
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = math.nan
    if not 0 <= value <= maximum:
        raise PlannerError(f"'{name}' must be a number from 0 to {maximum}.")
    return value
