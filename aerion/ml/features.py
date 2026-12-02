"""The feature recipe: what the model is shown about one diagnostic record.

One row in, one row out, and nothing is learned here, so a record gets the same treatment in training, in
validation and in the running app.

The rig runs every diagnostic test with its own reference settings, and those settings scale the raw readings: the
same actuator takes longer on a test with a longer commanded time or a heavier load, and leaks more against a
larger calibration flow. So the two key readings are divided by their settings before the model sees them:

    t_norm     actuation time / (reference time x load ratio)
    leak_norm  internal leakage / reference leakage flow

Left out on purpose:
  - Aircraft, actuator, record ID and date. A model that learned them could not be used on another aircraft.
  - Actuator age. A unit's age says how long it has flown, not how fast it wears, and the age profile of a fleet
    shifts as part-worn units are replaced by new ones, so a pattern learned on one fleet would not carry over.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .. import schema

TARGET = schema.ANSWER_COLUMN
GROUP = "Aircraft_ID"

LINEAR = ["log_t_norm", "leak_norm", "sqrt_leak_norm", "pv", "p", "ft", "amb", "fh", "fc", "h_per_cycle",
          "dss", "load", "rt", "rleak", "gB", "gC"]
SIGNALS = ["log_t_norm", "sqrt_leak_norm", "pv", "ft", "amb", "fh", "p"]   # get squares and pairwise products
MEASURED = ["log_t_norm", "leak_norm", "pv", "ft", "amb", "p"]            # can be missing: flagged for the model
TREE = ["t_norm", "leak_norm", "pv", "p", "ft", "amb", "dtemp", "fh", "fc", "h_per_cycle", "dss", "load",
        "rt", "rleak", "gB", "gC"]
RISING = {"t_norm", "leak_norm", "pv"}  # physically, more of these can only mean more wear


def build(df: pd.DataFrame) -> pd.DataFrame:
    """The model's inputs for cleaned records (the frame that schema.check returns)."""
    f = pd.DataFrame(index=df.index)
    f["t_norm"] = df["Actuation_Time_Seconds"] / (df["Reference_Actuation_Time_Seconds"] * df["Diagnostic_Load_Ratio"])
    f["leak_norm"] = df["Internal_Leakage_Rate_mL_Min"] / df["Reference_Leakage_Flow_mL_Min"]
    f["log_t_norm"] = np.log(f["t_norm"])
    f["sqrt_leak_norm"] = np.sqrt(f["leak_norm"])
    f["pv"] = df["Pressure_Variation_PSI"]
    f["p"] = df["Hydraulic_Pressure_PSI"]
    f["ft"] = df["Hydraulic_Fluid_Temperature_C"]
    f["amb"] = df["Ambient_Temperature_C"]
    f["dtemp"] = f["ft"] - f["amb"]
    f["fh"] = df["Flight_Hours_Last_7_Days"]
    f["fc"] = df["Flight_Cycles_Last_7_Days"]
    f["h_per_cycle"] = f["fh"] / f["fc"].clip(lower=1)
    f["dss"] = df["Days_Since_Last_Service"]
    f["load"] = df["Diagnostic_Load_Ratio"]
    f["rt"] = df["Reference_Actuation_Time_Seconds"]
    f["rleak"] = df["Reference_Leakage_Flow_mL_Min"]
    f["gB"] = (df["Hydraulic_Fluid_Grade"] == "FG-B").astype(float)
    f["gC"] = (df["Hydraulic_Fluid_Grade"] == "FG-C").astype(float)
    return f.astype(float)


def labels(df: pd.DataFrame) -> np.ndarray:
    """1 where the record's answer is Yes: the unit failed within 30 days of this test."""
    return df[TARGET].eq("Yes").to_numpy(int)
