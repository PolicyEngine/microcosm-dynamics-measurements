"""Observe the pinned AIME calls on this comparison thread."""

import sys
from contextlib import contextmanager
from dataclasses import replace
from datetime import date

import wage


@contextmanager
def rankings():
    # statutory_aime.py:356–364 and recompute.py:524–553 return scalars.
    # Read both the history and the selected values at the actual return.
    calls = []

    def observe(frame, event, result):
        if event != "return" or result is None:
            return
        name = frame.f_code.co_name
        if name not in ("aime_with_computation_years", "_aime_from_prefix"):
            return
        local = frame.f_locals
        values = local.get("indexed")
        if values is None:
            return
        exact = name == "_aime_from_prefix"
        history = dict(zip(local["prefix"], values, strict=True)) if exact else dict(values)
        calls.append((exact, history, list(local["top"]), result))

    previous = sys.getprofile()
    sys.setprofile(observe)
    try:
        yield calls
    finally:
        sys.setprofile(previous)


def check_rankings(person, family, calls, observed):
    # The sequence ranks its exact prefix as well as a binary64 reference.
    # Both include zero years back to 1951. The standalone AIME does not.
    expected = [(person.benefit, False, False)]
    if family == "recompute":
        expected.append((person.claim, False, True))
        for year in range(person.claim.year + 1, person.benefit.year + 1):
            expected.extend((date(year, 1, 1), exact, True) for exact in (False, True))
    if len(calls) != len(expected):
        raise ValueError("Missing engine indexed history or ranking")
    for (day, exact, padded), (kind, history, selected, average) in zip(
        expected, calls, strict=True
    ):
        p = replace(person, benefit=day)
        values, divisor, aime = wage.indexed(p, unrounded=True, exact=exact)
        if padded:
            values = {y: values.get(y, 0) for y in range(1951, day.year)}
        count = divisor // 12
        top = sorted(values.values(), reverse=True)[:count]
        if not exact:
            top.extend([0] * (count - len(top)))
        if observed is not None and not exact:
            observed[day] = history, average
        if kind != exact or values != history or selected != top or average != aime:
            raise ValueError(f"Engine indexed history, ranking or AIME at {day}")
