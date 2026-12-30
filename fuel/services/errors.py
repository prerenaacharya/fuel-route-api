class PlannerError(Exception):
    """An error that is safe to show to the API client."""

    status = 400


class LocationError(PlannerError):
    status = 400


class NoRouteError(PlannerError):
    status = 422


class UpstreamError(PlannerError):
    status = 502
