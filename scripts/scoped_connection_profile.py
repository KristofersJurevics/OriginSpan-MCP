"""Single-threaded, data-free timing collector for the disposable benchmark.

Captures no parameters, credentials, SQL strings or query contents. Pool checkout
is observed *after* pre-ping; checkin is observed after reset. Wall residual
includes Python, row decoding, scheduling and event observer overhead.
"""
from __future__ import annotations

import time


class ScopedConnectionProfile:
    phases = ("binding", "binding_timeout", "job", "scope", "timeout", "rank", "other")

    def __init__(self, clock=time.perf_counter_ns):
        self.clock = clock
        self.current = None
        self.samples = []

    @staticmethod
    def _phase(statement):
        prefix = statement.lstrip().lower()
        for start, phase in (
            ("select pg_catalog.current_schema()", "binding"),
            ("with binding as materialized ", "binding_timeout"),
            ("select payload,state from ", "job"),
            ("select dimensions,profile_digest from ", "scope"),
            ("select pg_catalog.set_config(", "timeout"),
            ("with scoped as materialized ", "rank"),
        ):
            if prefix.startswith(start):
                return phase
        return "other"

    def begin(self):
        if self.current is not None:
            raise ValueError("Profiler requires one active query at a time")
        self.current = {"start": self.clock(), "checkout": None, "checkin": None,
                        "cursor": None, "phases": {p: 0 for p in self.phases},
                        "calls": {p: 0 for p in self.phases}}

    def checkout(self, *_):
        if self.current is not None:
            if self.current["checkout"] is not None:
                raise ValueError("Expected exactly one pool checkout per query")
            self.current["checkout"] = self.clock()

    def checkin(self, *_):
        if self.current is not None:
            if self.current["checkin"] is not None:
                raise ValueError("Expected exactly one pool checkin per query")
            self.current["checkin"] = self.clock()

    def before_cursor(self, conn, cursor, statement, parameters, context, executemany):
        if self.current is not None:
            if self.current["cursor"] is not None:
                raise ValueError("Overlapping cursor calls are not supported")
            self.current["cursor"] = (self._phase(statement), self.clock())

    def after_cursor(self, conn, cursor, statement, parameters, context, executemany):
        if self.current is not None:
            phase, start = self.current["cursor"]
            self.current["phases"][phase] += self.clock() - start
            self.current["calls"][phase] += 1
            self.current["cursor"] = None

    def finish(self):
        end = self.clock()
        current, self.current = self.current, None
        if current is None or current["checkout"] is None or current["checkin"] is None or current["cursor"] is not None:
            raise ValueError("Incomplete pool/cursor timing receipt")
        start, checkout, checkin = current["start"], current["checkout"], current["checkin"]
        if not start <= checkout <= checkin <= end:
            raise ValueError("Invalid pool event sequence")
        measured = sum(current["phases"].values())
        if measured > checkin - checkout:
            raise ValueError("Cursor timings exceeded connection residence")
        timings = {
            "start_to_checkout": (checkout - start) / 1e6,
            "connection_residence": (checkin - checkout) / 1e6,
            "checkin_to_return": (end - checkin) / 1e6,
            "connection_residual": (checkin - checkout - measured) / 1e6,
            **{f"cursor_{p}": ns / 1e6 for p, ns in current["phases"].items()},
        }
        self.samples.append((timings, current["calls"]))
        return timings

    def report(self, quantiles):
        if not self.samples or self.current is not None:
            raise ValueError("No completed timing receipts")
        return {
            "phase_ms": {name: quantiles([s[0][name] for s in self.samples])
                         for name in self.samples[0][0]},
            "cursor_call_counts": {p: sorted({s[1][p] for s in self.samples}) for p in self.phases},
        }
