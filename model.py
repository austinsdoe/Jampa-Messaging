"""Executable acceptance model for isolated policy and cost tests only."""

from decimal import Decimal
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class Request:
    account: str
    key: str
    number: str
    connector: str
    parts: int = 1


class Ledger:
    def __init__(self):
        self.billed = {}
        self.quotes = {}
        self.packets = []

    def submit(self, req, link, permitted, rate):
        if (
            (req.account, req.number) not in permitted
            or req.connector != link
            or req.parts < 1
        ):
            return "blocked"
        k = (req.account, req.key)
        if k in self.quotes:
            return "duplicate" if self.quotes[k][0] == req else "conflict"
        self.quotes[k] = (req, Decimal(rate) * req.parts)
        self.packets.append(k)
        return "queued"

    def settle(self, account, key, event):
        k = (account, key)
        if event == "accepted":
            self.billed.setdefault(k, self.quotes[k][1])


class Receipts:
    """No guesswork across namespaces; hold incomplete and ambiguous records."""

    def __init__(self):
        self.owners = defaultdict(set)
        self.parts = defaultdict(dict)
        self.pending = defaultdict(list)
        self.conflicts = set()

    def link(self, account, carrier, mid, job, count):
        k = (account, carrier, mid)
        self.owners[k].add((job, count))
        if len(self.owners[k]) != 1:
            self.conflicts.add(k)
        else:
            for part, outcome in self.pending.pop(k, []):
                self.receive(*k, part, outcome)

    def receive(self, account, carrier, mid, part, outcome):
        k = (account, carrier, mid)
        if not self.owners[k]:
            self.pending[k].append((part, outcome))
            return
        if len(self.owners[k]) != 1:
            return
        job, count = next(iter(self.owners[k]))
        if not 1 <= part <= count or self.parts[k].get(part, outcome) != outcome:
            self.conflicts.add(k)
            return
        self.parts[k][part] = outcome

    def result(self, account, carrier, mid):
        k = (account, carrier, mid)
        if k in self.conflicts:
            return "review"
        if not self.owners[k]:
            return "unknown"
        _, n = next(iter(self.owners[k]))
        if len(self.parts[k]) != n:
            return "incomplete"
        return (
            "delivered"
            if all(x == "DELIVRD" for x in self.parts[k].values())
            else "failed"
        )


def duration(messages, parts, tps):
    if min(messages, parts, tps) <= 0:
        raise ValueError("positive arguments required")
    return Fraction(messages * parts, tps)


def break_even(overhead, savings):
    if Decimal(savings) <= 0:
        return None
    return (Decimal(overhead) / Decimal(savings)).to_integral_value(
        rounding="ROUND_CEILING"
    )
