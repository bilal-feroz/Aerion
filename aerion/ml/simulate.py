#!/usr/bin/env python
"""A synthetic fleet: how a nose landing gear retraction actuator wears out, and what its weekly diagnostic test shows.

  python -m aerion.ml.simulate        writes data/fleet_history.csv, data/review_queue.csv, data/review_answers.csv

Aerion has no access to an operator's maintenance records, so the data it is trained and demonstrated on is
generated here, from a small physical story rather than from random numbers:

  wear       Every actuator carries a hidden wear level from 0 (new) to 1 (fails). Each week of flying adds to it:
             more flight cycles, a hotter climate and a harsher fluid grade wear it faster, and every unit has its
             own pace. Wear is never written to the files. Only the readings below are.
  readings   A weekly diagnostic test measures how long the actuator takes to move, how much fluid leaks past its
             seals and how much the pressure fluctuates. All three rise with wear, slowly at first and fast near
             the end, and each unit shows its wear a little differently. The rig runs every test with its own
             reference settings (commanded time, load, calibration flow), and those scale the raw readings.
  failure    When wear reaches 1 the actuator fails in service, between two tests, and a new unit is fitted.
  the label  A record is a Yes when the unit on it failed within the 30 days after that test.
  blanks     About 4% of each sensor reading is blank, and now and then a test is aborted and both key readings are.

Two files come out of the same process:

  fleet_history.csv   120 aircraft, one test a week for two years, with the answer on every row. The model is
                      trained and validated on it.
  review_queue.csv    2,000 other aircraft, one test each, no answers: the file a planner would bring in. Their
                      answers are kept apart in review_answers.csv and are used only to report how the model did.

The two fleets differ on purpose, the way a model's training data and its daily work differ. Every aircraft in
the history starts on a unit that was already part-worn when its records begin. The review fleet has been
flying for longer, so most of its aircraft are on a replacement that was fitted new, and it mixes the fluid
grades more evenly.

Everything is drawn from one seed, so the files can be rebuilt exactly. The numbers are invented: they are not
measurements, limits or guidance for any real aircraft.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .. import schema
from ..config import DATA

SEED = 787
HORIZON_DAYS = 30                          # a record is a Yes when the unit fails within this many days of the test
SETTLE_WEEKS = 5                           # weeks simulated past the last test, so that its answer is known
HISTORY_AIRCRAFT, HISTORY_WEEKS = 120, 104
HISTORY_LAST_TEST = date(2026, 10, 26)     # a Monday; every answer up to here is settled by the end of November
HISTORY_GRADES = (0.50, 0.30, 0.20)        # share of the history fleet on each fluid grade
REVIEW_RECORDS = 2000
REVIEW_LAST_TEST = date(2026, 11, 30)      # the review file holds each aircraft's latest test, from the four weeks up to here
REVIEW_GRADES = (0.36, 0.34, 0.30)

# ---- how the simulated world behaves. These decide how hard the prediction problem is: the more units differ
# from one another in ways a single test cannot show, the less any model can tell four weeks from six.
LIFE_WEEKS = 50                            # median life of a unit, in weeks of ordinary flying
LIFE_SPREAD = 0.28                         # how much units differ in their pace of wear (log scale)
WEEK_SPREAD = 0.20                         # how much one week's wear differs from the next (log scale)
SHOWS_SPREAD = {"time": 0.14, "leak": 0.45, "pressure": 0.32}     # how differently units show the same wear in each reading
TIME_CURVE, LEAK_CURVE, PRESSURE_CURVE = 2.8, 3.0, 2.0           # readings rise as wear to this power: slowly, then fast
TEST_NOISE = {"time": 0.035, "leak": 0.10, "pressure": 6.0}       # repeatability of the rig on each reading
GRADE_WEAR = {"FG-A": 1.00, "FG-B": 0.92, "FG-C": 1.10}      # how hard each fluid grade is on the seals
BLANK_RATE = 0.04                          # chance that any one sensor reading is missing from a test
ABORT_RATE = 0.004                         # chance that a test is aborted, leaving both key readings blank
SENSORS = ["Ambient_Temperature_C", "Hydraulic_Pressure_PSI", "Pressure_Variation_PSI", "Hydraulic_Fluid_Temperature_C",
           "Internal_Leakage_Rate_mL_Min", "Actuation_Time_Seconds"]
WHOLE = ["Flight_Cycles_Last_7_Days", "Actuator_Age_Hours", "Days_Since_Last_Service", "Hydraulic_Pressure_PSI"]
COLUMNS = [*schema.ID_COLUMNS, *schema.REQUIRED, schema.ANSWER_COLUMN]


@dataclass
class Aircraft:
    name: str
    grade: str
    weekly_hours: float      # flight hours in an ordinary week
    leg_hours: float         # length of a typical flight: a long-haul aircraft makes fewer cycles for the same hours
    home_temp: float         # yearly mean at the home base, in °C
    season: float            # half the difference between summer and winter
    south: bool              # southern hemisphere: the seasons are the other way round
    service_every: int       # days between services


@dataclass
class Unit:
    serial: str
    wear: float              # hidden: 0 is new, 1 fails
    pace: float              # wear added by one week of ordinary flying
    shows_time: float        # how strongly this unit's wear shows in each reading; 1 is typical
    shows_leak: float
    shows_pressure: float
    new_leak: float          # what this unit leaks when new, as a share of the reference flow
    age_hours: float = 0.0


def new_aircraft(rng, name: str, grades) -> Aircraft:
    return Aircraft(name=name, grade=str(rng.choice(schema.GRADES, p=grades)), weekly_hours=float(np.clip(rng.normal(98, 12), 60, 125)),
                    leg_hours=float(rng.uniform(4.5, 9.5)), home_temp=float(rng.uniform(12, 33)), season=float(rng.uniform(2, 11)),
                    south=bool(rng.random() < 0.25), service_every=int(rng.integers(120, 241)))


def new_unit(rng, serial: str, wear: float | None = None) -> Unit:
    life_weeks = rng.lognormal(np.log(LIFE_WEEKS), LIFE_SPREAD)
    return Unit(serial=serial, wear=float(rng.uniform(0.0, 0.03)) if wear is None else wear, pace=1 / life_weeks,
                shows_time=float(rng.lognormal(0, SHOWS_SPREAD["time"])), shows_leak=float(rng.lognormal(0, SHOWS_SPREAD["leak"])),
                shows_pressure=float(rng.lognormal(0, SHOWS_SPREAD["pressure"])), new_leak=float(0.045 * rng.lognormal(0, 0.2)))


def temperature(rng, plane: Aircraft, day: date) -> float:
    swing = np.sin(2 * np.pi * (day.timetuple().tm_yday - 110) / 365.25) * (-1 if plane.south else 1)
    return float(plane.home_temp + plane.season * swing + rng.normal(0, 3))


def diagnostic_test(rng, plane: Aircraft, unit: Unit, day: date, hours: float, cycles: int, ambient: float, since_service: int) -> dict:
    """What the rig records on one test. The unit's wear decides the three readings; the rig's settings scale them."""
    w = unit.wear
    fluid = 38 + 0.45 * ambient + 0.07 * hours + 5 * w + rng.normal(0, 3.5)
    ref_time, load, ref_flow = rng.uniform(4.5, 8.0), rng.uniform(0.87, 1.15), rng.uniform(38, 66)
    # Cold fluid is thicker, so the actuator moves a little slower and leaks a little less.
    slow = 0.58 * (1 + 0.55 * unit.shows_time * w ** TIME_CURVE) * (1 + 0.0015 * (58 - fluid)) * rng.lognormal(0, TEST_NOISE["time"])
    leak = ((unit.new_leak + 0.45 * unit.shows_leak * w ** LEAK_CURVE) * (1 + 0.004 * (fluid - 58)) * rng.lognormal(0, TEST_NOISE["leak"])
            + rng.normal(0, 0.006))
    ripple = 51 + 25 * unit.shows_pressure * w ** PRESSURE_CURVE + 0.01 * since_service + rng.normal(0, TEST_NOISE["pressure"])
    return {
        "Aircraft_ID": plane.name, "Actuator_ID": unit.serial, "Observation_Date": day.isoformat(), "Hydraulic_Fluid_Grade": plane.grade,
        "Flight_Hours_Last_7_Days": round(hours, 1), "Flight_Cycles_Last_7_Days": cycles, "Actuator_Age_Hours": round(unit.age_hours),
        "Days_Since_Last_Service": since_service, "Ambient_Temperature_C": round(ambient, 1),
        "Hydraulic_Pressure_PSI": round(4995 - 45 * w ** 2 + rng.normal(0, 65)), "Pressure_Variation_PSI": round(ripple, 1),
        "Hydraulic_Fluid_Temperature_C": round(fluid, 1), "Internal_Leakage_Rate_mL_Min": round(max(leak, 0.002) * ref_flow, 2),
        "Actuation_Time_Seconds": round(slow * ref_time * load, 2), "Reference_Leakage_Flow_mL_Min": round(ref_flow, 1),
        "Reference_Actuation_Time_Seconds": round(ref_time, 2), "Diagnostic_Load_Ratio": round(load, 3),
    }


def fly(rng, plane: Aircraft, weeks: int, last_test: date, serial) -> list:
    """One aircraft's weekly tests, oldest first. `serial(n)` names the n-th unit fitted to it.

    Each row also carries `days_left`: how many days after that test the unit on it failed, or None if it was still
    working when the simulation stopped. That is the hidden truth the label is made from; it is never written out."""
    unit, fitted = new_unit(rng, serial(1), wear=float(rng.uniform(0.10, 0.85))), 1
    unit.age_hours = unit.wear / unit.pace * plane.weekly_hours * rng.uniform(0.85, 1.15)      # it has been flying for a while already
    since_service = int(rng.integers(0, plane.service_every))
    first = last_test - timedelta(weeks=weeks - 1)
    rows, on_this_unit = [], []
    for week in range(weeks + SETTLE_WEEKS):
        day = first + timedelta(weeks=week)
        # ---- the seven days of flying before this test
        quiet = rng.uniform(0.1, 0.6) if rng.random() < 0.04 else 1.0             # now and then an aircraft spends most of a week on the ground
        hours = float(np.clip(plane.weekly_hours * rng.lognormal(0, 0.10) * quiet, 0, 138))
        cycles = int(np.clip(round(hours / plane.leg_hours + rng.normal(0, 1.0)), 1, 38))
        ambient = float(np.clip(temperature(rng, plane, day), -15, 52))
        heat = float(np.clip(1 + 0.012 * (ambient - 25), 0.8, 1.3))
        step = unit.pace * (cycles / 16) ** 0.7 * heat * GRADE_WEAR[plane.grade] * rng.lognormal(0, WEEK_SPREAD)
        since_service += 7
        if since_service >= plane.service_every:
            since_service = int(rng.integers(0, 7))
        if unit.wear + step >= 1.0:
            # It failed in service part-way through the week. A new unit was fitted and flew the rest of it.
            share = (1.0 - unit.wear) / step
            failed_on = 7 * (week - 1) + 7 * share                               # in days after the first test
            for i in on_this_unit:
                rows[i]["days_left"] = failed_on - 7 * i
            fitted += 1
            unit, on_this_unit = new_unit(rng, serial(fitted)), []
            unit.wear += step * (1 - share) * rng.uniform(0.2, 0.6)               # a new unit wears far more slowly than the one it replaced
            unit.age_hours = hours * (1 - share)
            since_service = int(7 * (1 - share))
        else:
            unit.wear += step
            unit.age_hours += hours
        # ---- the test itself
        row = diagnostic_test(rng, plane, unit, day, hours, cycles, ambient, since_service)
        row["days_left"] = None
        on_this_unit.append(len(rows))
        rows.append(row)
    return rows[:weeks]


def finish(rng, rows: list) -> pd.DataFrame:
    """Rows to a table: the label from the hidden truth, every value inside its allowed range, and the blanks."""
    frame = pd.DataFrame(rows)
    left = pd.to_numeric(frame.pop("days_left"), errors="coerce")
    frame[schema.ANSWER_COLUMN] = np.where(left <= HORIZON_DAYS, "Yes", "No")
    for column, (_label, _unit, low, high) in schema.NUMERIC.items():
        frame[column] = frame[column].clip(low, high)
    aborted = rng.random(len(frame)) < ABORT_RATE
    for column in SENSORS:
        blank = rng.random(len(frame)) < BLANK_RATE
        if column in schema.TIME_PARTS + schema.LEAK_PARTS:
            blank |= aborted
        frame[column] = frame[column].astype(float).mask(blank)
    for column in WHOLE:
        frame[column] = frame[column].round().astype("Int64")                    # written as 5012, not 5012.0; a blank stays blank
    return frame


def history(seed: int = SEED) -> pd.DataFrame:
    rng = np.random.default_rng([seed, 1])
    rows = []
    for n in range(1, HISTORY_AIRCRAFT + 1):
        name = f"AER-{n:03d}"
        rows += fly(rng, new_aircraft(rng, name, HISTORY_GRADES), HISTORY_WEEKS, HISTORY_LAST_TEST, lambda k, name=name: f"{name}-U{k}")
    frame = finish(rng, rows)
    frame.insert(0, "Case_ID", [f"H-{i:05d}" for i in range(1, len(frame) + 1)])
    return frame[COLUMNS]


def review(seed: int = SEED) -> pd.DataFrame:
    """One record per aircraft: its latest test. The answer column is still on it here; `write` keeps it apart."""
    rng = np.random.default_rng([seed, 2])
    cases = rng.choice(np.arange(10000, 100000), REVIEW_RECORDS, replace=False)
    tails = rng.choice(np.arange(1000, 10000), REVIEW_RECORDS, replace=False)
    serials = rng.choice(np.arange(10000, 100000), REVIEW_RECORDS, replace=False) * 10
    rows = []
    for case, tail, base in zip(cases, tails, serials):
        weeks = int(rng.integers(60, 141))                                       # long enough that most are on a replacement by now
        last_test = REVIEW_LAST_TEST - timedelta(weeks=int(rng.integers(0, 4)))
        flown = fly(rng, new_aircraft(rng, f"AC-{tail}", REVIEW_GRADES), weeks, last_test, lambda k, base=base: f"SN-{base + k}")
        rows.append({"Case_ID": f"DX-{case}", **flown[-1]})
    return finish(rng, rows).sort_values("Case_ID").reset_index(drop=True)[COLUMNS]


def write(out_dir: Path = DATA, seed: int = SEED) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    fleet, queue = history(seed), review(seed)
    save = lambda frame, name: frame.to_csv(out_dir / name, index=False, lineterminator="\n")
    save(fleet, "fleet_history.csv")
    save(queue.drop(columns=[schema.ANSWER_COLUMN]), "review_queue.csv")
    save(queue[["Case_ID", schema.ANSWER_COLUMN]], "review_answers.csv")
    return {"history": fleet, "review": queue}


def describe(frame: pd.DataFrame, name: str) -> str:
    yes = frame[schema.ANSWER_COLUMN].eq("Yes")
    blank = frame[SENSORS].isna().any(axis=1)
    no_key = frame["Actuation_Time_Seconds"].isna() & frame["Internal_Leakage_Rate_mL_Min"].isna()
    return (f"  {name}: {len(frame):,} records, {frame['Aircraft_ID'].nunique():,} aircraft, {frame['Actuator_ID'].nunique():,} units, "
            f"{int(yes.sum()):,} Yes ({yes.mean():.1%}), {int(blank.sum()):,} with a blank reading, {int(no_key.sum())} without both key readings")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the synthetic fleet history and the review file.")
    parser.add_argument("--out", type=Path, default=DATA, help="folder to write the three CSV files into")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    made = write(args.out, args.seed)
    print(f"Written to {args.out}:")
    print(describe(made["history"], "fleet_history.csv"))
    print(describe(made["review"], "review_queue.csv "))


if __name__ == "__main__":
    main()
