# Aerion

**A team of AI agents that turns actuator failure predictions into a reviewed maintenance action list.**

Entry for the Zyrelyx Global AI Hackathon, December 2026. The subject is one component of one aircraft type: the hydraulic retraction actuator of the Boeing 787 nose landing gear.

**Recorded replay, no install:** https://aerion-henna.vercel.app shows reviews that were run for real and then recorded step by step: Claude Sonnet 5.5 decided each agent's steps and wrote the summaries, and the trained model made the predictions. It is a static copy: approvals stay in the visitor's browser, and new reviews, uploads and questions need the full app below.

| | |
|---|---|
| **User** | The fleet maintenance planning manager |
| **Their problem** | Thousands of diagnostic records, limited hangar slots, limited spare parts, limited time to read anything |
| **The decision Aerion supports** | Which actuators to repair, inspect or re-test now, and in what order |
| **How** | A team of four agents. An orchestrator hands the work out. The Risk agent checks the records and runs a trained failure model. The Stock agent checks which repairs have a spare part. The Supply agent requests the missing parts, with delivery times. The planner approves or rejects every action and the parts request. |
| **What is simulated** | The data, the work orders, the spare-parts stock and the supply department. Aerion has no access to an operator's records, so its data comes from a fleet simulator in this repository (`aerion/ml/simulate.py`), and the stock is a labelled stand-in that can be changed from the Demo menu. Approving creates a work order inside Aerion only. No aircraft, maintenance or inventory system is contacted, and nothing is ever ordered. |

---

## Run it

### 1. What you need

- **Docker Desktop** (or Docker Engine with the Compose plugin), version 24 or newer.
- **Nothing else to try it.** With no API key the agents run with their built-in planners, at no cost. The dashboard, the model, the tools, the approvals and the activity log all work.
- **Optional: an Anthropic API key**, to let Claude (Sonnet 5.5 by default) decide each agent's steps and write the summaries. This needs internet access to `api.anthropic.com`. No other external service is used.

### 2. Configure (optional)

Skip this step to run without a key.

```bash
cp .env.example .env
```

Then open `.env` and put the key after `ANTHROPIC_API_KEY=`. The file is ignored by Git.

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty | The key for Claude. Empty means the built-in planners are used. |
| `AERION_AGENT_MODE` | `auto` | `auto` uses Claude when a key is set. `offline` never calls Claude. |
| `AERION_MODEL` | `claude-sonnet-5-5` | The Claude model the agents use. |
| `AERION_EFFORT` | `medium` | How much the model thinks: `low`, `medium` or `high`. |
| `AERION_DAILY_USD_LIMIT` | `10` | Claude spend allowed per day. After that the built-in planners take over. |
| `AERION_RUN_USD_LIMIT` | `0.50` | Claude spend allowed for one run, shared by the whole team. |
| `AERION_PUBLISHED_PORT` | `8787` | The port on your machine. |
| `AERION_DEMO_RESET_MINUTES` | `0` | For a hosted copy that many people share: restore the starting state after this long unused. `0` is off. |

Two more settings exist for tuning and are not in the Compose file: `AERION_MAX_STEPS` (default 12 decisions per run) and `AERION_PLANNER_PACE_MS` (default 450, the pause between the built-in planner's steps so they can be followed on screen; the planner itself answers instantly).

**What a run costs with a key** (measured on 3 Dec 2026, Sonnet 5.5, medium effort, the 2,000-record sample; these are the runs the recorded replay shows):

| Run | Tool calls | Time | Cost |
|---|---|---|---|
| Review by the whole team, 25-action list, stock short | 11 | 40 s | $0.06 |
| One typed record that needs a repair, reviewed by the whole team | 7 | 15 s | $0.02 |
| One typed record with a reading missing | 4 | 13 s | $0.01 |
| One typed record that needs nothing | 3 | 7 s | $0.01 |

Tools return short summaries, never the records themselves, and the system prompt and tool list are fixed and cached, so each request to Claude is small: 70% of the input of the team review above was read from the prompt cache. The four agents share one spend limit per run, checked before every paid call. Every run's tokens and cost are shown in the **Agent activity log**.

### 3. Build and start

```bash
docker compose up --build
```

To stop it:

```bash
docker compose down
```

### 4. Open the dashboard

**http://localhost:8787**

No login. The interactive API documentation is at http://localhost:8787/docs.

### 5. Check that everything works

A command-line check of the model, the tools, the agent and the approvals (no key needed, a few seconds):

```bash
docker compose exec aerion python -m aerion.selfcheck
```

With a key in `.env`, this also sends one tiny request to Claude to prove the key works (well under one cent):

```bash
docker compose exec aerion python -m aerion.selfcheck --claude
```

Then in the dashboard:

1. The start screen asks **"Which aircraft get this week's hangar slots?"**. On its right, a short example of a review plays in a loop, so you can see what the team does before you start. Click **Start the review** in the **Use the sample fleet file** card. The file holds 2,000 diagnostic records, one per aircraft. The review starts at once (a file that was reviewed before opens on a replay of its last review instead, and the button then reads *Watch the team review it*).
2. **Watch the team work.** The screen has two layers that move together. Above, the planner, the orchestrator, the Risk, Stock and Supply agents and the failure model are boxes joined by wires. Every message of the run travels along its wire as an arrow from the sender to the receiver, with a small label of what is being sent: the task, the tool call (`run_failure_model`, `check_stock`, ...), the result coming back, the report, the summary. Below, the same messages change your fleet: every aircraft is a dot, the failure model colours and ranks them, the 25 most urgent move onto this week's list, spare parts come off the shelf, and the missing ones are requested from the supply department. **The conversation** on the right lists every message with what came back. Nothing is scripted: each message is a logged step of the run, and each dot is a record of the file (point at one to see which aircraft it is and its risk).
   Under the picture are **Pause**, **next message**, the speed, and a bar with one segment per message. **Every step and tool call** underneath shows the exact inputs and outputs.
3. The result reads **"176 of 2,000 actuators are likely to fail within 30 days"**, with 25 actions and one parts request waiting for a decision. The built-in planner fills the list with 22 repairs and keeps 3 places for repeat tests on records that could not be scored; with a key, Claude chooses for itself, and in the recorded replay it proposed 25 repairs. **Watch the team at work** at the top replays the review: there you can also step back, click any message or any segment of the bar to jump to it, click an agent to pick out its messages, and click a dot to open that aircraft's record.
4. Click an aircraft in the list to see why: the risk, the readings compared with a new actuator, what adds to the risk, and how similar records ended in the training data. **Suggested next step** in that panel opens the planner's steps for that action: what to do, by when, and why. The steps are written by fixed rules from the model's own result, not generated.
   At the top of the panel is a **hologram** of the Boeing 787 and its nose landing gear. It is drawn from this record's own readings: the retraction actuator is coloured by the risk level, fluid drips at the seal when the leakage reading is high, and the gear swings slower than the outline of a new actuator when the operation time is slow. **Aircraft** and **Actuator** switch between the whole aircraft and the close-up, **Enlarge** opens it in a window, and it can be dragged and zoomed. It is an illustration on a Boeing 787-8 outline, not a scan, and says so.
5. Click **Decide** on an action. A small window shows three facts (the risk, why, and where the spare part comes from) and two buttons. **Approve** creates a simulated work order `WO-SIM-0001`, which appears under **Work orders**. **Reject** asks **Are you sure?** once, says what it means (no work order, and the risk the aircraft stays at), and then rejects; no reason is asked. *Approve all* asks first and says how many repairs have no part yet. Nothing is created before you approve.
   **A decision can be changed.** Every decided row has a **Change** link. Changing an approval to a rejection cancels its work order (it stays on the Work orders page, marked *Cancelled*) and gives the spare part back; changing a rejection to an approval creates a new work order. The parts request is decided and changed the same way.
   Then click **Decide** on the parts request above the list: it shows what the Supply agent asks for, from where, in how many days, and which parts would arrive after the repair is due.
6. Open **Model and log**, then **Agent activity log**, and click the run. Every decision and every tool call is there with its exact input and output.
7. **A failed model call.** Open **Demo** in the top bar, switch on *Simulate a model outage*, go back to **Review** and click *Prepare the list again* under the action list. The picture shows the failure model not answering, the page then says the review could not be completed, nothing is proposed and no prediction is invented. Click *Switch the failure model back on*, then *Try again*: it recovers.
   **Other stock situations**, also under **Demo**: *Plenty* (every repair has a part, so the orchestrator does not call the Supply agent), *Short* (the default: 12 in the hangar store, 8 in the central warehouse in 2 days, the supplier in 14 days), *None anywhere* (the gap is filed as a backorder with no delivery date, not hidden), and *Simulate a stock system outage* (the Stock agent reports the failure and nothing is assumed about parts). Reset the file and review again to see each one.
8. **Your own data.** Click **All files** to return to the start. Download the 30-record sample from the link under the upload box and upload it: the team starts on it at once.
9. **One aircraft.** Click **Check a single record**, pick an example or type the readings of one test, and click **Review this record**. It is stored as a file with one record and goes through exactly the same team, the same picture and the same approval. The result page then shows that aircraft: *Worn actuator* gives a repair with its spare part, *Healthy actuator* gives "no action is needed", *Leakage reading missing* still gets a prediction, marked as reduced confidence, with a repeat test proposed, and *Both key readings missing* gets no prediction and a proposed repeat test.

Under the action list, **See all 2,000 records** opens the full table with filters, search and record selection. Links can be shared: `#review/sample` opens a file, `#review/sample/DX-40260` opens one record in it.

---

## How it is built

```mermaid
flowchart LR
  U([Planner]) -->|clicks, uploads, approves| D[Dashboard<br/>HTML, CSS, JavaScript]
  D -->|JSON over HTTP| A[API server<br/>FastAPI]
  subgraph one Docker container
    A --> O[Orchestrator]
    O -->|hands over| R[Risk agent]
    O -->|hands over| K[Stock agent]
    O -->|hands over| Y[Supply agent]
    R --> M[Failure model<br/>with its fitted preprocessing]
    R --> B[Batches of records<br/>schema checks]
    R --> Q[Proposals]
    K --> W[Simulated<br/>spare-parts store]
    Y --> W
    Y --> PR[Parts request]
    A --> S[(SQLite<br/>runs, steps, proposals,<br/>parts requests, work orders)]
    O --> S
  end
  O -. each agent's next step .-> C[Claude Sonnet 5.5<br/>Anthropic API]
  O -. or .-> P[Built-in planners<br/>no key, no cost]
  SIM[Fleet simulator] -->|history and review file| T[Training run]
  T -->|model bundle and reference numbers| M
```

**The data flow for one review**

1. The planner loads a file and clicks *Review records*. The dashboard sends the batch, the list size, any selected records and what is on screen.
2. The server starts a run. The **orchestrator** has three tools, one per specialist. Calling one runs that specialist to the end and returns its short report and the facts. The orchestrator never sees records or stock itself.
3. It hands the records to the **Risk agent**, which checks the data, runs the failure model and files the proposed actions. If the model call fails, the orchestrator stops there and reports it.
4. If repairs were proposed, it asks the **Stock agent**, which reads the store and sets the free units aside for the most urgent repairs.
5. If repairs are left without a part, it asks the **Supply agent**, which reads the sources and their delivery times and files one request, fastest source first. Each part is compared with the date its repair is due.
6. The orchestrator writes the summary. Every step is logged with the agent that took it, its input, output, duration and any error.
7. The actions and the parts request wait in the dashboard. Only the planner's approval creates a (simulated) work order.

Each agent is one conversation with its own prompt and its own tools, run by the same loop. With a key, Claude decides each agent's next step; without one, or after Claude fails, a small rule-based planner plays that agent with the same tools.

### The tools each agent can call

| Agent | Tool | What it does |
|---|---|---|
| Orchestrator | `assign_risk_agent`, `assign_stock_agent`, `assign_supply_agent` | Runs that specialist and returns its report and facts |
| Risk agent | `check_records` | Reports data quality: complete records, missing or unusable readings, records that cannot be scored |
| | `run_failure_model` | Runs the trained model with its fitted preprocessing and returns counts by risk level and the highest-risk records |
| | `list_records` | Lists scored records, highest risk first, by level or with missing readings |
| | `get_record` | Everything about one record: readings against a new actuator, what drives the risk, history of similar records, and the planner's steps for the suggested action |
| | `get_model_track_record` | The model's validation results and limits |
| | `propose_actions` | Files proposed actions for approval. It executes nothing. |
| Stock agent | `check_stock` | Units in the hangar store, units set aside for approved work orders, units free, repairs waiting for a part |
| | `reserve_parts` | Sets the free units aside for the most urgent repairs and marks the ones left without a part |
| Supply agent | `get_supply_options` | The sources, what each has and how many days it takes, and when the repairs are due |
| | `request_parts` | Files one request, checked against what the sources really have. It orders nothing. |

An agent can call nothing outside its own list. No agent can approve, create a work order, order a part, or reach any batch except the one the run was started on. A question in the dashboard is answered by the Risk agent alone.

### Design choices

- **The model is the only source of predictions.** If the model call fails, the tool returns an error and the agent is told there are no predictions. It reports that and stops. This is tested.
- **Records stay on the server.** Tools return short summaries, not the 2,000 records, so each request to Claude is small. The system prompt and tool list are fixed and cached, so later steps re-read them at a fraction of the price.
- **A hand-written loop instead of the SDK's tool runner**, so that each step is logged as it happens, the spend limit is checked before each paid call, and the same loop runs against the built-in planner and against scripted replies in the tests.
- **Claude can fail without stopping the planner's work.** A rejected key, no internet, a rate limit, a refusal, a cut-off reply or a reached spend limit hands the run to the built-in planner, which continues from the tool results already in hand. The log says what happened.
- **Missing inputs are reported, not hidden.** A missing reading still gets a prediction, marked as reduced confidence. A record missing both key readings gets no prediction at all, and the suggested step is to repeat the test.
- **Human approval is the only way anything is executed**, and what is executed is simulated. A rejection is confirmed once and creates nothing. A decision can be changed later: the work order is then cancelled or created to match, and a cancelled order stays on record.
- **A failed stock check is treated like a failed model call.** The tool returns an error, the Stock agent says the stock could not be checked, the repairs stay on the list with their part status unknown, and no stock number or delivery time is assumed.
- **The spare-parts stock is a stand-in, and says so.** `aerion/stock.py` holds a small simulated store with three sources and their delivery times. It is labelled "simulated" wherever it appears, and its only purpose is to show the planning decision the predictions lead to: a repair needs a part as well as a slot.
- **Uploaded text cannot make the agent act.** Record IDs and aircraft names from a file are data. Even if one contained instructions, the agent has no tool that approves or executes, and the dashboard shows every such value as plain text.
- **Numbers on screen come from the training run, not from the page.** The landing page's example, the thresholds and the track record are read from the reference file written next to the model, so they cannot drift from what the model does.

`docs/ARCHITECTURE.md` goes through the same system component by component: the loop, the failure paths, the store, concurrency, and what would change at a larger scale.

### The data

Aerion has no access to an operator's maintenance records, so its data is generated by `aerion/ml/simulate.py` from a small physical story. Every actuator carries a hidden wear level. Each week of flying adds to it: more flight cycles, a hotter climate and a harsher fluid grade wear it faster, and every unit has its own pace. A weekly diagnostic test measures actuation time, internal leakage and pressure variation, which rise with wear, slowly at first and fast near the end, and each test is run with its own reference settings that scale the raw readings. When wear runs out, the unit fails in service and a new one is fitted. A record is a Yes when its unit failed within 30 days of that test. About 4% of each sensor reading is blank.

Two files come out of it, from one seed, so they can be rebuilt exactly:

- `data/fleet_history.csv`: 120 aircraft, one test a week for two years, 12,480 labelled records. The model is trained and validated on it.
- `data/review_queue.csv`: 2,000 other aircraft, one test each, no answers. This is the sample file the app starts with. Its answers are kept apart in `data/review_answers.csv` and are used only to report how the model did.

The numbers are invented. They are not measurements, limits or guidance for any real aircraft.

### The model

- 75% logistic regression with squared and pairwise terms, 25% small gradient-boosted trees (LightGBM) that are not allowed to lower the risk when a wear reading rises.
- The key step is dividing the raw readings by the reference settings of each test. `docs/MODEL.md` explains it in plain English.
- Checked on aircraft the model never saw (5 folds, 4 repeats): **F1 70.6, precision 62.8%, recall 80.5%, accuracy 94.7%**.
- Counted per failure: **227 of 236 failing units were flagged in their final 30 days**, typically 5 weeks ahead.
- Checked once more on the review file, a separate fleet that took no part in training or in choosing the cut-off: it flags 176 of 2,000 records and catches 98 of the 131 real failures, with 78 false alarms (F1 63.8).
- The app loads the saved model and reproduces what the training run recorded for the sample file exactly. A test checks this.
- The **Model and log** page replays all of it week by week against what happened next. `docs/model_report.md` has every number of the last training run.

### Tests

```bash
pip install -r requirements.txt
python -m pytest tests -q
```

140 tests, none of which needs an API key or spends anything. They cover the input checks (wrong columns, semicolon files, decimal commas, non-numbers, out-of-range values), the model service, every tool, the agent loop end to end, the team of agents in each stock situation (short, plenty, none anywhere, stock system down, model down), approvals, changed decisions and their work orders, parts requests, one typed record going through the team, the HTTP API, the simulator (same seed, same fleet; every value inside the schema; labels that match the failures), the pieces of the training run, and the numbers quoted in this page against what the training run measured. The Claude integration is tested by pointing the real Anthropic SDK at a fake endpoint, which checks the exact request the app sends and how it reads the replies. The tests take their expected numbers from the artifacts, so they keep holding when the data is generated again and the model retrained.

GitHub Actions runs the suite and the self-check on every push. A second job builds the Docker image, starts it and runs the self-check inside the container (`.github/workflows/tests.yml`).

### Run without Docker

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt      # Windows; on macOS or Linux use .venv/bin/pip
.venv\Scripts\python -m aerion --open
```

On Windows you can also double-click `run_dashboard.bat`.

### Rebuild the data, the model and the app's files

```bash
python -m aerion.ml.simulate       # writes data/: the fleet history, the review file and its answers
python -m aerion.ml.train          # validates, trains, writes aerion/artifacts/ and docs/model_report.md
```

### Put it online

`docs/DEPLOY.md` has the steps. In short:

- **The full app** runs anywhere a Docker image runs. The image listens on the `PORT` its host sets. `render.yaml` is a one-click Blueprint for Render, and the same image works on Railway, Fly.io, Cloud Run and Hugging Face Spaces. A hosted copy has no login and one shared workspace, so set `AERION_DEMO_RESET_MINUTES` and keep the spend limits low if you give it a key.
- **A recorded replay** runs on any static host. `python replay/build.py --review --examples` records real reviews from a running app and writes a static copy of the dashboard that replays them, with approvals kept in the visitor's browser. The copy at https://aerion-henna.vercel.app was deployed this way with the Vercel CLI, and `.github/workflows/replay.yml` can build and publish one with GitHub Pages.

---

## Limits

- Each prediction uses one diagnostic record, not the actuator's history. Readings four and six weeks before a failure look alike, so about one Yes in three is early.
- A Yes is a reason to review, not a confirmed failure. A No is not a guarantee.
- The data is simulated, so the scores say how the pipeline behaves, not how it would do on a real fleet. Used on real records, the model would have to be retrained and validated on them first.
- Work orders, the spare-parts stock and the supply department are simulated. Nothing here is connected to a real maintenance or inventory system.
- This is not guidance for real aircraft maintenance. Aerion is an independent project and is not affiliated with or endorsed by Boeing or any operator; the aircraft type is named only to say what kind of component the simulated data describes.

## Folders

| Path | Contents |
|---|---|
| `aerion/` | The app: `api.py` (server), `services.py`, `model.py`, `schema.py`, `batches.py`, `store.py`, `stock.py` (the simulated spare-parts supply), and `agent/` (`team.py` for the orchestrator and its hand-overs, `tools.py`, `loop.py`, `llm.py` for Claude and the built-in planners, `prompts.py`) |
| `aerion/ml/` | From data to saved model: `simulate.py` (the fleet simulator), `features.py`, `models.py`, `validation.py`, `train.py` |
| `aerion/web/` | The dashboard: `js/review.js` (the start page, the result and the decisions), `js/team.js` (the animated team screen), `js/holo.js` (the hologram), `js/check.js` (the single-record form), `js/track.js` (the model's track record) |
| `aerion/artifacts/` | The trained model with its fitted preprocessing, reference numbers, the track-record data and the sample records |
| `data/` | The generated fleet history, the review file and its answers |
| `tests/` | The test suite |
| `docs/` | `ARCHITECTURE.md`, `MODEL.md`, `DEPLOY.md`, and `model_report.md` from the last training run |
| `replay/` | Builds the recorded replay: `build.py` records reviews from the running app and writes a static site whose `api.js` answers from those recordings |
| `Dockerfile`, `docker-compose.yml`, `.env.example`, `render.yaml` | Packaging and deployment |
| `.github/workflows/` | `tests.yml` (tests and Docker check on every push) and `replay.yml` (publishes the recorded replay) |
