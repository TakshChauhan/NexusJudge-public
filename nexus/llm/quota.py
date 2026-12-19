"""Request limits for a rate-limited API project (Gemini free tier): RPM, RPD and optionally TPM.

Limits apply per *project*, not per run (Google: "Rate limits are applied per project, not per API key"), so the
ledger is one file per provider and model, shared by every eval out dir: runs/quota/<provider>__<model>.jsonl.
Each request that is sent is one line, counted against the day it was sent on. Google resets RPD "at midnight
Pacific time", so days are Pacific dates.

The limiter is conservative: every attempt that was sent counts, including ones that failed or got a 429. A
cache hit never reaches it. When the day's requests (minus a reserve) are used up, or the API says the daily
quota is exhausted, it raises QuotaExhausted before anything else is sent; `evaluate` turns that into a clean
stop (completed runs stay in rows.jsonl) and `--resume` continues the next day.
"""

from __future__ import annotations

import json
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from nexus.judge import REPO

PACIFIC = ZoneInfo("America/Los_Angeles")
DEFAULT_LEDGER_DIR = REPO / "runs" / "quota"
WINDOW_S = 60.0


class QuotaExhausted(RuntimeError):
    """The project's daily request quota is used up: stop the eval now and --resume after it resets."""


def pacific_date(t: float) -> str:
    return datetime.fromtimestamp(t, PACIFIC).date().isoformat()


def next_reset(t: float) -> datetime:
    """The next midnight Pacific after t, as an aware datetime in the local timezone."""
    day = datetime.fromtimestamp(t, PACIFIC).date() + timedelta(days=1)
    return datetime(day.year, day.month, day.day, tzinfo=PACIFIC).astimezone()


class RateLimiter:
    def __init__(self, provider: str, model: str, *, rpm: int, rpd: int, tpm: int | None = None,
                 rpd_reserve: int = 5, ledger_dir: Path | str | None = None, clock=time.time, sleep=time.sleep):
        if rpm <= 0 or rpd <= 0 or (tpm is not None and tpm <= 0) or not 0 <= rpd_reserve < rpd:
            raise ValueError(f"bad limits: rpm={rpm} rpd={rpd} tpm={tpm} rpd_reserve={rpd_reserve}")
        self.provider, self.model = provider, model
        self.rpm, self.rpd, self.tpm, self.reserve = rpm, rpd, tpm, rpd_reserve
        self.clock, self.sleep = clock, sleep
        self.path = Path(ledger_dir or DEFAULT_LEDGER_DIR) / f"{provider}__{model}.jsonl"
        self.recent: deque[tuple[float, int]] = deque()  # (time, estimated input tokens) of the last minute

    # --- the ledger -------------------------------------------------------------------------------------
    def _lines(self) -> list[dict]:
        if not self.path.is_file():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]

    def _append(self, entry: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")

    def used_today(self) -> tuple[int, bool]:
        """(requests sent today, Pacific; whether the API already said today's quota is exhausted). Read from
        the ledger every time, so another process using the same project is counted too."""
        today = pacific_date(self.clock())
        sent = exhausted = 0
        for e in self._lines():
            if e["pacific_date"] == today:
                sent += e["kind"] == "request"
                exhausted += e["kind"] == "quota_exhausted"
        return sent, exhausted > 0

    def _stop_message(self, sent: int, why: str) -> str:
        reset = next_reset(self.clock())
        return (f"daily quota reached, resume tomorrow: {self.provider}/{self.model} {why} ({sent} requests "
                f"sent on Pacific day {pacific_date(self.clock())}; RPD {self.rpd}, reserve {self.reserve}). "
                f"The quota resets at midnight Pacific = {reset:%Y-%m-%d %H:%M %Z}; then rerun the same command "
                f"with --resume.")

    # --- per request ------------------------------------------------------------------------------------
    def acquire(self, est_tokens: int) -> None:
        """Block until one more request fits RPM (and TPM); raise QuotaExhausted if the day's quota is used."""
        sent, exhausted = self.used_today()
        if exhausted:
            raise QuotaExhausted(self._stop_message(sent, "the API reported the daily quota exhausted"))
        if sent >= self.rpd - self.reserve:
            raise QuotaExhausted(self._stop_message(sent, "hit the daily request limit"))
        if self.tpm is not None and est_tokens > self.tpm:
            raise RuntimeError(f"one request (~{est_tokens} input tokens, estimated) exceeds TPM {self.tpm}; "
                               "it can never be sent within the per-minute token limit")
        while True:
            now = self.clock()
            while self.recent and now - self.recent[0][0] >= WINDOW_S:
                self.recent.popleft()
            fits_rpm = len(self.recent) < self.rpm
            fits_tpm = self.tpm is None or sum(t for _, t in self.recent) + est_tokens <= self.tpm
            if fits_rpm and fits_tpm:
                self.recent.append((now, est_tokens))
                return
            self.sleep(max(0.05, WINDOW_S - (now - self.recent[0][0])))

    def record(self, *, status: int | None, request_key: str = "", usage: dict | None = None,
               note: str = "") -> None:
        """One line per request that was sent (status None: no HTTP status, e.g. a timeout)."""
        t = self.clock()
        self._append({"kind": "request", "time": round(t, 3), "pacific_date": pacific_date(t),
                      "model": self.model, "status": status, "request_key": request_key,
                      "usage": usage or {}, "note": note})

    def mark_exhausted(self, detail: str) -> None:
        """The API said the daily quota is used up: remember it, so nothing else is sent today."""
        t = self.clock()
        self._append({"kind": "quota_exhausted", "time": round(t, 3), "pacific_date": pacific_date(t),
                      "model": self.model, "detail": detail[:500]})
        sent, _ = self.used_today()
        raise QuotaExhausted(self._stop_message(sent, f"got a daily-quota 429 ({detail[:200]})"))
