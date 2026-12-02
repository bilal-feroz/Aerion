"""Shared test set-up. Nothing in the test suite can reach the real Claude API or spend credits."""
import dataclasses
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aerion import schema  # noqa: E402
from aerion.config import ARTIFACTS, get_settings  # noqa: E402
from aerion.model import RiskModel  # noqa: E402
from aerion.services import Services  # noqa: E402


def _sample_facts() -> SimpleNamespace:
    """What is true of the sample file with the model as trained: its size, its blanks, the model's levels for it,
    and a few records the tests name. Worked out here from the files themselves, not typed in, so the tests keep
    holding when the data is generated again and the model retrained."""
    built = json.loads((ARTIFACTS / "reference.json").read_text(encoding="utf-8"))["sample"]
    raw = pd.read_csv(ARTIFACTS / "sample_records.csv", dtype=str, keep_default_na=False)
    checked = schema.check(raw)
    scored = RiskModel().load().score(checked.frame, checked.scorable)
    ranked = scored.dropna(subset=["risk"]).sort_values(["risk", "Record_ID"], ascending=[False, True])     # the order the app lists them in
    low = scored.loc[scored["level"] == "Low", "Record_ID"]
    return SimpleNamespace(
        records=built["records"], with_issues=built["with_issues"], not_scorable=built["not_scorable"],
        scored=built["records"] - built["not_scorable"], levels=built["levels"], high=built["levels"]["High"],
        blank_time=int((raw["Actuation_Time_Seconds"] == "").sum()),
        top=list(ranked["Record_ID"].head(30)),          # the highest-risk records, most urgent first
        low=list(low.head(2)),                           # two records that need no action
    )


SAMPLE = _sample_facts()


@pytest.fixture(autouse=True)
def no_real_api(monkeypatch):
    """A safety net: even if some code built a real client by mistake, it would talk to a dead local port."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)


@pytest.fixture
def settings(tmp_path):
    return dataclasses.replace(get_settings(), data_dir=tmp_path, agent_mode="auto", api_key_present=False,
                               daily_usd_limit=10.0, run_usd_limit=0.50, max_steps=8, strict_tools=True, use_fallbacks=True,
                               model="claude-sonnet-5-5", effort="medium", max_output_tokens=4000, planner_pace=0.0)


@pytest.fixture
def svc(settings):
    return Services(settings)


@pytest.fixture
def sample_frame():
    return pd.read_csv(ARTIFACTS / "sample_records.csv", dtype=str, keep_default_na=False)


@pytest.fixture(scope="session")
def reference():
    """The numbers the training run wrote next to the model."""
    return json.loads((ARTIFACTS / "reference.json").read_text(encoding="utf-8"))


def with_claude(settings, llm, **changes):
    """Services that believe a Claude key is configured, with `llm` standing in for Claude."""
    return Services(dataclasses.replace(settings, agent_mode="auto", api_key_present=True, **changes), claude=llm)
