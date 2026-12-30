"""The web app: one page and a small JSON API."""

import asyncio
import hmac
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import spaces
from .errors import AppError
from .models import ASPECTS, FREE_DAILY_QUOTA, MAX_PROMPT, MAX_SEED, MODELS, VideoModel, parse_params

HERE = Path(__file__).parent

# The page holds a Hugging Face token, so it may only talk to us and to Spaces.
CSP = "; ".join(
    (
        "default-src 'self'",
        "img-src 'self' data: blob:",
        "media-src 'self' blob:",
        "connect-src 'self' https://*.hf.space",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(HERE / "templates")


def new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=30, follow_redirects=True)


def shared_secrets() -> tuple[str, str] | None:
    """The site's own token and access code. Sharing stays off unless both are set."""
    token = os.environ.get("HF_TOKEN", "").strip()
    code = os.environ.get("ACCESS_CODE", "").strip()
    return (token, code) if token and code else None


def describe(m: VideoModel) -> dict:
    """What the page needs to know about a model, with every quota cost worked out ahead."""
    steps = range(m.steps.min, m.steps.max + 1) if m.steps else (0,)
    return {
        "id": m.id,
        "name": m.name,
        "summary": m.summary,
        "duration": vars(m.duration),
        "steps": vars(m.steps) if m.steps else None,
        "negativePrompt": m.negative_prompt,
        "costs": {
            a: [[m.quota_cost(a, d, s) for s in steps] for d in range(m.duration.min, m.duration.max + 1)]
            for a in ASPECTS
        },
    }


PAGE = {
    "models": [describe(m) for m in MODELS.values()],
    "freeQuota": FREE_DAILY_QUOTA,
    "maxSeed": MAX_SEED,
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(AppError)
async def app_error(_: Request, e: AppError):
    return JSONResponse({"code": e.code, "message": e.message}, e.status)


@app.exception_handler(httpx.HTTPError)
async def network_error(request: Request, _: httpx.HTTPError):
    error = AppError("network", "Couldn't reach Hugging Face. Try again in a minute.")
    return await app_error(request, error)


async def read_json(request: Request) -> object:
    try:
        return json.loads(await request.body())
    except ValueError:
        raise AppError("invalid", "The request isn't valid JSON.") from None


@app.get("/")
async def index(request: Request):
    context = {"page": PAGE, "aspects": ASPECTS, "max_prompt": MAX_PROMPT, "shared": bool(shared_secrets())}
    return templates.TemplateResponse(request, "index.html", context)


def own_token(request: Request) -> str:
    token = request.headers.get("x-hf-token", "").strip()
    if token and not re.fullmatch(r"hf_[A-Za-z0-9_]+", token):
        raise AppError("token", "That doesn't look like a Hugging Face token. They start with hf_.")
    return token


def pick_token(request: Request) -> tuple[str, bool]:
    """Returns the token to use, and whether it is the site's own."""
    own = own_token(request)
    if own:
        return own, False
    secrets = shared_secrets()
    if not secrets:
        raise AppError("access", "This site has no shared access. Use your own Hugging Face token.")
    token, code = secrets
    # The browser percent-encodes the code so any character survives a header.
    given = request.headers.get("x-access-code", "").encode()
    if not hmac.compare_digest(given, quote(code, safe="!'()*-._~").encode()):
        raise AppError("access", "That access code isn't right.")
    return token, True


@app.post("/api/generate")
async def generate(request: Request):
    """Queues a video. The browser follows it on the Space from there."""
    token, shared = pick_token(request)
    params = parse_params(await read_json(request))
    try:
        async with new_client() as http:
            return await spaces.submit(http, params, token)
    except AppError as e:
        if shared and e.code == "token":
            message = "The site's Hugging Face token isn't working. Let the site owner know."
            raise AppError("failed", message) from None
        raise


@app.post("/api/token")
async def check_token(request: Request):
    token = own_token(request)
    if not token:
        raise AppError("token", "Paste your token first.")
    async with new_client() as http:
        await spaces.verify_token(http, token)
    return {"ok": True}


@app.post("/api/result")
async def result(request: Request):
    """Reads a job's last event: where the video is, or why there isn't one."""
    body = await read_json(request)
    body = body if isinstance(body, dict) else {}
    model = MODELS.get(str(body.get("modelId")))
    if not model:
        raise AppError("invalid", "That model isn't available.")
    return {"url": spaces.read_result(model, body.get("event"))}


_status: tuple[float, dict] = (0, {})


@app.get("/api/status")
async def status():
    """Which models are up. Remembered for a minute."""
    global _status
    if not _status[1] or time.monotonic() - _status[0] > 60:
        async with new_client() as http:
            up = await asyncio.gather(*(spaces.is_running(http, m) for m in MODELS.values()))
        _status = (time.monotonic(), dict(zip(MODELS, up, strict=True)))
    return _status[1]
