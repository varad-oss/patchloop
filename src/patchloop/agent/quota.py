"""Client-side limits for free API tiers: space requests, stop cleanly when the day's quota is used up.

A used-up daily quota is not a task failure. QuotaExhausted is not a RetryableModelError or FatalModelError, so
the loop does not catch it: it reaches the runner, which discards the unfinished episode (no record is written,
so a rerun starts it again) and stops the run, to continue after the quota resets.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .models import ModelTurn, RetryableModelError, ToolSpec

# Gemini's free-tier daily quotas reset at midnight Pacific time; its 429 names the quota, e.g.
# "GenerateRequestsPerDayPerProjectPerModel-FreeTier".
RESET_TZ = ZoneInfo("America/Los_Angeles")
DAILY_MARKERS = ("PerDay", "per day", "daily")


class QuotaExhausted(Exception):
    """The provider's daily quota is used up. The episode is discarded and rerun after the reset."""


def quota_day(now: float) -> str:
    return datetime.fromtimestamp(now, RESET_TZ).date().isoformat()


class LimitedAdapter:
    """Wraps a model adapter. At most `rpm` requests a minute; at most `rpd` a day (0: no client cap, the
    provider's 429 decides), counted in `state_path` across processes of one job; a daily-quota 429 becomes
    QuotaExhausted. Other 429s stay retryable, so the loop's backoff handles per-minute limits."""

    def __init__(self, inner, rpm: float, rpd: int, state_path: Path, clock=time.time, sleep=time.sleep):
        self.inner, self.rpm, self.rpd, self.state_path = inner, rpm, rpd, Path(state_path)
        self.clock, self.sleep = clock, sleep
        self.model = inner.model

    def _state(self) -> dict:
        day = quota_day(self.clock())
        state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        if state.get("day") != day:
            state = {"day": day, "requests": 0, "last": 0.0}
        return state

    def complete(self, system: str, messages: list[dict], tools: list[ToolSpec]) -> ModelTurn:
        state = self._state()
        if self.rpd and state["requests"] >= self.rpd:
            raise QuotaExhausted(f"client-side cap of {self.rpd} requests reached for {state['day']} (Pacific)")
        if self.rpm:
            wait = state["last"] + 60.0 / self.rpm - self.clock()
            if wait > 0:
                self.sleep(wait)
        state["requests"] += 1
        state["last"] = self.clock()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(state))
        try:
            return self.inner.complete(system, messages, tools)
        except RetryableModelError as e:
            if any(m in str(e) for m in DAILY_MARKERS):
                raise QuotaExhausted(f"daily quota used up: {str(e)[:2000]}") from e  # the body names the limit
            raise
