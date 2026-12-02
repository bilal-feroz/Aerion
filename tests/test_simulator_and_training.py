"""The fleet simulator and the pieces of the training run: the data is what it claims to be, it can be rebuilt
exactly, and the checks that validate the model do what their names say."""
import io

import numpy as np
import pandas as pd
import pytest

from aerion import schema
from aerion.agent import tools
from aerion.config import ARTIFACTS, DATA
from aerion.ml import features, simulate, train, validation


@pytest.fixture
def small_world(monkeypatch):
    """A fleet small enough to simulate in a moment."""
    monkeypatch.setattr(simulate, "HISTORY_AIRCRAFT", 6)
    monkeypatch.setattr(simulate, "HISTORY_WEEKS", 80)
    monkeypatch.setattr(simulate, "REVIEW_RECORDS", 25)
    return simulate


def as_upload(frame: pd.DataFrame) -> pd.DataFrame:
    """A generated table as the app reads a file: every value as text, a blank for a missing reading."""
    return pd.read_csv(io.StringIO(frame.to_csv(index=False)), dtype=str, keep_default_na=False)


# ---------------------------------------------------------------------------- the simulator
def test_the_same_seed_gives_the_same_fleet_and_another_seed_a_different_one(small_world):
    first, again, other = small_world.history(seed=11), small_world.history(seed=11), small_world.history(seed=12)
    assert first.equals(again) and not first.equals(other)
    assert len(first) == 6 * 80 and list(first.columns) == simulate.COLUMNS


def test_the_committed_history_is_exactly_what_the_simulator_writes():
    """Anyone can rebuild the training data from the code: `python -m aerion.ml.simulate` writes this file again."""
    written = (DATA / "fleet_history.csv").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert simulate.history().to_csv(index=False, lineterminator="\n") == written


def test_every_generated_value_passes_the_apps_own_input_checks(small_world):
    for frame in (small_world.history(seed=3), small_world.review(seed=3)):
        checked = schema.check(as_upload(frame))
        notes = [note for found in checked.issues.values() for note in found]
        assert not any("outside the allowed range" in n or "not a number" in n or "fluid grade" in n for n in notes)
        assert not checked.notes and checked.has_answers            # no column is unknown to the schema, and the label is read


def test_a_yes_is_one_of_the_last_weekly_tests_before_a_unit_was_replaced(small_world):
    """The label is `failed within 30 days of this test`, so the Yes records of a unit are its final four or five."""
    fleet = small_world.history(seed=5)
    replaced = 0
    for _aircraft, rows in fleet.groupby("Aircraft_ID", sort=False):
        units = list(dict.fromkeys(rows["Actuator_ID"]))
        for unit in units[:-1]:                                        # every unit but the last one fitted was seen to fail
            answers = list(rows.loc[rows["Actuator_ID"] == unit, schema.ANSWER_COLUMN])
            tail = len(answers) - (answers.index("Yes") if "Yes" in answers else len(answers))
            assert set(answers[-tail:]) == {"Yes"} and "Yes" not in answers[:-tail]
            assert tail in (4, 5) or tail == len(answers)              # a unit that failed in its first weeks has fewer records than that
            replaced += 1
    assert replaced >= 6                                               # units really do wear out in this world


def test_wear_shows_in_the_readings_the_model_is_given(small_world):
    fleet = schema.check(as_upload(small_world.history(seed=8))).frame
    X, yes = features.build(fleet), features.labels(fleet).astype(bool)
    for reading in ("t_norm", "leak_norm", "pv"):
        assert X.loc[yes, reading].median() > X.loc[~yes, reading].median()


def test_the_review_file_is_one_latest_test_per_aircraft_with_its_answers_kept_apart(small_world, tmp_path):
    made = small_world.write(tmp_path, seed=4)
    queue, answers = pd.read_csv(tmp_path / "review_queue.csv"), pd.read_csv(tmp_path / "review_answers.csv")
    assert len(queue) == 25 and queue["Aircraft_ID"].is_unique and queue["Case_ID"].is_unique and queue["Actuator_ID"].is_unique
    assert schema.ANSWER_COLUMN not in queue.columns and list(answers.columns) == ["Case_ID", schema.ANSWER_COLUMN]
    assert list(answers["Case_ID"]) == list(queue["Case_ID"]) and set(answers[schema.ANSWER_COLUMN]) <= {"Yes", "No"}
    last_tests = pd.to_datetime(queue["Observation_Date"])
    assert last_tests.max().date() <= simulate.REVIEW_LAST_TEST and (simulate.REVIEW_LAST_TEST - last_tests.min().date()).days <= 21
    assert len(made["history"]) == 6 * 80 and (tmp_path / "fleet_history.csv").is_file()


# ---------------------------------------------------------------------------- the feature recipe
def test_readings_are_judged_against_the_reference_settings_of_their_test():
    row = {"Hydraulic_Fluid_Grade": "FG-B", "Flight_Hours_Last_7_Days": 80.0, "Flight_Cycles_Last_7_Days": 12.0, "Days_Since_Last_Service": 90.0,
           "Ambient_Temperature_C": 25.0, "Hydraulic_Pressure_PSI": 5000.0, "Pressure_Variation_PSI": 60.0, "Hydraulic_Fluid_Temperature_C": 55.0,
           "Internal_Leakage_Rate_mL_Min": 6.0, "Actuation_Time_Seconds": 4.2, "Reference_Leakage_Flow_mL_Min": 50.0,
           "Reference_Actuation_Time_Seconds": 6.0, "Diagnostic_Load_Ratio": 1.0}
    # The same actuator on a test with a longer commanded time, a heavier load and a larger calibration flow.
    harder = {**row, "Reference_Actuation_Time_Seconds": 7.5, "Diagnostic_Load_Ratio": 1.1, "Actuation_Time_Seconds": 4.2 * 7.5 / 6.0 * 1.1,
              "Reference_Leakage_Flow_mL_Min": 62.5, "Internal_Leakage_Rate_mL_Min": 6.0 * 62.5 / 50.0}
    X = features.build(pd.DataFrame([row, harder]))
    assert X["t_norm"].iloc[0] == pytest.approx(0.7) and X["t_norm"].iloc[1] == pytest.approx(0.7)
    assert X["leak_norm"].iloc[0] == pytest.approx(0.12) and X["leak_norm"].iloc[1] == pytest.approx(0.12)
    assert "Actuator_Age_Hours" not in row and not {"age", "aircraft", "date"} & set(X.columns)        # what the model is not shown


def test_a_missing_reading_stays_missing_for_the_model_to_handle():
    row = {"Hydraulic_Fluid_Grade": None, "Flight_Hours_Last_7_Days": 80.0, "Flight_Cycles_Last_7_Days": 0.0, "Days_Since_Last_Service": 90.0,
           "Ambient_Temperature_C": np.nan, "Hydraulic_Pressure_PSI": 5000.0, "Pressure_Variation_PSI": 60.0, "Hydraulic_Fluid_Temperature_C": 55.0,
           "Internal_Leakage_Rate_mL_Min": np.nan, "Actuation_Time_Seconds": 4.2, "Reference_Leakage_Flow_mL_Min": 50.0,
           "Reference_Actuation_Time_Seconds": 6.0, "Diagnostic_Load_Ratio": 1.0}
    X = features.build(pd.DataFrame([row])).iloc[0]
    assert np.isnan(X["leak_norm"]) and np.isnan(X["sqrt_leak_norm"]) and np.isnan(X["amb"]) and np.isnan(X["dtemp"])
    assert X["gB"] == 0 and X["gC"] == 0 and X["h_per_cycle"] == 80.0                                  # no division by a week without flights


# ---------------------------------------------------------------------------- validation
def test_folds_keep_every_aircraft_on_one_side():
    groups = np.repeat([f"AC-{i}" for i in range(23)], 7)
    seen = np.zeros(len(groups), int)
    for train_rows, held_out in validation.aircraft_folds(groups, k=5, seed=3):
        assert not set(groups[train_rows]) & set(groups[held_out]) and (train_rows ^ held_out).all()
        seen += held_out
    assert (seen == 1).all()                                           # every record is held out exactly once


def test_confusion_counts_and_scores():
    y, flagged = np.array([1, 1, 1, 0, 0, 0, 0, 0]), np.array([True, True, False, True, False, False, False, False])
    c = validation.confusion(y, flagged)
    assert (c["tp"], c["fp"], c["fn"], c["tn"]) == (2, 1, 1, 4)
    assert c["precision"] == pytest.approx(2 / 3) and c["recall"] == pytest.approx(2 / 3) and c["f1"] == pytest.approx(2 / 3) and c["accuracy"] == 0.75
    nothing = validation.confusion(np.zeros(4, int), np.zeros(4, bool))
    assert nothing["f1"] == 0 and nothing["precision"] == 0 and nothing["accuracy"] == 1


def test_the_cutoff_is_the_one_that_separates_the_resampled_fleets_best():
    rng = np.random.default_rng(0)
    groups = np.repeat(np.arange(30), 40)
    y = (rng.random(len(groups)) < 0.1).astype(int)
    scores = np.clip(np.where(y == 1, 0.55, 0.20) + rng.normal(0, 0.03, (2, len(y))), 0, 1)      # every Yes scores well above every No
    best, curve = validation.choose_threshold(y, scores, groups, n_boot=40)
    assert 0.26 <= best <= 0.47 and curve[best] == max(curve.values()) > 0.99          # somewhere in the gap between the two groups
    assert curve[0.15] < curve[best] and curve[0.6] < curve[best]


def test_replacement_units_are_told_apart_from_the_ones_the_records_begin_with(small_world):
    fleet = schema.check(as_upload(small_world.history(seed=5))).frame
    review = schema.check(as_upload(small_world.review(seed=5))).frame
    like, weights = validation.replacement_rows(fleet, review)
    original = fleet.groupby("Aircraft_ID")["Actuator_ID"].transform("first")
    assert (like == (fleet["Actuator_ID"] != original).to_numpy()).all() and 0 < like.sum() < len(fleet)
    assert (weights > 0).all() and len(weights) == len(fleet)


# ---------------------------------------------------------------------------- the training run's own rules
@pytest.mark.parametrize("cutoff, expect", [(0.30, [0.0, 0.02, 0.10, 0.30, 0.50, 0.80, 1.01]), (0.47, [0.0, 0.02, 0.10, 0.47, 0.80, 1.01]),
                                            (0.60, [0.0, 0.02, 0.10, 0.60, 0.80, 1.01]), (0.15, [0.0, 0.02, 0.10, 0.15, 0.50, 0.80, 1.01])])
def test_risk_ranges_always_break_at_the_cutoff(cutoff, expect):
    assert train.risk_bands(cutoff) == expect


def test_reading_levels_run_from_new_to_the_typical_reading_at_failure():
    levels = train.reading_level(np.array([0.58, 0.72, 0.80, 0.86, 0.95, np.nan]), new=0.58, failing=0.88)
    assert list(levels) == [0, 0, 1, 2, 3, -1]


def test_the_saved_reference_agrees_with_itself(reference):
    v, t, s, h = reference["validation"], reference["training"], reference["sample"], reference["holdout"]
    assert sum(s["levels"].values()) == s["records"] and s["levels"]["Not scored"] == s["not_scorable"]
    assert h["caught"] + h["missed"] == h["yes"] and h["caught"] + h["false_alarms"] == h["flagged"] == s["levels"]["High"]
    assert h["records"] == s["records"] - s["not_scorable"] and 0 < v["caught"] <= v["failures"] <= t["actuators"]
    bands = reference["timeframe"]
    assert bands[0]["from"] == 0 and bands[-1]["to"] > 100 and all(a["to"] == b["from"] for a, b in zip(bands, bands[1:]))
    assert reference["thresholds"]["high"] in [b["from"] for b in bands] and sum(b["n"] for b in bands) <= t["rows"]
    assert reference["baseline"]["t"] < reference["failing"]["t"] and reference["baseline"]["l"] < reference["failing"]["l"]


def test_the_training_files_and_the_apps_sample_are_the_same_review_file():
    assert (ARTIFACTS / "sample_records.csv").read_bytes().replace(b"\r\n", b"\n") == (DATA / "review_queue.csv").read_bytes().replace(b"\r\n", b"\n")
    upload = pd.read_csv(ARTIFACTS / "sample_upload.csv", dtype=str, keep_default_na=False)
    blank = (upload[schema.REQUIRED] == "").any(axis=1)
    both = (upload["Actuation_Time_Seconds"] == "") & (upload["Internal_Leakage_Rate_mL_Min"] == "")
    assert len(upload) == 30 and blank.sum() >= 8 and both.sum() == 2


@pytest.mark.parametrize("percent, words", [(8, "one in ten"), (20, "one in five"), (25, "one in four"), (37, "one in three"), (50, "one in two"), (70, "two in three")])
def test_a_share_is_said_the_way_people_say_it(percent, words):
    assert tools._share(percent) == words
