import threading

import pytest

from policy.ledger import (
    Ledger,
    QuotaExceeded,
    ReservationClosed,
    UnknownQuota,
    UnknownReservation,
)


class Clock:
    def __init__(self, value=0.0):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


def test_reserve_decrements_and_commit_reconciles():
    ledger = Ledger()
    ledger.register_quota("q", {"rpm": 5, "tpm": 1000})

    rid = ledger.reserve("q", {"rpm": 1, "tpm": 400})
    assert ledger.snapshot("q") == {"rpm": 4, "tpm": 600}

    overage = ledger.commit(rid, {"tpm": 250})
    assert overage == {}
    # 150 tokens reserved but unused are returned.
    assert ledger.snapshot("q") == {"rpm": 4, "tpm": 750}


def test_reserve_is_atomic_across_dimensions():
    ledger = Ledger()
    ledger.register_quota("q", {"rpm": 10, "tpm": 100})

    with pytest.raises(QuotaExceeded) as exc:
        ledger.reserve("q", {"rpm": 1, "tpm": 500})
    assert exc.value.dimension == "tpm"
    # Nothing leaked from the failed multi-dimension reservation.
    assert ledger.snapshot("q") == {"rpm": 10, "tpm": 100}


def test_overrun_raises_and_does_not_mutate():
    ledger = Ledger()
    ledger.register_quota("q", {"rpm": 2})
    ledger.reserve("q", {"rpm": 2})
    with pytest.raises(QuotaExceeded):
        ledger.reserve("q", {"rpm": 1})
    assert ledger.snapshot("q") == {"rpm": 0}


def test_release_returns_reservation():
    ledger = Ledger()
    ledger.register_quota("q", {"neurons": 100.0})
    rid = ledger.reserve("q", {"neurons": 40.0})
    ledger.release(rid)
    assert ledger.snapshot("q") == {"neurons": 100.0}
    with pytest.raises(ReservationClosed):
        ledger.release(rid)


def test_commit_is_idempotent_guard():
    ledger = Ledger()
    ledger.register_quota("q", {"rpm": 5})
    rid = ledger.reserve("q", {"rpm": 1})
    ledger.commit(rid, {"rpm": 1})
    with pytest.raises(ReservationClosed):
        ledger.commit(rid, {"rpm": 1})


def test_commit_reports_overspend():
    ledger = Ledger()
    ledger.register_quota("q", {"tpm": 100})
    rid = ledger.reserve("q", {"tpm": 80})
    overage = ledger.commit(rid, {"tpm": 150})
    assert overage == {"tpm": -50.0}
    assert ledger.snapshot("q") == {"tpm": -50.0}


def test_unknown_quota_and_reservation():
    ledger = Ledger()
    with pytest.raises(UnknownQuota):
        ledger.reserve("nope", {"rpm": 1})
    with pytest.raises(UnknownReservation):
        ledger.release("missing")


def test_reset_at_is_honored():
    clock = Clock(0.0)
    ledger = Ledger(clock=clock)
    ledger.register_quota("q", {"rpm": 2}, periods={"rpm": 60.0}, reset_at={"rpm": 60.0})

    ledger.reserve("q", {"rpm": 2})
    assert ledger.snapshot("q") == {"rpm": 0}
    with pytest.raises(QuotaExceeded):
        ledger.reserve("q", {"rpm": 1})

    clock.advance(61.0)
    assert ledger.snapshot("q") == {"rpm": 2}
    rid = ledger.reserve("q", {"rpm": 1})
    assert rid
    assert ledger.snapshot("q") == {"rpm": 1}


def test_headroom_fraction_and_has_headroom():
    ledger = Ledger()
    ledger.register_quota("q", {"rpm": 10, "tpm": 1000})
    assert ledger.headroom_fraction("q") == 1.0
    assert ledger.has_headroom("q", {"tpm": 500})
    ledger.reserve("q", {"tpm": 900})
    assert ledger.headroom_fraction("q") == pytest.approx(0.1)
    assert not ledger.has_headroom("q", {"tpm": 200})


def test_ttl_auto_releases_expired_reservations():
    clock = Clock(0.0)
    ledger = Ledger(clock=clock)
    ledger.register_quota("q", {"rpm": 5})
    ledger.reserve("q", {"rpm": 2}, ttl=10.0)
    assert ledger.snapshot("q") == {"rpm": 3}

    clock.advance(11.0)
    # Snapshot sweeps the expired reservation, mirroring the Redis TTL.
    assert ledger.snapshot("q") == {"rpm": 5}


def test_concurrent_reservations_never_overrun():
    ledger = Ledger()
    ledger.register_quota("q", {"rpm": 10})

    successes = []
    failures = []
    barrier = threading.Barrier(32)

    def worker():
        barrier.wait()
        try:
            ledger.reserve("q", {"rpm": 1})
            successes.append(1)
        except QuotaExceeded:
            failures.append(1)

    threads = [threading.Thread(target=worker) for _ in range(32)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(successes) == 10
    assert len(failures) == 22
    assert ledger.snapshot("q") == {"rpm": 0}
