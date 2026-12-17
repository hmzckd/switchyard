import logging

import pytest

from switchyard.routing.breaker import Breaker
from tests.support.clock import Clock


def breaker(clock: Clock) -> Breaker:
    return Breaker("fake/sim-large", failure_threshold=5, open_seconds=30, clock=clock)


def fail(target: Breaker, times: int) -> None:
    for _ in range(times):
        target.failed()


def test_a_healthy_target_lets_every_request_through() -> None:
    target = breaker(Clock())

    assert all(target.allow() for _ in range(100))
    assert target.state == "closed"


def test_five_failures_in_a_row_open_it() -> None:
    target = breaker(Clock())

    fail(target, 4)
    assert target.allow()
    target.failed()

    assert target.state == "open"
    assert not target.allow()


def test_a_success_in_between_starts_the_count_again() -> None:
    target = breaker(Clock())

    fail(target, 4)
    target.succeeded()
    fail(target, 4)

    assert target.state == "closed"


def test_after_thirty_seconds_exactly_one_trial_request_goes_through() -> None:
    clock = Clock()
    target = breaker(clock)
    fail(target, 5)

    clock.advance(29.9)
    assert not target.allow()
    clock.advance(0.1)
    trial = target.allow()
    others = [target.allow() for _ in range(10)]

    assert trial
    assert target.state == "half_open"
    assert not any(others)


def test_a_successful_trial_closes_it() -> None:
    clock = Clock()
    target = breaker(clock)
    fail(target, 5)
    clock.advance(30)
    target.allow()

    target.succeeded()

    assert target.state == "closed"
    assert all(target.allow() for _ in range(10))


def test_a_failed_trial_opens_it_for_another_thirty_seconds() -> None:
    clock = Clock()
    target = breaker(clock)
    fail(target, 5)
    clock.advance(30)
    target.allow()

    target.failed()

    assert target.state == "open"
    assert target.seconds_until_trial() == 30
    clock.advance(30)
    assert target.allow()


def test_a_trial_that_never_reports_back_is_replaced_after_thirty_seconds() -> None:
    clock = Clock()
    target = breaker(clock)
    fail(target, 5)
    clock.advance(30)
    target.allow()

    clock.advance(29)
    assert not target.allow()
    clock.advance(1)
    assert target.allow()


def test_every_change_is_logged_with_its_reason(caplog: pytest.LogCaptureFixture) -> None:
    clock = Clock()
    target = breaker(clock)

    with caplog.at_level(logging.WARNING, logger="switchyard.breaker"):
        fail(target, 5)
        clock.advance(30)
        target.allow()
        target.failed()
        clock.advance(30)
        target.allow()
        target.succeeded()

    assert [r.getMessage() for r in caplog.records] == [
        "breaker open target=fake/sim-large for 30 s, 5 failures in a row",
        "breaker half-open target=fake/sim-large, sending one trial request",
        "breaker open target=fake/sim-large for 30 s, the trial request failed",
        "breaker half-open target=fake/sim-large, sending one trial request",
        "breaker closed target=fake/sim-large",
    ]
