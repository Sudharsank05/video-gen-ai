"""Talks to Hugging Face Spaces (Gradio apps) over their queue API."""

import asyncio
import uuid
from urllib.parse import urljoin, urlsplit

import httpx

from .errors import AppError, from_space, from_status
from .models import MODELS, Params, VideoModel

HUB = "https://huggingface.co/api"


def _json(res: httpx.Response) -> dict:
    try:
        data = res.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def find_endpoint(http: httpx.AsyncClient, model: VideoModel) -> tuple[int, int | None]:
    """Looks the endpoint up by name, since its number changes whenever the Space is edited."""
    res = await http.get(f"{model.url}/config")
    if not res.is_success:
        raise from_status(res.status_code)
    config = _json(res)
    if not config:  # a sleeping Space answers with an HTML page
        raise from_status(503)
    for dep in config.get("dependencies", []):
        if dep.get("api_name") == model.endpoint and len(dep["inputs"]) == model.input_count:
            targets = dep.get("targets") or [[None]]
            return dep["id"], targets[0][0]
    raise AppError("offline", f"{model.name} has changed and needs an app update. Pick another model.")


async def verify_token(http: httpx.AsyncClient, token: str) -> None:
    """Spaces accept a bad token and only fail later, so ask Hugging Face first."""
    try:
        res = await http.get(f"{HUB}/whoami-v2", headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        return  # can't check right now; the Space will report a real problem
    if res.status_code == 401:
        raise from_status(401)


async def submit(http: httpx.AsyncClient, params: Params, token: str) -> dict:
    """Queues a video and returns what the browser needs to follow it. No credentials."""
    model = MODELS[params.model_id]
    (fn_index, trigger_id), _ = await asyncio.gather(find_endpoint(http, model), verify_token(http, token))
    session = uuid.uuid4().hex
    res = await http.post(
        f"{model.url}/gradio_api/queue/join",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "data": model.build_inputs(params),
            "event_data": None,
            "fn_index": fn_index,
            "trigger_id": trigger_id,
            "session_hash": session,
        },
    )
    body = _json(res)
    if not res.is_success:
        detail = body.get("detail")
        raise from_space(detail) if isinstance(detail, str) else from_status(res.status_code)
    if not body.get("event_id"):
        raise from_space(None)
    return {
        "eventId": body["event_id"],
        "streamUrl": f"{model.url}/gradio_api/queue/data?session_hash={session}",
        "cancelUrl": f"{model.url}/gradio_api/cancel",
        "cancelBody": {"session_hash": session, "fn_index": fn_index, "event_id": body["event_id"]},
    }


def read_result(model: VideoModel, event: object) -> str:
    """Takes a job's last event and returns the video's temporary URL, or raises the reason it failed."""
    event = event if isinstance(event, dict) else {}
    output = event.get("output")
    output = output if isinstance(output, dict) else {}
    if event.get("msg") != "process_completed" or not event.get("success"):
        parts = (event.get("title"), output.get("error"), event.get("message"))
        raise from_space(": ".join(p for p in parts if isinstance(p, str)))

    data = output.get("data")
    file = data[0] if isinstance(data, list) and data else None
    if isinstance(file, dict) and isinstance(file.get("video"), dict):
        file = file["video"]  # Gradio 5 nests it; Gradio 6 doesn't
    url = None
    if isinstance(file, dict):
        path = file.get("path")
        url = file.get("url") or (f"{model.url}/gradio_api/file={path}" if path else None)
    try:
        url = urljoin(model.url, url) if isinstance(url, str) else ""
        parts = urlsplit(url)
        if parts.scheme == "https" and (parts.hostname or "").endswith(".hf.space"):
            return url
    except ValueError:
        pass  # malformed URL
    raise AppError("failed", "The model finished but didn't return a video. Try again.")


async def is_running(http: httpx.AsyncClient, model: VideoModel) -> bool | None:
    """None means unknown, in which case people may as well try."""
    try:
        stage = _json(await http.get(f"{HUB}/spaces/{model.space}/runtime", timeout=5)).get("stage")
    except httpx.HTTPError:
        return None
    return stage.startswith("RUNNING") if isinstance(stage, str) else None
