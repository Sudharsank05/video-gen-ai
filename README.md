# Firstcut

Type a scene, get a short video. A Python (FastAPI) app that runs on free Hugging Face ZeroGPU Spaces and deploys to Vercel with no database, no build step and no required settings.

## Run it

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which also installs Python if needed.

```bash
uv sync
uv run uvicorn app.main:app --reload --port 3000
```

Open http://localhost:3000, choose **Connect Hugging Face**, and paste a [read token](https://huggingface.co/settings/tokens). A free account is enough.

## What "free" gets you

Videos use the daily ZeroGPU quota of whoever's token is used. It resets 24 hours after first use.

| Account | GPU quota per day |
| --- | --- |
| Free | 5 minutes |
| PRO | 40 minutes |

These models use quota at double speed and reserve at least 2 minutes of it per video, so expect a few videos a day on a free account. The app shows the amount before you generate.

## Deploy to Vercel

```bash
vercel          # preview (a brand-new project's first deployment goes live)
vercel --prod   # live
```

Or push to GitHub and import the repository in Vercel. Nothing else is needed if visitors bring their own tokens.

### Let people use your token

Set both of these in Vercel under Settings > Environment Variables, then redeploy:

| Name | Value |
| --- | --- |
| `HF_TOKEN` | A read token from your account |
| `ACCESS_CODE` | A long random passphrase, e.g. from `openssl rand -base64 24` |

Anyone with the code can use up your daily quota. If only one of the two is set, shared access stays off. The app doesn't limit wrong guesses, so don't use a short code.

To try this locally, copy `.env.example` to `.env.local`, fill it in, and add `--env-file .env.local` to the `uvicorn` command.

## How it works

1. The page sends the scene to `/api/generate`, with the visitor's token or the access code.
2. Python checks both, submits the job to the model's Space, and returns a job ID. It doesn't store or log tokens.
3. The browser follows the job on the Space directly, so long queues don't hit Vercel's function time limit. Closing the tab cancels it.
4. Python reads the outcome in `/api/result`, and the browser saves the video in its own storage (IndexedDB).

| File | What it does |
| --- | --- |
| `app/main.py` | Page, API routes, access checks |
| `app/models.py` | The models, their inputs and quota costs, input validation |
| `app/spaces.py` | Talking to Hugging Face Spaces |
| `app/errors.py` | Clear messages for things that go wrong |
| `app/templates`, `app/static` | The page, its styles, and the plain JavaScript that browsers need for live progress |

## Models

Listed in `app/models.py`. They are Spaces run by other people, so one can go offline or change. To see which still work, without using quota:

```bash
uv run python scripts/check_spaces.py
```

To replace one, edit its entry: the Space ID, endpoint name, number of inputs, and `build_inputs`. Check each model's license before commercial use.

## Checks

```bash
uv run ruff check .
uv run pytest
```

The font is [Hanken Grotesk](https://fonts.google.com/specimen/Hanken+Grotesk), under the SIL Open Font License.
