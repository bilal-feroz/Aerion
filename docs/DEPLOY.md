# Putting Aerion online

There are two things to put online, and they suit different hosts.

| | The full app | The recorded replay |
|---|---|---|
| What runs | The server, the model and the agents | Static files only |
| What a visitor can do | Everything: review, upload, type a record, ask, approve | Watch recorded reviews, open every record, approve and reject (kept in their browser) |
| Needs | A host that runs a Docker image; 512 MB of memory is enough | Any static host |
| Cost | A free tier is enough without a key | None |
| Good for | People who want to try it | A link that is always up and loads at once |

## The full app

The image is self-contained: the app, the trained model and the dashboard. It listens on the `PORT` its host
sets, and on 8787 when none is set. It needs no database server and no build step beyond `docker build`.

### Render

`render.yaml` is a Blueprint.

1. In the Render dashboard choose **New → Blueprint** and pick this repository.
2. Render asks once for `ANTHROPIC_API_KEY`. Leave it empty to run on the built-in planners, which need no key.
3. The service builds from the `Dockerfile` and is checked at `/api/health`.

The Blueprint sets `AERION_DEMO_RESET_MINUTES=30`, a daily spend limit of $2 and a run limit of $0.25. On the
free plan a service that has had no visitors for a while is stopped and takes about a minute to start again on
the next visit.

### Hugging Face Spaces

Create a Space with the **Docker** SDK and push this repository to it. A Space reads its settings from the top
of its own `README.md`, so add this header there (the Space's copy only):

```yaml
---
title: Aerion
sdk: docker
app_port: 8787
---
```

The image already runs as user 1000, which is what Spaces expects. Add `ANTHROPIC_API_KEY` as a secret in the
Space's settings if you want Claude to drive the agents, and `AERION_DEMO_RESET_MINUTES` as a variable.

### Any other Docker host

```bash
docker build -t aerion .
docker run -p 8787:8787 -e AERION_DEMO_RESET_MINUTES=30 aerion
```

Railway, Fly.io and Cloud Run build the same `Dockerfile`. Point the host's health check at `/api/health`.

| Setting | For a hosted copy |
|---|---|
| `PORT` | Set by most hosts. The app listens on it. |
| `ANTHROPIC_API_KEY` | Optional. Without it the built-in planners run the team at no cost. |
| `AERION_DAILY_USD_LIMIT`, `AERION_RUN_USD_LIMIT` | Keep them low if you give a public copy a key. When a limit is reached the planners take over. |
| `AERION_DEMO_RESET_MINUTES` | Set it. See below. |
| `AERION_DATA_DIR` | `/data` in the image. Mount a volume there to keep the activity log and uploads across restarts; without one they start empty each time, which suits a demo. |

### A hosted copy is one shared workspace

Aerion is built as one planner's workstation and has no login. Online, every visitor therefore works in the
same workspace: the next one would find the last one's decisions, their uploaded files, or a simulated outage
still switched on.

With `AERION_DEMO_RESET_MINUTES` set, the workspace goes back to its starting state once nobody has used it for
that long: the failure model and the stock system switched on, the default stock, the sample file unreviewed,
other files removed. It never happens while a review is running, and an open tab that is only polling for
status does not count as use. Past runs stay in the activity log.

Anyone can also do it by hand: **Demo → Reset this file**.

## The recorded replay

`replay/build.py` records what the real app produced and writes `replay/site/`, a copy of the dashboard whose
`js/api.js` answers from the recordings. Every step it shows was a real step of a real run.

```bash
python -m aerion                                  # in one terminal
python replay/build.py --review --examples        # in another: reviews the sample file and the four examples, then builds
```

With no key the reviews are run by the built-in planners. With a key in `.env` they are run by Claude and the
replay shows Claude's own steps and summaries; recording the sample file and the four examples cost about 11
cents in all. The replay says on screen which of the two decided the steps, and it takes that from the recorded
runs themselves, so it cannot claim a language model that did not run.

### GitHub Pages

`.github/workflows/replay.yml` does the whole thing in GitHub Actions: it starts the app, records the reviews
with the built-in planners and publishes the result.

1. In the repository choose **Settings → Pages** and set **Source** to **GitHub Actions**.
2. Open **Actions → replay → Run workflow**.

The replay is then at `https://<user>.github.io/<repository>/`.

### Vercel

The copy at https://aerion-henna.vercel.app is deployed like this, from the built folder:

```bash
cd replay/site
vercel link --yes --project aerion      # once: creates the project and links this folder to it
vercel git disconnect --yes             # once: see below
vercel deploy --prod --yes              # every time the replay has been rebuilt
```

Two things `vercel link` does on its own are worth undoing:

- **It connects the GitHub repository to the project.** Every push would then make Vercel build the repository,
  which has no page at its root, and put that in place of the replay. The replay is built on your machine from
  a running app, so the project should only ever receive `replay/site/`. `vercel git disconnect` turns the
  automatic builds off.
- **It writes a `.env.local` with a token into the folder.** A static site has no use for it. `replay/build.py`
  clears the folder on every build, keeping only the `.vercel` link, and writes a `.vercelignore` so that no
  such file is ever uploaded.

### Netlify or any other static host

Upload the `replay/site/` folder as it is. All addresses inside the replay are relative, so it works at the root
of a domain or in a sub-folder.

## Before sharing a link

- Open it in a private browser window, so nothing cached or signed-in is helping.
- On the full app, run one review to the end and approve one action.
- If the copy has a key, open **Model and log → Agent activity log** and check what that run cost.
