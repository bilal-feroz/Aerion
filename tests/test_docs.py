"""The documents quote numbers. These tests keep them the numbers the training run measured, so retraining the
model without updating the pages fails here instead of leaving a wrong figure in print."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def page(name: str) -> str:
    return " ".join((ROOT / name).read_text(encoding="utf-8").split())        # line breaks in the page do not matter


def test_the_readme_quotes_what_the_training_run_measured(reference):
    v, t, s, h = reference["validation"], reference["training"], reference["sample"], reference["holdout"]
    readme = page("README.md")
    for quote in (
        f"F1 {v['f1']}, precision {v['precision']}%, recall {v['recall']}%, accuracy {v['accuracy']}%",
        f"{v['caught']} of {v['failures']} failing units were flagged in their final 30 days**, typically {v['lead_weeks']} weeks ahead",
        f"it flags {s['levels']['High']} of {s['records']:,} records and catches {h['caught']} of the {h['yes']} real failures, with {h['false_alarms']} false alarms (F1 {h['f1']})",
        f"{s['levels']['High']} of {s['records']:,} actuators are likely to fail within 30 days",
        f"{t['aircraft']} aircraft, one test a week for two years, {t['rows']:,} labelled records",
        f"{s['records']:,} other aircraft, one test each, no answers",
    ):
        assert quote in readme, quote


def test_the_model_page_quotes_what_the_training_run_measured(reference):
    v, s, h = reference["validation"], reference["sample"], reference["holdout"]
    model = page("docs/MODEL.md")
    two = lambda percent: f"{percent / 100:.2f}"
    for quote in (
        f"at least **{reference['thresholds']['high']:g}%**",
        f"| Cross-validation, 5 folds × 4 repeats | **{two(v['f1'])}** | {two(v['precision'])} | {two(v['recall'])} | {two(v['accuracy'])} |",
        f"| {two(h['f1'])} | {two(h['precision'])} | {two(h['recall'])} | {two(h['accuracy'])} |",
        f"of {v['failures']} units that failed in the history, {v['caught']} were flagged",
        f"typically came {v['lead_weeks']} weeks before",
        f"{v['false_alarms_early']}% of them were on units that failed within 12 weeks",
        f"flags {s['levels']['High']} of its {s['records']:,} records, catches {h['caught']} of the {h['yes']} real failures and raises {h['false_alarms']} false alarms",
    ):
        assert quote in model, quote
    report = page("docs/model_report.md")
    assert f"Predicted Yes: **{s['levels']['High']}** of {s['records']:,}" in report and f"at least **{v['cutoff']:.2f}**" in report


def test_the_readme_says_how_many_tests_there_are(request):
    options = request.config.option
    whole_suite = {item.path.name for item in request.session.items} >= {p.name for p in (ROOT / "tests").glob("test_*.py")}
    if options.keyword or options.markexpr or getattr(options, "lf", False) or not whole_suite:
        pytest.skip("only meaningful when the whole suite is collected")
    claimed = int(re.search(r"(\d+) tests, none of which needs an API key", page("README.md")).group(1))
    assert claimed == len(request.session.items)
