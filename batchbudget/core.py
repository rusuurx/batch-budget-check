"""Parse a small, strict manifest and calculate exact planned cost bounds.

This is a planning guard, not a live billing monitor or provider-side cap.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from typing import Any

MAX_BYTES = 1_048_576
MAX_JOBS = 500
MAX_METERS = 16
MAX_COUNT = 10**12
MAX_ATTEMPTS = 100
RATE_UNITS = frozenset(10**n for n in range(10))
MONEY = re.compile(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,9})?\Z")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
CURRENCY = re.compile(r"[A-Z]{3}\Z")


class PlanError(ValueError):
    """Manifest contains an invalid or unsupported value."""


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise PlanError("duplicate JSON key")
        result[key] = value
    return result


def _constant(_: str) -> None:
    raise PlanError("non-finite JSON number")


def load_plan(path: Path) -> dict[str, Any]:
    """Read a bounded UTF-8 JSON file, refusing duplicate keys."""
    try:
        with path.open("rb") as file:
            raw = file.read(MAX_BYTES + 1)
    except OSError as exc:
        raise PlanError("unable to read manifest") from exc
    if len(raw) > MAX_BYTES:
        raise PlanError("manifest exceeds 1 MiB")
    try:
        data = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_constant
        )
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, PlanError):
            raise
        raise PlanError("invalid UTF-8 JSON manifest") from exc
    if not isinstance(data, dict):
        raise PlanError("manifest must be an object")
    return data


def _object(value: Any, where: str, required: set[str], optional: set[str]) -> dict:
    if not isinstance(value, dict):
        raise PlanError(f"{where}: expected an object")
    if not required <= value.keys():
        raise PlanError(f"{where}: missing required field")
    if value.keys() - required - optional:
        raise PlanError(f"{where}: unsupported field")
    return value


def _integer(value: Any, where: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise PlanError(f"{where}: expected integer from {minimum} to {maximum}")
    return value


def _money(value: Any, where: str) -> Fraction:
    if not isinstance(value, str) or not MONEY.fullmatch(value):
        raise PlanError(f"{where}: expected nonnegative decimal string (up to 12 whole and 9 fractional digits)")
    return Fraction(Decimal(value))


def _name(value: Any, where: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise PlanError(f"{where}: expected a 1-64 character identifier")
    return value


def _array(value: Any, where: str, maximum: int) -> list:
    if not isinstance(value, list) or not 1 <= len(value) <= maximum:
        raise PlanError(f"{where}: expected 1 to {maximum} entries")
    return value


def _decimal_text(value: Fraction) -> str:
    # All accepted rates and unit scales have terminating decimal expansions.
    # The bounded manifest cannot create more than 100 significant digits.
    with localcontext() as context:
        context.prec = 100
        number = Decimal(value.numerator) / Decimal(value.denominator)
    result = format(number, "f")
    if "." in result:
        result = result.rstrip("0").rstrip(".")
    return result or "0"


def evaluate(plan: dict[str, Any]) -> dict[str, Any]:
    """Return a deterministic, JSON-serializable estimate and pass/fail result.

    Each meter is a quantity per attempt. Every item is assumed to consume
    every meter for every allowed attempt (including the initial attempt).
    The reserve is added once to both planned and max estimates.
    """
    plan = _object(
        plan, "manifest", {"version", "currency", "budget", "jobs"}, {"reserve"}
    )
    if type(plan["version"]) is not int or plan["version"] != 1:
        raise PlanError("version: must be integer 1")
    currency = plan["currency"]
    if not isinstance(currency, str) or not CURRENCY.fullmatch(currency):
        raise PlanError("currency: use a three-letter uppercase currency code")
    budget = _money(plan["budget"], "budget")
    reserve = _money(plan.get("reserve", "0"), "reserve")
    job_list = _array(plan["jobs"], "jobs", MAX_JOBS)

    seen_jobs: set[str] = set()
    estimates = []
    planned_total = reserve
    max_total = reserve

    for index, raw_job in enumerate(job_list):
        where = f"jobs[{index}]"
        job = _object(raw_job, where, {"id", "items", "max_attempts", "meters"}, set())
        identifier = _name(job["id"], f"{where}.id")
        if identifier in seen_jobs:
            raise PlanError(f"{where}.id: duplicate job identifier")
        seen_jobs.add(identifier)
        items = _integer(job["items"], f"{where}.items", 1, MAX_COUNT)
        attempts = _integer(job["max_attempts"], f"{where}.max_attempts", 1, MAX_ATTEMPTS)
        meters = _array(job["meters"], f"{where}.meters", MAX_METERS)
        seen_meters: set[str] = set()
        per_attempt = Fraction(0)
        meter_estimates = []

        for meter_index, raw_meter in enumerate(meters):
            loc = f"{where}.meters[{meter_index}]"
            meter = _object(
                raw_meter, loc, {"id", "quantity", "rate", "rate_units"}, set()
            )
            name = _name(meter["id"], f"{loc}.id")
            if name in seen_meters:
                raise PlanError(f"{loc}.id: duplicate meter identifier in job")
            seen_meters.add(name)
            quantity = _integer(meter["quantity"], f"{loc}.quantity", 0, MAX_COUNT)
            rate = _money(meter["rate"], f"{loc}.rate")
            units = meter["rate_units"]
            if type(units) is not int or units not in RATE_UNITS:
                raise PlanError(f"{loc}.rate_units: expected a power of ten from 1 to 1000000000")
            meter_cost = rate * quantity / units
            per_attempt += meter_cost
            meter_estimates.append(
                {
                    "id": name,
                    "per_attempt": _decimal_text(meter_cost),
                    "planned": _decimal_text(meter_cost * items),
                    "max_estimate": _decimal_text(meter_cost * items * attempts),
                }
            )

        planned = per_attempt * items
        upper = planned * attempts
        planned_total += planned
        max_total += upper
        estimates.append(
            {
                "id": identifier,
                "items": items,
                "max_attempts": attempts,
                "per_attempt_per_item": _decimal_text(per_attempt),
                "planned": _decimal_text(planned),
                "max_estimate": _decimal_text(upper),
                "meters": meter_estimates,
            }
        )

    return {
        "version": 1,
        "currency": currency,
        "status": "pass" if max_total <= budget else "over_budget",
        "budget": _decimal_text(budget),
        "reserve": _decimal_text(reserve),
        "planned_total": _decimal_text(planned_total),
        "max_estimate": _decimal_text(max_total),
        "headroom": _decimal_text(budget - max_total),
        "jobs": estimates,
    }
