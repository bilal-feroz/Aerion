#!/usr/bin/env python
"""Train the failure model and write everything the app loads at start-up.

  python -m aerion.ml.train        (a minute or two)

Reads   data/fleet_history.csv     the labelled history the model learns from
        data/review_queue.csv      the unlabelled file the app starts with
        data/review_answers.csv    the answers to that file, used only to report how the model did on it
Writes  aerion/artifacts/
          model_bundle.joblib      the fitted model with its fitted preprocessing, and the validated cut-off
          reference.json           numbers used to explain a result: reference readings, what a risk level has
                                   meant in time, how often each reading level was followed by a failure,
                                   validation scores, and the facts of the sample file
          history.json             the history fleet week by week, each record scored by a model that never saw
                                   that aircraft. This is the track record the dashboard replays.
          sample_records.csv       the review file: the queue the app starts with
          sample_upload.csv        30 of its records, as a small file to try the upload with
        docs/model_report.md       what was measured, in plain words

Both files go through the same input checks as an upload (aerion/schema.py), so the model is trained on exactly
what the app will later show it.
"""
from __future__ import annotations

import json
import platform
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score

from .. import schema
from ..config import ARTIFACTS, DATA, ROOT
from . import features, validation
from .features import GROUP, TARGET
from .models import Blend, BoostedTrees, LogitPoly

REPORT = ROOT / "docs" / "model_report.md"
MEDIUM = 0.10                      # Medium risk starts here; High starts at the model's Yes/No cut-off
WEAR_STEPS = (0.50, 0.75, 0.95)    # share of the way from a new actuator's reading to the typical reading at failure
FIELDS = ["risk", "t", "l", "pv", "age", "fh", "fc", "dss", "act", "y", "op", "leak", "f_op", "f_leak", "f_pv"]
NEW_UNIT_HOURS = 500               # a replacement with fewer flight hours than this counts as new


def read(name: str, folder: Path = DATA) -> pd.DataFrame:
    path = folder / name
    if not path.is_file():
        raise SystemExit(f"{path} is missing. Generate the data first:  python -m aerion.ml.simulate")
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def reading_level(values, new, failing):
    """0 Normal, 1 Slightly High, 2 High, 3 Very High; -1 when the reading is missing."""
    level = np.digitize((values - new) / (failing - new), WEAR_STEPS).astype(int)
    return np.where(np.isnan(values), -1, level)


def at_best_cutoff(y, scores) -> dict:
    """How a set of scores does at the cut-off that suits it best, so two models can be compared fairly."""
    f1 = max(validation.confusion(y, scores >= cut)["f1"] for cut in np.arange(0.15, 0.61, 0.01))
    return {"f1": float(f1), "average_precision": float(average_precision_score(y, scores)), "auc": float(roc_auc_score(y, scores))}


def risk_bands(cutoff: float) -> list:
    """The edges of the risk ranges whose history is reported. The cut-off is always one of them."""
    upper = [edge for edge in (0.50, 0.80) if edge > cutoff + 0.05]
    return [0.0, 0.02, MEDIUM, cutoff, *upper, 1.01]


def build(log=print) -> dict:
    history_check, queue = schema.check(read("fleet_history.csv"), id_prefix="H"), schema.check(read("review_queue.csv"))
    answers = read("review_answers.csv").set_index("Case_ID")[TARGET]
    train = history_check.frame
    X, y, groups = features.build(train), features.labels(train), train[GROUP].to_numpy()

    # ---- 1. every record scored by a model that never saw its aircraft, and the cut-off chosen on those scores
    log("Cross-validating on unseen aircraft (4 repeats of 5 folds)...")
    scores = validation.out_of_fold(X, y, groups)
    like, like_weights = validation.replacement_rows(train, queue.frame)
    cutoff, all_best, all_curve, like_curve = validation.pick_cutoff(y, scores, groups, like, like_weights)
    risk = scores.mean(0)
    per_repeat = [validation.confusion(y, s >= cutoff) for s in scores]
    mean = {k: float(np.mean([c[k] for c in per_repeat])) for k in per_repeat[0]}
    like_repeat = [validation.confusion(y[like], s[like] >= cutoff) for s in scores]
    like_mean = {k: float(np.mean([c[k] for c in like_repeat])) for k in like_repeat[0]}
    names = np.unique(groups)
    rows_of = {a: np.where(groups == a)[0] for a in names}
    rng, boot = np.random.default_rng(1), []
    for _ in range(500):                                         # how much F1 moves from fleet to fleet
        rows = np.concatenate([rows_of[a] for a in rng.choice(names, len(names))])
        boot.append(validation.confusion(y[rows], scores[0][rows] >= cutoff)["f1"])

    # The two parts of the model on their own, over the same folds as the first repeat, to show what averaging buys.
    log("Scoring the two parts of the model on their own...")
    alone = {"Logistic regression": at_best_cutoff(y, validation.out_of_fold(X, y, groups, repeats=1, make=LogitPoly)[0]),
             "Boosted trees": at_best_cutoff(y, validation.out_of_fold(X, y, groups, repeats=1, make=BoostedTrees)[0]),
             "Their weighted average": at_best_cutoff(y, scores[0])}

    # ---- 2. one plain split, for a figure that is easy to explain: train on four aircraft in five, test on the rest
    log("Checking once more on a plain split (a fifth of the aircraft held out)...")
    held = np.isin(groups, np.random.default_rng(42).permutation(names)[: len(names) // 5])
    split_scores = validation.out_of_fold(X[~held], y[~held], groups[~held], repeats=2)
    split_cut = validation.pick_cutoff(y[~held], split_scores, groups[~held], like[~held], like_weights[~held], n_boot=150)[0]
    split = validation.confusion(y[held], Blend(seeds=(0, 1, 2)).fit(X[~held], y[~held]).predict_proba(X[held]) >= split_cut)
    split.update(aircraft=int(len(names) // 5), rows=int(held.sum()), cutoff=split_cut)

    # ---- 3. where each record sits in the life of its unit
    dates = pd.to_datetime(train["Observation_Date"])
    actuator = train["Actuator_ID"].astype(str)
    position = dates.groupby(actuator).rank(method="first").to_numpy() - 1
    size = actuator.map(actuator.value_counts()).to_numpy()
    last_label = train.assign(_d=dates).sort_values("_d").groupby("Actuator_ID")[TARGET].last()
    failed = actuator.map(last_label).eq("Yes").to_numpy()        # this unit's last record was a Yes: it failed
    follow = size - 1 - position                                  # weekly records still to come on this unit
    weeks_left = np.where(failed, follow, np.nan)

    # Reference readings: a new actuator, and the typical reading in the last record before a failure.
    age = train["Actuator_Age_Hours"].to_numpy(float)
    new = like & (age < NEW_UNIT_HOURS)
    last_record = failed & (follow == 0)
    columns = {"t": "t_norm", "l": "leak_norm", "pv": "pv"}
    baseline = {k: float(X[col][new].median()) for k, col in columns.items()}
    failing = {k: float(X[col][last_record].median()) for k, col in columns.items()}
    op = reading_level(X["t_norm"].to_numpy(), baseline["t"], failing["t"])
    leak = reading_level(X["leak_norm"].to_numpy(), baseline["l"], failing["l"])

    # ---- 4. the model that is deployed: fitted on every row of the history
    log("Training the final model on every record...")
    model = Blend(seeds=(0, 1, 2, 3, 4)).fit(X, y)
    full = model.predict_proba(X)

    def added(changes, measured):
        """How much of a record's risk goes away when one reading is set back to a new actuator's value."""
        Z = X.copy()
        for col, value in changes.items():
            Z[col] = value
        return np.where(measured, np.clip(full - model.predict_proba(Z), 0, None), 0.0)

    parts = np.vstack([
        added({"t_norm": baseline["t"], "log_t_norm": np.log(baseline["t"])}, X["t_norm"].notna().to_numpy()),
        added({"leak_norm": baseline["l"], "sqrt_leak_norm": np.sqrt(baseline["l"])}, X["leak_norm"].notna().to_numpy()),
        added({"pv": baseline["pv"]}, X["pv"].notna().to_numpy()),
    ])
    total = parts.sum(0)
    share = np.where((total > 0) & (risk >= 0.02), np.round(100 * parts / np.where(total > 0, total, 1)), 0).astype(int)

    # ---- 5. the model per failure: was each failing unit flagged in its final 30 days, and how early was the first flag?
    flagged = risk >= cutoff
    caught, leads = 0, []
    for name in actuator[failed].unique():
        rows = (actuator == name).to_numpy()
        caught += bool((flagged & rows & (y == 1)).any())
        near = flagged & rows & (weeks_left <= 11)
        if near.any():
            leads.append(int(weeks_left[near].max()))
    false_alarm = flagged & (y == 0)
    early = false_alarm & (weeks_left <= 12)

    # What a risk level has meant in time, from records whose next three months are known.
    known = ~np.isnan(weeks_left) | (follow >= 13)
    left = np.where(np.isnan(weeks_left), 99, weeks_left)
    edges, timeframe = risk_bands(cutoff), []
    for low, high in zip(edges[:-1], edges[1:]):
        rows = known & (risk >= low) & (risk < high)
        band = {"from": round(low * 100, 1), "to": round(high * 100, 1) if high <= 1 else 100.1, "n": int(rows.sum()),
                "weeks_low": None, "weeks_high": None, "in_30_days": 0, "in_12_weeks": 0}
        if rows.any():
            q25, q75 = np.percentile(left[rows], [25, 75])
            band.update(weeks_low=int(q25) if q25 < 99 else None, weeks_high=int(q75) if q75 < 99 else None,
                        in_30_days=round(float(y[rows].mean()) * 100), in_12_weeks=round(float(np.mean(left[rows] <= 11)) * 100))
        timeframe.append(band)

    # How often each reading level, and each pair of levels, was followed by a failure within 30 days.
    count = lambda rows: {"n": int(rows.sum()), "failed": int(y[rows].sum())}
    evidence = {"op": [count(op == k) for k in range(4)], "leak": [count(leak == k) for k in range(4)],
                "pair": {f"{a}-{b}": count((op == a) & (leak == b)) for a in range(4) for b in range(4)}}

    # ---- 6. one compact row per aircraft per week, for the track-record replay
    week_dates = sorted(dates.unique())
    week_of = dates.map({d: i for i, d in enumerate(week_dates)}).to_numpy()
    number = lambda v, digits: None if pd.isna(v) else (int(round(v)) if digits == 0 else round(float(v), digits))
    fleet = []
    for aircraft in sorted(set(groups)):
        idx = np.where(groups == aircraft)[0]
        idx = idx[np.argsort(week_of[idx])]
        assert list(week_of[idx]) == list(range(len(week_dates))), f"{aircraft} does not have one record per week"
        acts = list(dict.fromkeys(actuator.iloc[idx]))
        rows = [[number(risk[i] * 100, 1), number(X["t_norm"].iloc[i], 3), number(X["leak_norm"].iloc[i], 3), number(X["pv"].iloc[i], 0),
                 number(age[i], 0), number(X["fh"].iloc[i], 1), number(X["fc"].iloc[i], 0), number(X["dss"].iloc[i], 0),
                 acts.index(actuator.iloc[i]), int(y[i]), int(op[i]), int(leak[i]), int(share[0, i]), int(share[1, i]), int(share[2, i])]
                for i in idx]
        fleet.append({"id": aircraft, "grade": train["Hydraulic_Fluid_Grade"].iloc[idx[0]],
                      "acts": [a.replace(aircraft + "-", "") for a in acts], "rows": rows})

    # ---- 7. the review file: what the app will show for it, and how the model did against its answers
    Xq, ok = features.build(queue.frame), queue.scorable.to_numpy(bool)
    queue_risk = np.full(len(queue.frame), np.nan)
    queue_risk[ok] = model.predict_proba(Xq[ok])
    yes = np.zeros(len(ok), bool)
    yes[ok] = queue_risk[ok] >= cutoff
    watch = np.zeros(len(ok), bool)
    watch[ok] = (queue_risk[ok] >= MEDIUM) & ~yes[ok]
    shown = np.floor(np.nan_to_num(queue_risk) * 1000) / 10                 # the risk as the dashboard shows it, in percent
    sample = {"records": int(len(ok)), "with_issues": len(queue.issues), "not_scorable": int((~ok).sum()),
              "levels": {"High": int(yes.sum()), "Medium": int(watch.sum()), "Low": int((ok & ~yes & ~watch).sum()), "Not scored": int((~ok).sum())},
              "expected_failures": round(float(shown.sum() / 100), 1),
              "from": queue.frame["Observation_Date"].min(), "to": queue.frame["Observation_Date"].max()}
    truth = answers.reindex(queue.frame["Case_ID"]).eq("Yes").to_numpy(int)
    held_out = validation.confusion(truth[ok], yes[ok])
    holdout = {"records": int(ok.sum()), "aircraft": int(queue.frame[GROUP].nunique()), "yes": int(truth[ok].sum()), "flagged": int(yes.sum()),
               "caught": held_out["tp"], "missed": held_out["fn"], "false_alarms": held_out["fp"],
               "f1": round(held_out["f1"] * 100, 1), "precision": round(held_out["precision"] * 100, 1), "recall": round(held_out["recall"] * 100, 1),
               "accuracy": round(held_out["accuracy"] * 100, 1), "auc": round(float(roc_auc_score(truth[ok], queue_risk[ok])), 3),
               "yes_not_scored": int(truth[~ok].sum())}

    thresholds = {"medium": MEDIUM * 100, "high": round(cutoff * 100, 1)}
    validated = {
        "method": "Cross-validation on aircraft the model never saw: 5 folds, repeated 4 times",
        "f1": round(mean["f1"] * 100, 1), "precision": round(mean["precision"] * 100, 1), "recall": round(mean["recall"] * 100, 1),
        "accuracy": round(mean["accuracy"] * 100, 1),
        "auc": round(float(np.mean([roc_auc_score(y, s) for s in scores])), 3),
        "average_precision": round(float(np.mean([average_precision_score(y, s) for s in scores])), 3),
        "failures": int(actuator[failed].nunique()), "caught": int(caught), "lead_weeks": int(np.median(leads)),
        "false_alarm_rows": int(false_alarm.sum()), "false_alarms_early": round(float(early.sum() / max(false_alarm.sum(), 1)) * 100),
        "cutoff": cutoff,
    }
    training = {"rows": int(len(y)), "aircraft": len(fleet), "actuators": int(actuator.nunique()), "yes_rows": int(y.sum()),
                "from": pd.Timestamp(week_dates[0]).strftime("%Y-%m-%d"), "to": pd.Timestamp(week_dates[-1]).strftime("%Y-%m-%d")}
    history = {
        "source": "Simulated history fleet", "weeks": [pd.Timestamp(d).strftime("%Y-%m-%d") for d in week_dates], "fields": FIELDS, "fleet": fleet,
        # Every answer in the history is settled: the simulation ran on past the last test. A real export would
        # leave the outcome of its last five weeks open, and the dashboard would then hide it for those weeks.
        "outcome_weeks": 0,
        "thresholds": thresholds, "baseline": baseline, "failing": failing, "wear_steps": list(WEAR_STEPS), "timeframe": timeframe,
        "model": {"rows": training["rows"], "aircraft": training["aircraft"], "failures": validated["failures"], "caught": validated["caught"],
                  "lead_weeks": validated["lead_weeks"], "false_alarm_rows": validated["false_alarm_rows"],
                  "false_alarms_early": validated["false_alarms_early"], "f1": validated["f1"], "accuracy": validated["accuracy"], "cutoff": cutoff},
    }
    reference = {"thresholds": thresholds, "baseline": baseline, "failing": failing, "wear_steps": list(WEAR_STEPS), "timeframe": timeframe,
                 "evidence": evidence, "validation": validated, "training": training, "sample": sample, "holdout": holdout}
    bundle = {"model": model, "cutoff": cutoff, "medium": MEDIUM, "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "python": platform.python_version(), "features": features.__name__}

    logit = model.parts[0]
    weights = pd.Series(logit.model.coef_[0][: len(features.LINEAR)], index=features.LINEAR).sort_values(key=abs, ascending=False)
    gain = pd.Series(np.mean([m.booster_.feature_importance("gain") for m in model.parts[1].models], axis=0), index=features.TREE)
    detail = {"history_check": history_check, "queue": queue, "mean": mean, "like_mean": like_mean, "like_rows": int(like.sum()),
              "spread": float(np.std([c["f1"] for c in per_repeat])), "fleet_range": [float(v) for v in np.percentile(boot, [5, 95])],
              "split": split, "alone": alone, "all_best": all_best, "all_curve": all_curve, "like_curve": like_curve,
              "weights": weights, "gain": (gain / gain.sum()).sort_values(ascending=False),
              "yes_per_failure": float(y.sum() / max(validated["failures"], 1))}
    return {"bundle": bundle, "reference": reference, "history": history, "detail": detail}


def report(built: dict) -> str:
    """What was measured, as a page a person can read. Every number comes from the run that just finished."""
    ref, d = built["reference"], built["detail"]
    v, t, s, h = ref["validation"], ref["training"], ref["sample"], ref["holdout"]
    cut = v["cutoff"]
    blanks = lambda checked: sum(any("is missing" in note for note in notes) for notes in checked.issues.values())
    near = lambda curve: ", ".join(f"{c:.2f} gives {curve[c]:.3f}" for c in sorted(curve) if abs(c - cut) <= 0.061 and round((c - cut) * 100) % 2 == 0)
    pct = lambda value: f"{value * 100:.1f}%"
    lines = [
        "# Failure model: what was measured",
        "",
        "Written by `python -m aerion.ml.train`. Every number below comes from that run, on data generated by "
        "`python -m aerion.ml.simulate`. The data is simulated: these figures show that the pipeline works and how it "
        "behaves, not how it would do on a real fleet.",
        "",
        "## The data",
        f"- History: {t['rows']:,} weekly records from {t['aircraft']} aircraft and {t['actuators']} actuators, {t['from']} to {t['to']}. "
        f"{t['yes_rows']:,} are a Yes ({t['yes_rows'] / t['rows']:.1%}): the unit failed within 30 days of that test.",
        f"- {v['failures']} units failed in that time, each leaving {d['yes_per_failure']:.1f} Yes records on average: the last four or five weekly tests before it failed.",
        f"- Review file: {s['records']:,} records, one per aircraft, {s['from']} to {s['to']}, with no answers. "
        f"The answers are kept in a separate file and are used only in the last check below.",
        f"- Blank readings: {blanks(d['history_check']):,} history records and {blanks(d['queue']):,} review records have at least one. "
        f"None is dropped. {s['not_scorable']} review records lack both key readings and get no prediction.",
        "",
        "## The model",
        "- A weighted average of two models: 75% a logistic regression with squared and pairwise terms, 25% small "
        "gradient-boosted trees (LightGBM) that are not allowed to lower the risk when a wear reading rises.",
        "- The key step is dividing the raw readings by the reference settings of their test: actuation time by "
        "(reference time x load ratio), and leakage by reference flow.",
        "- Not used: aircraft, actuator and record IDs, the date, and actuator age.",
        "- Missing readings: the trees handle them directly; the logistic part uses the training median plus a flag.",
        "- Each part on its own, on unseen aircraft and at the cut-off that suits it best: "
        + "; ".join(f"{name.lower()} F1 {a['f1']:.3f}, average precision {a['average_precision']:.3f}" for name, a in d["alone"].items()) + ".",
        "",
        "## How good is it",
        "All scores are on aircraft the model never saw during training.",
        "",
        "| Check | F1 | Precision | Recall | Accuracy |",
        "|---|---|---|---|---|",
        f"| Cross-validation, 5 folds x 4 repeats | **{d['mean']['f1']:.3f}** | {d['mean']['precision']:.3f} | {d['mean']['recall']:.3f} | {d['mean']['accuracy']:.3f} |",
        f"| The same, replacement units only ({d['like_rows']:,} records) | {d['like_mean']['f1']:.3f} | {d['like_mean']['precision']:.3f} | {d['like_mean']['recall']:.3f} | {d['like_mean']['accuracy']:.3f} |",
        f"| One split: {d['split']['aircraft']} aircraft held out, trained on the rest | {d['split']['f1']:.3f} | {d['split']['precision']:.3f} | {d['split']['recall']:.3f} | {d['split']['accuracy']:.3f} |",
        f"| The review file, a separate fleet of {h['aircraft']:,} aircraft | {h['f1'] / 100:.3f} | {h['precision'] / 100:.3f} | {h['recall'] / 100:.3f} | {h['accuracy'] / 100:.3f} |",
        "",
        f"- F1 varies between repeats by ±{d['spread']:.3f}, and from fleet to fleet between {d['fleet_range'][0]:.3f} and {d['fleet_range'][1]:.3f} (5th to 95th percentile of 500 resampled fleets).",
        f"- Ranking quality: AUC {v['auc']}, average precision {v['average_precision']}.",
        f"- Per repeat at the chosen cut-off: about {d['mean']['tp']:.0f} Yes records caught, {d['mean']['fn']:.0f} missed and {d['mean']['fp']:.0f} false alarms, out of {t['yes_rows']:,} Yes records.",
        f"- Counted per failure: {v['caught']} of {v['failures']} failing units were flagged at least once in their final 30 days. "
        f"The first flag typically came {v['lead_weeks']} weeks before the unit's last record.",
        f"- False alarms: {v['false_alarm_rows']:,} records. {v['false_alarms_early']}% of them were on units that failed within 12 weeks, so most are early warnings.",
        "",
        "## The Yes/No cut-off",
        f"- A record is a Yes when its risk is at least **{cut:.2f}**. Medium risk starts at {MEDIUM:.2f}.",
        "- How it was chosen: every aircraft in the history starts on a unit that was already part-worn, while a fleet under "
        "review is mostly on replacements fitted new. So the cut-off is the one with the best average F1 over 300 resampled "
        "fleets on replacement units, weighted to the review file's mix of fluid grades. Cut-offs within 0.001 of the best "
        "count as tied, and the tie goes to the one that scores best on all rows.",
        f"- On all rows the best cut-off is {d['all_best']:.2f}. There, {cut:.2f} scores {d['all_curve'][cut]:.3f} against {d['all_curve'][d['all_best']]:.3f}.",
        f"- F1 on replacement units near the cut-off: {near(d['like_curve'])}.",
        f"- F1 on all rows near the cut-off: {near(d['all_curve'])}.",
        "",
        "## The review file",
        f"- Predicted Yes: **{s['levels']['High']}** of {s['records']:,}. Medium: {s['levels']['Medium']}. Low: {s['levels']['Low']:,}. Not scored: {s['levels']['Not scored']}.",
        f"- The sum of the risks, the model's own estimate of how many will fail within 30 days: about {s['expected_failures']:.0f}.",
        f"- Against the answers: {h['yes']} of the {h['records']:,} scored records were a real Yes. The model caught {h['caught']}, missed {h['missed']} "
        f"and raised {h['false_alarms']} false alarms. AUC {h['auc']}."
        + (f" {h['yes_not_scored']} more real Yes record(s) had both key readings blank and so got no prediction." if h["yes_not_scored"] else ""),
        "- This is the one check on a fleet that took no part in training or in choosing the cut-off.",
        "",
        "## What drives the predictions",
        "- Logistic part, largest standardised weights: " + ", ".join(f"{k} {w:+.2f}" for k, w in d["weights"].head(6).items()) + ".",
        "- Tree part, share of total gain: " + ", ".join(f"{k} {g:.0%}" for k, g in d["gain"].head(6).items()) + ".",
        f"- Reference readings: a new actuator moves in {ref['baseline']['t']:.3f} of its reference time and leaks {pct(ref['baseline']['l'])} of its reference flow. "
        f"In the last test before a failure the typical values are {ref['failing']['t']:.3f} and {pct(ref['failing']['l'])}.",
        "",
        "## Limits",
        "- Each prediction uses one diagnostic record, not the unit's history. Readings four weeks before a failure look much "
        "like readings six weeks before, so no model can separate them perfectly from a single test.",
        "- A Yes is a reason to review, not a confirmed failure. A No is not a guarantee.",
        "- The data is simulated. Nothing here is a measurement, a limit or guidance for a real aircraft.",
        "",
    ]
    return "\n".join(lines)


def write_sample_upload(queue_file: Path, out_dir: Path = ARTIFACTS) -> None:
    """A 30-record file to try the upload with: 22 ordinary records and 8 with a blank reading, two of which
    lack both key readings and so cannot be scored."""
    sample = pd.read_csv(queue_file, dtype=str, keep_default_na=False)
    rest = sample.iloc[22:]
    no_time, no_leak = rest["Actuation_Time_Seconds"] == "", rest["Internal_Leakage_Rate_mL_Min"] == ""
    blanks = pd.concat([rest[no_time & no_leak].head(2), rest[(rest[schema.REQUIRED] == "").any(axis=1) & ~(no_time & no_leak)].head(6)])
    pd.concat([sample.head(22), blanks]).to_csv(out_dir / "sample_upload.csv", index=False, lineterminator="\n")


def write(out_dir: Path = ARTIFACTS, log=print) -> dict:
    built = build(log)
    out_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(built["bundle"], out_dir / "model_bundle.joblib", compress=3)
    dump = lambda name, obj: (out_dir / name).write_text(json.dumps(obj, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    dump("reference.json", built["reference"])
    dump("history.json", built["history"])
    shutil.copyfile(DATA / "review_queue.csv", out_dir / "sample_records.csv")
    write_sample_upload(DATA / "review_queue.csv", out_dir)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(report(built), encoding="utf-8", newline="\n")
    return built


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    built = write()
    v, h, s = built["reference"]["validation"], built["history"], built["reference"]["sample"]
    latest = [a["rows"][-1][0] for a in h["fleet"]]
    high, medium = h["thresholds"]["high"], h["thresholds"]["medium"]
    for name in sorted(p.name for p in ARTIFACTS.iterdir()):
        print(f"  {name:22s} {(ARTIFACTS / name).stat().st_size / 1024:8.0f} KB")
    print(f"Cut-off {v['cutoff']}: F1 {v['f1']}, precision {v['precision']}, recall {v['recall']}, accuracy {v['accuracy']}%, AUC {v['auc']}.")
    print(f"Failures flagged in their final 30 days: {v['caught']} of {v['failures']}; typical first flag {v['lead_weeks']} weeks before the last record.")
    print(f"Track record, latest week {h['weeks'][-1]}: High {sum(r >= high for r in latest)}, Medium {sum(medium <= r < high for r in latest)}, Low {sum(r < medium for r in latest)}")
    print(f"Review file: {s['levels']['High']} of {s['records']:,} predicted Yes, {s['levels']['Medium']} Medium, {s['levels']['Not scored']} not scored.")
    print(f"Report: {REPORT.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
