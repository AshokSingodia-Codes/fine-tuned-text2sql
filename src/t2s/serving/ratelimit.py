"""Token bucket rate limiting middleware for FastAPI."""

import time
from datetime import datetime, timezone
from typing import Dict

from fastapi import HTTPException, status


class RateLimiter:
    def __init__(self, requests_per_minute: int = 60) -> None:
        self.capacity = requests_per_minute
        self.refill_rate = requests_per_minute / 60.0  # tokens per second
        self.tokens: Dict[str, float] = {}
        self.last_update: Dict[str, float] = {}

    def check_rate_limit(self, client_id: str) -> None:
        now = time.time()
        if client_id not in self.tokens:
            self.tokens[client_id] = self.capacity
            self.last_update[client_id] = now

        elapsed = now - self.last_update[client_id]
        self.tokens[client_id] = min(
            self.capacity, self.tokens[client_id] + elapsed * self.refill_rate
        )
        self.last_update[client_id] = now

        if self.tokens[client_id] < 1.0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please wait before making more requests.",
            )

        self.tokens[client_id] -= 1.0


class DailyQuotaTracker:
    """Per-key daily query quota tracker (resets at UTC midnight)."""

    def __init__(self, daily_limit: int = 1000) -> None:
        self.daily_limit = max(1, int(daily_limit))
        self.counts: Dict[str, tuple[str, int]] = {}

    def check_and_increment(self, client_id: str) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        prev_day, prev_cnt = self.counts.get(client_id, (today, 0))
        cnt = prev_cnt if prev_day == today else 0
        if cnt >= self.daily_limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Daily query quota exceeded ({self.daily_limit}/day).",
            )
        self.counts[client_id] = (today, cnt + 1)


default_rate_limiter = RateLimiter(requests_per_minute=60)
default_daily_quota = DailyQuotaTracker(daily_limit=1000)
