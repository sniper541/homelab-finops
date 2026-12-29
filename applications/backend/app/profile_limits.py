"""Bound work per active profile in each API process."""
from collections import OrderedDict
from math import ceil
from threading import Lock
from time import monotonic

from fastapi import HTTPException


class ProfileLimit:
    def __init__(self, burst: int, per_minute: int, max_profiles: int = 4096):
        self.burst = burst
        self.rate = per_minute / 60
        self.max_profiles = max_profiles
        self.buckets: OrderedDict[int, tuple[float, float]] = OrderedDict()
        self.lock = Lock()

    def check(self, profile_id: int) -> None:
        with self.lock:
            now = monotonic()
            idle_before = now - self.burst / self.rate
            while self.buckets and next(iter(self.buckets.values()))[0] <= idle_before:
                self.buckets.popitem(last=False)
            entry = self.buckets.pop(profile_id, None)
            if entry is None and len(self.buckets) == self.max_profiles:
                # Keep the existing budgets when the table is full.
                oldest = next(iter(self.buckets.values()))[0]
                raise HTTPException(503, "Request limit temporarily unavailable",
                                    headers={"Retry-After": str(max(1, ceil(oldest - idle_before)))})
            if entry is None:
                credit = self.burst
            else:
                last, previous = entry
                credit = min(self.burst, previous + (now - last) * self.rate)
            if credit >= 1:
                self.buckets[profile_id] = (now, credit - 1)
                return
            self.buckets[profile_id] = (now, credit)
            retry = ceil((1 - credit) / self.rate)
        raise HTTPException(429, "Too many requests", headers={"Retry-After": str(retry)})


profile_requests = ProfileLimit(burst=128, per_minute=120)
reports = ProfileLimit(burst=16, per_minute=24)
exports = ProfileLimit(burst=3, per_minute=6)
imports = ProfileLimit(burst=16, per_minute=8)
