"""Phase 6: the in-memory sliding-window rate limit (ARCHITECTURE 5.6)."""

from __future__ import annotations

import threading
import time
from collections import deque

import pytest

from app.ratelimit import Decision, SlidingWindowLimiter


class Clock:
    """A clock the test moves by hand."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def limiter(
    limit: int = 20, window_s: float = 60.0, **kwargs
) -> tuple[SlidingWindowLimiter, Clock]:
    clock = Clock()
    return SlidingWindowLimiter(limit, window_s, clock=clock, **kwargs), clock


def test_the_twenty_first_request_in_a_minute_is_turned_away():
    guard, _ = limiter(20)
    assert all(guard.check("a").allowed for _ in range(20))
    assert guard.check("a") == Decision(False, 60)


def test_the_window_resets_once_a_minute_has_passed():
    guard, clock = limiter(20)
    for _ in range(20):
        guard.check("a")
    assert not guard.check("a").allowed
    clock.advance(59.9)
    assert not guard.check("a").allowed
    clock.advance(0.1)  # a full minute since the first request
    assert guard.check("a").allowed


def test_it_slides_rather_than_resetting_all_at_once():
    guard, clock = limiter(3)
    for _ in range(3):  # at 0, 10 and 20 seconds
        assert guard.check("a").allowed
        clock.advance(10)
    assert not guard.check("a").allowed  # 30 s in: three requests inside the last minute
    clock.advance(30)  # 60 s: the first one has left the window, the other two have not
    assert guard.check("a").allowed
    assert not guard.check("a").allowed


def test_it_says_how_long_to_wait_in_whole_seconds_never_less_than_one():
    guard, clock = limiter(1)
    guard.check("a")
    clock.advance(10.2)
    assert guard.check("a") == Decision(False, 50)  # 49.8 s left, rounded up
    clock.advance(49.5)
    assert guard.check("a") == Decision(False, 1)  # 0.3 s left is still "wait 1 second"


def test_a_request_that_is_turned_away_does_not_extend_the_wait():
    guard, clock = limiter(2)
    guard.check("a")
    guard.check("a")
    for _ in range(100):  # hammering while blocked
        clock.advance(0.1)
        assert not guard.check("a").allowed
    clock.advance(50.1)  # 60.1 s after the two accepted requests
    assert guard.check("a").allowed


def test_each_client_has_its_own_allowance():
    guard, _ = limiter(1)
    assert guard.check("a").allowed and not guard.check("a").allowed
    assert guard.check("b").allowed


def test_a_flood_from_many_clients_cannot_grow_memory_without_bound():
    guard, _ = limiter(5, max_clients=50)
    for number in range(1000):
        guard.check(f"client-{number}")
    assert guard.tracked() <= 50


def test_clients_whose_window_has_passed_are_forgotten_first():
    guard, clock = limiter(5, max_clients=10)
    for number in range(10):
        guard.check(f"old-{number}")
    clock.advance(61)
    assert guard.check("new").allowed
    assert guard.tracked() == 1  # the ten old ones were swept, not the new one


def test_when_everyone_is_active_the_longest_quiet_clients_are_dropped_not_the_newest():
    guard, clock = limiter(5, max_clients=3)
    for name in ("a", "b", "c"):
        guard.check(name)
        clock.advance(1)
    guard.check("d")  # no room: "a", the longest quiet, goes
    assert guard.tracked() == 3
    assert guard.check("a").allowed  # starts again as if new (and pushes out another)
    assert guard.tracked() == 3


class SlowLengthDeque(deque):
    """A deque that takes a moment to say how long it is: a gap, for any thread that is not holding
    the lock, between "is there room?" and "take it"."""

    def __len__(self) -> int:
        length = super().__len__()
        time.sleep(0.0005)  # the answer is stale by the time the caller has it
        return length


def test_concurrent_requests_never_exceed_the_limit():
    guard, _ = limiter(20)  # the clock does not move
    guard._hits["a"] = SlowLengthDeque()
    allowed = []

    def hammer() -> None:
        allowed.extend(guard.check("a").allowed for _ in range(40))

    threads = [threading.Thread(target=hammer) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(allowed) == 320 and sum(allowed) == 20


@pytest.mark.parametrize(
    "kwargs", [{"limit": 0}, {"limit": -1}, {"window_s": 0}, {"max_clients": 0}]
)
def test_nonsense_settings_are_refused(kwargs):
    with pytest.raises(ValueError, match="must be positive"):
        SlidingWindowLimiter(**{"limit": 20, **kwargs})


def test_the_limiter_writes_nothing_to_any_log(capsys, caplog):
    guard, _ = limiter(1)
    guard.check("203.0.113.9")
    guard.check("203.0.113.9")
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "" and caplog.text == ""
