"""Choose where to refuel, and how much, at the lowest cost.

Dynamic programming over (station, miles of fuel in the tank). At a station we
either drive past or buy up to some level; buying from level f to level g costs

    penalty + (g - f) * price_per_mile

For every g the best f is a running minimum, so one station costs O(range) and
the whole trip O(stations * range): a few milliseconds even coast to coast.
"""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Purchase:
    index: int  # position in the list of stations passed in
    gallons: float
    cost: float


def optimise(miles, prices, distance, max_range, mpg, initial_range=0.0, penalty=0.0):
    """Return the purchases of the cheapest plan, or None if none is feasible.

    `miles` must be sorted. The vehicle may arrive with an empty tank.
    """
    chosen = _choose_stops(
        miles, prices, distance, int(max_range), mpg, initial_range, penalty
    )
    if chosen is None:
        return None
    return _fill_amounts(chosen, miles, prices, distance, max_range, mpg, initial_range)


def _choose_stops(miles, prices, distance, max_range, mpg, initial_range, penalty):
    if distance <= initial_range:
        return []
    # Work in whole miles. Rounding can hide up to a mile per leg, so plan with
    # one mile less range (and starting fuel); exact amounts are computed later.
    size = max_range  # tank levels 0 .. max_range - 1
    levels = np.arange(size)
    cost = np.full(size, np.inf)
    cost[max(0, min(int(initial_range), size) - 1) if initial_range else 0] = 0.0

    bought_from = np.full((len(miles), size), -1, dtype=np.int32)
    gaps = []
    position = 0
    for i, (mile, price) in enumerate(zip(miles, prices)):
        gap = round(mile) - position
        gaps.append(gap)
        position += gap
        cost = _drive(cost, gap)

        per_mile = price / mpg
        relative = cost - levels * per_mile
        running = np.minimum.accumulate(relative)
        # Index at which each running minimum was reached.
        source = np.maximum.accumulate(np.where(relative == running, levels, 0))
        buy = running + levels * per_mile + penalty
        better = buy < cost - 1e-9
        bought_from[i][better] = source[better]
        cost = np.where(better, buy, cost)

    last_gap = round(distance) - position
    cost = _drive(cost, last_gap)
    level = int(cost.argmin())
    if not np.isfinite(cost[level]):
        return None

    # Walk back from the finish to recover the stops.
    stops = []
    level += last_gap
    for i in range(len(miles) - 1, -1, -1):
        if bought_from[i][level] >= 0:
            stops.append(i)
            level = int(bought_from[i][level])
        level += gaps[i]
    return stops[::-1]


def _drive(cost, gap):
    """Burn `gap` miles of fuel; levels that would go negative are impossible."""
    if gap <= 0:
        return cost
    after = np.full_like(cost, np.inf)
    if gap < len(cost):
        after[:-gap] = cost[gap:]
    return after


def _fill_amounts(stops, miles, prices, distance, max_range, mpg, initial_range):
    """Exact amounts for the chosen stops.

    Buy just enough to reach the next cheaper stop, or fill up if none is in range.
    """
    purchases = []
    fuel, position = float(initial_range), 0.0
    for n, i in enumerate(stops):
        fuel -= miles[i] - position
        position = miles[i]
        target = distance
        for j in stops[n + 1 :]:
            if prices[j] <= prices[i]:
                target = miles[j]
                break
        need = min(target - position, max_range) - fuel
        if need > 1e-6:
            gallons = need / mpg
            purchases.append(Purchase(i, gallons, gallons * prices[i]))
            fuel += need
    return purchases
