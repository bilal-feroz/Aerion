# Architecture

How Aerion is put together, component by component, and why. The README has the overview; this page is for
someone reading the code.

## One process, four layers

```
browser ── JSON over HTTP ──► api.py ──► services.py ──► agent/   (team.py → loop.py → tools.py, llm.py)
   ▲                             │            │
   └── static files (web/) ◄─────┘            ├──► model.py     the trained model, loaded once
                                              ├──► batches.py   files of records, their checks and results
                                              ├──► stock.py     the simulated spare-parts supply
                                              └──► store.py     SQLite: runs, steps, proposals, work orders, parts requests
```

| Layer | File | Responsibility |
|---|---|---|
| Web | `aerion/api.py` | Routes, request models, error mapping. No logic of its own. Serves the dashboard as static files. |
| Services | `aerion/services.py` | Everything a request needs, built once at start-up. Validates a request, starts a run, applies a decision. |
| Agents | `aerion/agent/` | The loop, the team, the tools, the prompts, and who decides the next step (Claude or a planner). |
| Domain | `model.py`, `batches.py`, `schema.py`, `stock.py`, `store.py` | The model service, the records, the input checks, the stock stand-in, persistence. |

The dashboard (`aerion/web/`) is plain HTML, CSS and JavaScript modules. There is no build step and no framework:
the browser loads `js/main.js`, which routes on the address (`#review/sample/DX-40260`) and draws each page from
the API's answers.

## A review, step by step

1. `POST /api/agent/runs` reaches `Services.start_run`. It checks the request (the batch exists, the kind is known,
   the question is not too long, the selected records are in the batch), then, under one lock, checks that no run
   is active on that batch and creates the run row. A second start on the same batch gets a `409`.
2. The run works in its own thread. The request returns `202` with the run ID at once.
3. `team.run_review` gives the orchestrator its three tools, the hand-overs. Calling one runs that specialist's
   whole conversation through `loop.run` and returns `{agent, report, facts}`: a short report and a few facts
   read from the specialist's own tool results. The records never travel upwards.
4. Every decision and every tool call is written to the `steps` table as it happens, with the agent that took
   it. The dashboard polls `GET /api/agent/runs/{id}` and draws the conversation from those rows, which is why the
   team screen can follow a live run and replay a finished one with the same code.
5. The run always ends in a recorded state: `completed` with the orchestrator's summary, or `failed` with the
   error. A run found `running` when the server starts is marked failed, since it can never finish.

## The agent loop (`agent/loop.py`)

The loop is written by hand instead of using the SDK's tool runner, for three reasons: each step is logged as it
happens, the spend limit is checked before each paid call, and the same loop runs against the built-in planner
and against scripted replies in the tests.

- **Append-only conversation.** The system prompt and the tool list never change inside a run, and every
  assistant turn is sent back exactly as it was received, thinking blocks included. That is what the API
  requires, and it is also what makes the prompt cache hit.
- **All tool results of one turn go back in one message**, including the failed ones, marked `is_error`.
- **A reply that was cut off is never acted on.** `max_tokens` may leave an incomplete tool call, so the run is
  handed to the planner instead.
- **A step limit** ends a run that never finishes, with a message saying so.

### When Claude cannot be used

| What happens | What the loop does |
|---|---|
| The key is rejected, the model is not found, the network is down, a timeout, a rate limit, a 5xx | The SDK retries twice. Then the error becomes a plain sentence (`LLMError`), a notice is logged, and the built-in planner continues from the tool results already in hand. |
| A safety classifier declines the request | The request carries the server-side fallback, so the API retries it on the fallback model in the same call. A refusal that still comes back hands the run to the planner. |
| The reply cannot be parsed (a gateway page instead of JSON, say) | Same hand-over. The run does not fail. |
| The API rejects an optional request feature with a 400 | Only on the first request of a conversation: strict schemas, automatic caching and fallback are dropped for the rest of the process, once, and every later run says so in its log. Any other 400 (a low credit balance, say) is reported as the real error it is. |
| The run or the day reaches its spend limit | Checked before every paid call. The planner takes over; the tools run exactly as before. |

In a team review the budget and the hand-over are shared: once Claude has failed for one member, the remaining
members are played by their planners too, so a run never flips back and forth.

## Who decides the next step (`agent/llm.py`)

Three implementations return the same `Reply`, so the loop does not know which one it is talking to.

- `ClaudeLLM`: the Anthropic SDK. The system prompt is a cached block, the conversation is cached automatically,
  tools with inputs use strict schemas, and `effort` controls how much the model thinks. Thinking is adaptive on
  the current models, so no thinking parameter is sent, and no sampling parameter either.
- `OfflinePlanner` and the three team planners in `team.py`: fixed rules that read what the tools have already
  returned and pick the next call. They need no key and cost nothing, and they are also what a run falls back
  to. A planner that takes over mid-run ignores listings it did not ask for, so it always starts from the top of
  the ranking.
- `ScriptedLLM`: replays prepared replies in the tests.

## Tools (`agent/tools.py`)

- A tool reads or writes only the batch the run was started on. The agent never passes a batch ID, so it cannot
  reach another one.
- Each agent has its own list, and `execute` refuses anything outside it.
- A tool never raises into the loop. A failure becomes an error result with a message the agent can act on. Two
  failures carry an explicit instruction: `MODEL_UNAVAILABLE` (there are no predictions; estimate nothing) and
  `STOCK_UNAVAILABLE` (nothing is known about parts; assume nothing).
- Results are small summaries. `run_failure_model` on 2,000 records returns counts and the ten highest-risk
  records, a few kilobytes, and a test holds it to that.
- No tool executes anything. `propose_actions` and `request_parts` file proposals for a person.

## Persistence (`store.py`, `batches.py`)

SQLite, one file, opened once and guarded by a lock.

| Table | Holds |
|---|---|
| `runs` | One row per run: kind, batch, status, who decided (Claude, the planner, or both), tokens, cost, the final text |
| `steps` | Every model call, tool call and notice of a run, in order, with input, output, duration and the agent |
| `proposals` | Proposed actions and their decisions. A record keeps one open proposal: a new review replaces a pending one and never overrides a decision. |
| `work_orders` | Created only by an approval. A changed decision cancels the order; the row stays. |
| `parts_requests` | The Supply agent's request and its decision |
| `settings` | The simulated stock levels |

Uploaded files live next to it as `batches/<id>/records.csv` with their results, so a restart brings them back.

## Concurrency

- One lock in `Services` covers "check that no run is active, then act": starting a run, resetting a file and
  removing a file cannot interleave. A test starts eight reviews at the same instant and expects exactly one.
- A decision is applied inside the store's lock. A test races ten approvals and rejections of one proposal and
  expects at most one work order.
- LightGBM prediction is not guaranteed to be thread-safe, so the model scores under its own lock.

## The model as a service (`model.py`)

The bundle holds the fitted model with its fitted preprocessing and the cut-off chosen in validation; nothing
is refitted in the app. A missing or unreadable bundle does not stop the dashboard from starting: the model
reports itself unavailable and every prediction call raises `ModelUnavailable`, which callers must show and
may never replace with a guess.

Every explanation is computed from the model itself:

- **What adds to the risk**: the risk with one reading set back to a new actuator's value, for each of the
  three wear readings.
- **Reading levels**: how far a reading is from new towards its typical value in the last test before a failure.
- **What a risk has meant in time**: from history records whose next three months are known.
- **The planner's steps** for an action are written by fixed rules from those results. Nothing is generated.

## The training side (`aerion/ml/`)

`simulate.py` writes the data, `train.py` reads it through the same input checks as an upload, validates on
aircraft the model never saw, chooses the cut-off over resampled fleets, fits the final model and writes the
bundle, the reference numbers, the week-by-week track record and a report. `docs/MODEL.md` explains the model;
`docs/model_report.md` has the numbers of the last run.

## Safety and security

- **No tool can act.** Approval by a person is the only path to a work order, and work orders are simulated.
- **Uploaded text is data.** IDs and aircraft names are capped in length, shown as plain text in the dashboard,
  and reach the model only inside tool results. Even an instruction hidden in one has no tool to call.
- **Claude is used only with an explicit key.** A login profile on the host is never picked up, so the app cannot
  spend credits it was not given. The key lives in `.env`, which Git ignores.
- **Spend is capped twice**, per run and per day, and both are checked before a paid call is made.
- **Uploads are bounded**: 8 MB, 20,000 records, CSV only, every value checked against its allowed range.
- **There is no login.** Aerion is built as one planner's workstation. A hosted copy is therefore one shared
  workspace; `AERION_DEMO_RESET_MINUTES` restores its starting state once it has been left alone.

## What would change at a larger scale

The seams are already where the changes would go.

| Today | At scale | Where |
|---|---|---|
| SQLite in one file | PostgreSQL | `store.py` is the only module that knows SQL |
| A thread per run | A job queue with workers | `Services.start_run` hands `work()` to a thread; it would enqueue instead |
| Polling the run | Server-sent events | The steps are already rows written as they happen |
| One workspace | Accounts and per-team workspaces | Batches and runs already carry IDs; they would carry an owner |
| One component, one model | A model per component behind the same interface | `RiskModel` is the only thing the tools call |
| A simulated store | The operator's inventory and maintenance systems | `SimulatedStock` and the work-order rows are the two stand-ins |
