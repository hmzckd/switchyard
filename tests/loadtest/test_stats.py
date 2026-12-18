import math

from loadtest.stats import Spread, in_flight, percentile


def test_percentiles_use_the_nearest_rank() -> None:
    values = [float(value) for value in range(100, 0, -1)]

    assert Spread.of(values) == Spread(50.0, 95.0, 99.0)


def test_a_single_value_is_every_percentile() -> None:
    assert Spread.of([7.0]) == Spread(7.0, 7.0, 7.0)


def test_no_values_have_no_percentile() -> None:
    assert math.isnan(percentile([], 95))


def test_one_slow_request_out_of_a_hundred_shows_only_at_p99() -> None:
    values = [10.0] * 99 + [5000.0]

    assert Spread.of(values) == Spread(10.0, 10.0, 10.0)
    assert Spread.of([10.0] * 98 + [5000.0] * 2) == Spread(10.0, 10.0, 5000.0)


def test_in_flight_counts_only_the_time_inside_the_window() -> None:
    spans = [(0.0, 10.0), (2.0, 4.0), (8.0, 20.0)]

    assert in_flight(spans, 2.0, 12.0) == (8.0 + 2.0 + 4.0) / 10.0
