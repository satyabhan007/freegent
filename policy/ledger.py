"""Thread-safe in-memory quota ledger.

Models the six independent quota dimensions from plan.md section 8:

    rpm, tpm, rpd, tpd, cloud_credits, neurons

A reservation atomically checks and decrements *all* dimensions for a quota id
under a single lock, so concurrent callers can never overrun a locally tracked
limit.  ``commit`` reconciles the reservation against actual usage and
``release`` returns the whole reservation.  ``reset_at`` is honored on every
operation (lazy rolling), and reservations may carry a TTL that auto-releases
them like the Redis implementation described in ``REDIS.md``.

The production ledger is PostgreSQL + Redis; this module is the reference
implementation used by the policy tests and can back a single-process gateway.
"""

from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Mapping

__all__ = [
    "DIMENSIONS",
    "DEFAULT_PERIODS",
    "Ledger",
    "Reservation",
    "QuotaError",
    "QuotaExceeded",
    "UnknownQuota",
    "UnknownReservation",
    "ReservationClosed",
]

DIMENSIONS = ("rpm", "tpm", "rpd", "tpd", "cloud_credits", "neurons")

# rpm/tpm reset each minute, rpd/tpd each day; credits/neurons only reset when
# an explicit reset_at is supplied (monthly billing or manual top-up).
DEFAULT_PERIODS: dict[str, float | None] = {
    "rpm": 60.0,
    "tpm": 60.0,
    "rpd": 86_400.0,
    "tpd": 86_400.0,
    "cloud_credits": None,
    "neurons": None,
}


class QuotaError(Exception):
    """Base class for ledger errors."""


class UnknownQuota(QuotaError):
    pass


class UnknownReservation(QuotaError):
    pass


class ReservationClosed(QuotaError):
    pass


class QuotaExceeded(QuotaError):
    def __init__(self, quota_id: str, dimension: str, required: float, remaining: float):
        super().__init__(
            f"quota {quota_id!r} dimension {dimension!r}: "
            f"need {required}, remaining {remaining}"
        )
        self.quota_id = quota_id
        self.dimension = dimension
        self.required = required
        self.remaining = remaining


@dataclass
class _Dim:
    limit: float
    period: float | None
    reset_at: float | None
    remaining: float


@dataclass
class Reservation:
    id: str
    quota_id: str
    reserved: dict[str, float]
    expires_at: float | None = None
    committed: bool = False
    released: bool = False
    actual: dict[str, float] | None = None

    @property
    def open(self) -> bool:
        return not self.committed and not self.released


class Ledger:
    """In-memory atomic quota ledger."""

    def __init__(self, clock: Callable[[], float] | None = None):
        self._lock = threading.RLock()
        self._clock = clock or time.time
        self._quotas: dict[str, dict[str, _Dim]] = {}
        self._reservations: dict[str, Reservation] = {}
        self._ids = itertools.count(1)

    # -- registration ----------------------------------------------------- #
    def register_quota(
        self,
        quota_id: str,
        limits: Mapping[str, float],
        *,
        periods: Mapping[str, float | None] | None = None,
        reset_at: Mapping[str, float] | float | None = None,
    ) -> None:
        """Create/replace a quota.  ``reset_at`` may be a per-dimension mapping
        or a single epoch applied to every dimension."""

        if not quota_id:
            raise ValueError("quota_id is required")
        now = self._clock()
        periods = periods or {}
        dims: dict[str, _Dim] = {}
        for dimension, limit in limits.items():
            if dimension not in DIMENSIONS:
                raise ValueError(f"unknown quota dimension: {dimension!r}")
            if limit < 0:
                raise ValueError("quota limits must be non-negative")
            period = periods.get(dimension, DEFAULT_PERIODS.get(dimension))
            if isinstance(reset_at, Mapping):
                dim_reset = reset_at.get(dimension)
            else:
                dim_reset = reset_at
            if dim_reset is None and period is not None:
                dim_reset = now + period
            dims[dimension] = _Dim(
                limit=float(limit), period=period, reset_at=dim_reset, remaining=float(limit)
            )
        with self._lock:
            self._quotas[quota_id] = dims

    # -- internals -------------------------------------------------------- #
    def _dims(self, quota_id: str) -> dict[str, _Dim]:
        try:
            return self._quotas[quota_id]
        except KeyError:
            raise UnknownQuota(f"unknown quota id: {quota_id!r}") from None

    @staticmethod
    def _roll(dims: Mapping[str, _Dim], now: float) -> None:
        for dim in dims.values():
            if dim.reset_at is None:
                continue
            if now < dim.reset_at:
                continue
            if dim.period is None:
                dim.remaining = dim.limit
                dim.reset_at = None
            else:
                while now >= dim.reset_at:
                    dim.remaining = dim.limit
                    dim.reset_at += dim.period

    def _sweep(self, now: float) -> None:
        for reservation in self._reservations.values():
            if (
                reservation.open
                and reservation.expires_at is not None
                and now >= reservation.expires_at
            ):
                self._release_locked(reservation)

    def _release_locked(self, reservation: Reservation) -> None:
        dims = self._dims(reservation.quota_id)
        for dimension, amount in reservation.reserved.items():
            dims[dimension].remaining += amount
        reservation.released = True

    # -- public API ------------------------------------------------------- #
    def reserve(
        self,
        quota_id: str,
        amount: Mapping[str, float],
        *,
        reservation_id: str | None = None,
        ttl: float | None = None,
    ) -> str:
        """Atomically reserve ``amount`` across all dimensions.

        Returns the reservation id.  Raises :class:`QuotaExceeded` if any
        dimension would go negative (nothing is decremented in that case).
        """

        cleaned: dict[str, float] = {}
        for dimension, quantity in amount.items():
            if dimension not in DIMENSIONS:
                raise ValueError(f"unknown quota dimension: {dimension!r}")
            if quantity < 0:
                raise ValueError("reservation amounts must be non-negative")
            if quantity:
                cleaned[dimension] = float(quantity)

        with self._lock:
            now = self._clock()
            self._sweep(now)
            dims = self._dims(quota_id)
            self._roll(dims, now)

            for dimension, quantity in cleaned.items():
                if dimension not in dims:
                    raise UnknownQuota(
                        f"quota {quota_id!r} has no dimension {dimension!r}"
                    )
                if dims[dimension].remaining < quantity:
                    raise QuotaExceeded(
                        quota_id, dimension, quantity, dims[dimension].remaining
                    )

            for dimension, quantity in cleaned.items():
                dims[dimension].remaining -= quantity

            rid = reservation_id or f"res-{quota_id}-{next(self._ids)}"
            if rid in self._reservations:
                raise ValueError(f"duplicate reservation id: {rid!r}")
            expires_at = now + ttl if ttl is not None else None
            self._reservations[rid] = Reservation(
                id=rid, quota_id=quota_id, reserved=cleaned, expires_at=expires_at
            )
            return rid

    def commit(
        self, reservation_id: str, actual: Mapping[str, float] | None = None
    ) -> dict[str, float]:
        """Reconcile a reservation with actual usage.

        Dimensions omitted from ``actual`` keep their reserved amount.  If actual
        usage exceeds the reservation the extra is deducted from remaining (which
        may go negative, i.e. a locally detected overspend); the returned dict
        reports any negative remainder.
        """

        with self._lock:
            now = self._clock()
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                raise UnknownReservation(f"unknown reservation: {reservation_id!r}")
            if not reservation.open:
                raise ReservationClosed(f"reservation already closed: {reservation_id!r}")
            actual = dict(actual or {})
            dims = self._dims(reservation.quota_id)
            self._roll(dims, now)

            for dimension in set(reservation.reserved) | set(actual):
                if dimension not in dims:
                    raise UnknownQuota(
                        f"quota {reservation.quota_id!r} has no dimension {dimension!r}"
                    )
                reserved = reservation.reserved.get(dimension, 0.0)
                used = actual.get(dimension, reserved)
                dims[dimension].remaining -= used - reserved

            reservation.actual = actual
            reservation.committed = True
            return {
                dimension: dim.remaining
                for dimension, dim in dims.items()
                if dim.remaining < 0
            }

    def release(self, reservation_id: str) -> None:
        with self._lock:
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                raise UnknownReservation(f"unknown reservation: {reservation_id!r}")
            if not reservation.open:
                raise ReservationClosed(f"reservation already closed: {reservation_id!r}")
            self._release_locked(reservation)

    # -- introspection ---------------------------------------------------- #
    def snapshot(self, quota_id: str) -> dict[str, float]:
        """Remaining amount per configured dimension (after honoring reset_at)."""

        with self._lock:
            now = self._clock()
            self._sweep(now)
            dims = self._dims(quota_id)
            self._roll(dims, now)
            return {dimension: dim.remaining for dimension, dim in dims.items()}

    def limits(self, quota_id: str) -> dict[str, float]:
        with self._lock:
            return {dimension: dim.limit for dimension, dim in self._dims(quota_id).items()}

    def headroom_fraction(self, quota_id: str) -> float:
        """Smallest remaining/limit ratio across dimensions, clamped to [0, 1]."""

        with self._lock:
            now = self._clock()
            self._sweep(now)
            dims = self._dims(quota_id)
            self._roll(dims, now)
            ratios = [
                (dim.remaining / dim.limit)
                for dim in dims.values()
                if dim.limit > 0
            ]
            if not ratios:
                return 1.0
            return max(0.0, min(1.0, min(ratios)))

    def has_headroom(
        self, quota_id: str, amount: Mapping[str, float] | None = None
    ) -> bool:
        """True when every dimension has positive headroom (and at least
        ``amount`` where specified)."""

        amount = amount or {}
        with self._lock:
            now = self._clock()
            self._sweep(now)
            dims = self._dims(quota_id)
            self._roll(dims, now)
            for dimension, dim in dims.items():
                need = amount.get(dimension, 0.0)
                if need > 0:
                    if dim.remaining < need:
                        return False
                elif dim.remaining <= 0:
                    return False
            return True

    def reservation(self, reservation_id: str) -> Reservation:
        with self._lock:
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                raise UnknownReservation(f"unknown reservation: {reservation_id!r}")
            return reservation
