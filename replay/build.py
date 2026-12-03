"""Build a recorded replay of the dashboard, for a static host such as GitHub Pages, Vercel or Netlify.

The real dashboard needs the Python server, the trained model and the agents. A static host runs none of them,
so this script records what the real app produced and writes a copy of the dashboard that replays it:

    python replay/build.py                # needs the app running on http://localhost:8787, with the sample file reviewed
    python replay/build.py --review       # reviews the sample file first if it has not been reviewed yet
    python replay/build.py --examples     # also runs the four single-record examples first (uses the agents)

It exports the sample file's latest review (every step, the proposals, the parts request, every record) and the
four single-record examples, then writes `replay/site/`: the dashboard's own pages and scripts, with `js/api.js`
replaced by `replay/api.js`, which answers from the recorded data.

Nothing in the replay is made up for it. Every step shown was a real step of a real run, and a visitor's
approvals are worked out in their own browser by the same rules the server applies. What needs the model or the
agents (a new review, an upload, a question) is switched off in the replay and says so.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "aerion" / "web"
OUT = ROOT / "replay" / "site"
STAND_IN = ROOT / "replay" / "api.js"
BASE = "http://localhost:8787"
SAMPLE = "sample"
CHUNK = 100                      # record details are written in files of this many, so a visitor loads only what they open

COMMON = {"Flight_Hours_Last_7_Days": 95, "Flight_Cycles_Last_7_Days": 16, "Actuator_Age_Hours": 3400, "Days_Since_Last_Service": 180, "Ambient_Temperature_C": 31,
          "Hydraulic_Pressure_PSI": 4950, "Hydraulic_Fluid_Temperature_C": 62, "Reference_Leakage_Flow_mL_Min": 50, "Reference_Actuation_Time_Seconds": 6, "Diagnostic_Load_Ratio": 1}
# The same four examples as the single-record form (aerion/web/js/check.js), and the address each gets in the replay.
EXAMPLES = {
    "one-worn": {**COMMON, "Aircraft_ID": "AER-201", "Hydraulic_Fluid_Grade": "FG-A", "Pressure_Variation_PSI": 78, "Internal_Leakage_Rate_mL_Min": 24, "Actuation_Time_Seconds": 5.4},
    "one-healthy": {**COMMON, "Aircraft_ID": "AER-202", "Hydraulic_Fluid_Grade": "FG-B", "Flight_Hours_Last_7_Days": 80, "Flight_Cycles_Last_7_Days": 12, "Actuator_Age_Hours": 1500,
                    "Days_Since_Last_Service": 60, "Ambient_Temperature_C": 25, "Hydraulic_Pressure_PSI": 5000, "Pressure_Variation_PSI": 55, "Hydraulic_Fluid_Temperature_C": 55,
                    "Internal_Leakage_Rate_mL_Min": 4, "Actuation_Time_Seconds": 3.9},
    "one-missing": {**COMMON, "Aircraft_ID": "AER-203", "Hydraulic_Fluid_Grade": "FG-A", "Pressure_Variation_PSI": 70, "Internal_Leakage_Rate_mL_Min": "", "Actuation_Time_Seconds": 4.8},
    "one-none": {**COMMON, "Aircraft_ID": "AER-204", "Hydraulic_Fluid_Grade": "FG-C", "Flight_Hours_Last_7_Days": 70, "Flight_Cycles_Last_7_Days": 10, "Actuator_Age_Hours": 2100,
                 "Days_Since_Last_Service": 120, "Ambient_Temperature_C": 28, "Hydraulic_Pressure_PSI": 5010, "Pressure_Variation_PSI": 66, "Hydraulic_Fluid_Temperature_C": 58,
                 "Internal_Leakage_Rate_mL_Min": "", "Actuation_Time_Seconds": ""},
}


def call(method: str, path: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read() or b"null")


def wait_for(run_id: str) -> dict:
    while True:
        run = call("GET", f"/api/agent/runs/{run_id}")
        if run["status"] != "running":
            return run
        time.sleep(0.5)


def review(batch_id: str, **body) -> dict:
    return wait_for(call("POST", "/api/agent/runs", {"batch_id": batch_id, "kind": "review", **body})["run_id"])


def record_examples() -> None:
    """Run the four examples through the team, as the single-record form does. Each becomes a one-record file."""
    for slug, values in EXAMPLES.items():
        batch = call("POST", "/api/batches/record", {"values": values})
        run = review(batch["id"])
        print(f"  recorded {slug}: {batch['name']} -> {run['status']}, {run['mode']}, ${run['cost_usd']:.4f}")


def local_batches(data_dir: Path | None):
    """The app's own store of files, opened read-only from the data folder the running server uses. None if that
    folder is not on this machine (the app runs in a container, say): the details are then asked of the server."""
    sys.path.insert(0, str(ROOT))
    from aerion.batches import BatchStore
    from aerion.config import get_settings
    from aerion.model import RiskModel
    folder = data_dir or get_settings().data_dir
    if not (folder / "batches").is_dir():
        return None
    store = BatchStore(RiskModel().load(), folder)
    store.load_saved()
    return store


LOCAL = None


def export_batch(batch: dict, runs_list: list) -> dict:
    """Everything the dashboard shows about one file, as the server gave it."""
    bid = batch["id"]
    rows, offset = [], 0
    while True:
        page = call("GET", f"/api/batches/{bid}/records?limit=500&offset={offset}")
        rows += page["rows"]
        offset += 500
        if not page["rows"] or len(rows) >= page["total"]:
            break
    # The details of every record are worked out here, with the app's own code and saved results, instead of asking
    # the server two thousand times. It gives exactly what the server would send, in seconds instead of minutes.
    local = LOCAL.get(bid) if LOCAL is not None else None
    if local is not None and not local.scored:
        local = None
    details = {}
    for row in rows:
        row.pop("proposal", None)
        detail = LOCAL.detail(local, row["record_id"]) if local is not None else call("GET", f"/api/batches/{bid}/records/{urllib.request.quote(row['record_id'], safe='')}")
        detail.pop("proposal", None)
        details[row["record_id"]] = detail
    mine = [r for r in runs_list if r["batch_id"] == bid and not r.get("archived") and r["status"] != "running"]
    last_review = next((r for r in mine if r["kind"] == "review"), None)
    question = next((r for r in mine if r["kind"] == "question" and last_review and r["started_at"] >= last_review["started_at"]), None)
    keep = [r for r in (question, last_review) if r]
    # Proposals and the parts request go out undecided: every visitor starts with the list as the team drafted it.
    proposals = call("GET", f"/api/batches/{bid}/proposals")
    for p in proposals:
        p.update(status="pending", decided_at=None, decided_by=None, decision_note=None, work_order_id=None)
    requests = call("GET", f"/api/parts-requests?batch_id={bid}")
    for r in requests:
        r.update(status="pending", decided_at=None, decision_note=None)
    view = {k: v for k, v in batch.items() if k not in ("proposals", "active_run")}
    return {"batch": view, "rows": rows, "details": details, "proposals": proposals, "requests": requests,
            "runs_list": keep, "runs": {r["id"]: call("GET", f"/api/agent/runs/{r['id']}") for r in keep}}


def rename_batch(data: dict, new_id: str) -> dict:
    """Give a file a fixed, readable address in the replay, wherever its ID appears."""
    old = data["batch"]["id"]
    return json.loads(json.dumps(data).replace(json.dumps(old)[1:-1], new_id)) if old != new_id else data


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def copy_pages(build: str) -> None:
    """The dashboard's own pages and scripts, with the stand-in for the server in place of js/api.js."""
    shutil.copy2(WEB / "index.html", OUT / "index.html")
    shutil.copy2(WEB / "styles.css", OUT / "styles.css")
    if (OUT / "js").exists():
        shutil.rmtree(OUT / "js")
    shutil.copytree(WEB / "js", OUT / "js")
    (OUT / "js" / "api.js").write_text(STAND_IN.read_text(encoding="utf-8").replace("__BUILD__", build), encoding="utf-8", newline="\n")
    (OUT / ".nojekyll").write_text("", encoding="utf-8")            # GitHub Pages: serve the files as they are
    # A hosting tool may leave a local token file next to the pages when the folder is linked to a project.
    (OUT / ".vercelignore").write_text("\n".join([".env*", ".gitignore", ""]), encoding="utf-8")


def main() -> None:
    global BASE, LOCAL
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--url", default=BASE, help="where the app is running")
    parser.add_argument("--data-dir", type=Path, default=None, help="the running app's data folder, if it is not the default one")
    parser.add_argument("--review", action="store_true", help="review the sample file first if it has not been reviewed yet (uses the agents)")
    parser.add_argument("--examples", action="store_true", help="run the four single-record examples first (uses the agents; with a key this costs a few cents)")
    parser.add_argument("--keep-examples", action="store_true", help="leave the example files in the app's workspace afterwards")
    parser.add_argument("--web-only", action="store_true", help="copy the dashboard's pages and scripts again, keeping the recorded data")
    args = parser.parse_args()
    BASE = args.url.rstrip("/")

    if args.web_only:
        # Only the pages and scripts changed: copy them again and keep the recorded data as it is.
        build = json.loads((OUT / "data" / "core.json").read_text(encoding="utf-8"))["build"]
        copy_pages(build)
        print(f"Pages and scripts refreshed in {OUT} (data of build {build} kept).")
        return
    health = call("GET", "/api/health")
    print(f"App reachable: model {health['model']['version']}, agents: {health['agent']['mode']}")
    if args.review and not call("GET", f"/api/batches/{SAMPLE}")["scored"]:
        run = review(SAMPLE, list_size=25)
        print(f"  reviewed the sample file: {run['status']}, {run['mode']}, {len(run['proposals'])} proposals, ${run['cost_usd']:.4f}")
    if args.examples:
        record_examples()
    LOCAL = local_batches(args.data_dir)
    batches = call("GET", "/api/batches")
    runs_list = call("GET", "/api/agent/runs?limit=200")
    by_aircraft = {values["Aircraft_ID"]: slug for slug, values in EXAMPLES.items()}

    exported, examples, made_here = [], {}, []
    sample = next(b for b in batches if b["id"] == SAMPLE)
    if not sample["scored"]:
        raise SystemExit("The sample file has not been reviewed yet. Review it in the dashboard, or run this again with --review.")
    data = export_batch(sample, runs_list)
    exported.append(data)
    print(f"  sample: {len(data['rows'])} records, {len(data['proposals'])} proposals, {len(data['requests'])} parts request(s), {len(data['runs'])} run(s)")
    for b in sorted(batches, key=lambda b: b["created_at"], reverse=True):       # the latest recording of each example
        slug = by_aircraft.get(b["name"].replace("Single record · ", "")) if b["source"] == "manual" else None
        if not slug or slug in examples.values() or not b["scored"] and not any(r["batch_id"] == b["id"] for r in runs_list):
            continue
        data = rename_batch(export_batch(b, runs_list), slug)
        exported.append(data)
        examples[EXAMPLES[slug]["Aircraft_ID"]] = slug
        made_here.append(b["id"])
        print(f"  {slug}: {b['name']}, {len(data['proposals'])} proposal(s), {len(data['runs'])} run(s)")
    if len(examples) < len(EXAMPLES):
        print(f"  note: only {len(examples)} of {len(EXAMPLES)} single-record examples are recorded. Run with --examples to record them.")

    # ---- the site
    if OUT.exists():
        for item in OUT.iterdir():
            if item.name not in (".vercel", ".git"):                # keep the link to a hosting project
                shutil.rmtree(item) if item.is_dir() else item.unlink()
    OUT.mkdir(parents=True, exist_ok=True)
    build = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    copy_pages(build)

    # What the replay says ran its reviews comes from the recorded runs themselves, not from how the app happened
    # to be configured at the time: Claude only if every recorded run was decided by Claude from start to finish.
    recorded = [r for d in exported for r in d["runs_list"] if r["kind"] == "review"]
    modes = {r["mode"] for r in recorded}
    if modes == {"claude"}:
        health["agent"].update(mode="claude", model=recorded[0]["model"], reason=None)
    elif modes == {"built-in planner"}:
        health["agent"].update(mode="offline", model="built-in planner", reason=None)
    else:
        health["agent"].update(mode="mixed", model="Claude, then built-in planner", reason=None)
    print(f"  recorded reviews were decided by: {', '.join(sorted(modes))}")
    health["agent"]["spent_today_usd"] = 0
    health["demo_reset_minutes"] = None
    core = {"build": build, "health": health, "meta": call("GET", "/api/meta"), "batches": [d["batch"] for d in exported],
            "proposals": [p for d in exported for p in d["proposals"]], "requests": [r for d in exported for r in d["requests"]],
            "runs": sorted((r for d in exported for r in d["runs_list"]), key=lambda r: r["started_at"], reverse=True), "examples": examples}
    write(OUT / "data" / "core.json", core)
    write(OUT / "data" / "history.json", call("GET", "/api/history"))
    for d in exported:
        bid = d["batch"]["id"]
        for i, row in enumerate(d["rows"]):
            row["chunk"] = i // CHUNK
        write(OUT / "data" / "rows" / f"{bid}.json", d["rows"])
        for c in range((len(d["rows"]) + CHUNK - 1) // CHUNK):
            write(OUT / "data" / "records" / bid / f"{c}.json", {r["record_id"]: d["details"][r["record_id"]] for r in d["rows"][c * CHUNK:(c + 1) * CHUNK]})
        for run_id, run in d["runs"].items():
            write(OUT / "data" / "runs" / f"{run_id}.json", run)
    size = sum(p.stat().st_size for p in (OUT / "data").rglob("*") if p.is_file())
    print(f"Built {OUT} (build {build}): {len(exported)} file(s), data {size / 1e6:.1f} MB.")

    if args.examples and not args.keep_examples:
        for bid in made_here:
            call("DELETE", f"/api/batches/{bid}")
        print("  The example files were removed from the app's workspace again.")


if __name__ == "__main__":
    main()
