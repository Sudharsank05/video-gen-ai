import json
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.errors import AppError
from app.models import MODELS
from app.spaces import read_result

PARAMS = {"modelId": "h3-fast", "prompt": "a fox", "aspect": "16:9", "duration": 5, "seed": 7}
FAST = MODELS["h3-fast"]


class FakeHuggingFace:
    """Stands in for the Hub and a Space, and records what they were asked."""

    def __init__(self):
        self.calls = []
        self.whoami = httpx.Response(200, json={})
        self.join = httpx.Response(200, json={"event_id": "ev"})
        self.config = httpx.Response(
            200,
            json={
                "dependencies": [
                    {"id": 1, "api_name": "other", "inputs": [0] * 7},
                    {"id": 4, "api_name": "generate", "inputs": [0] * 7, "targets": [[10, "click"]]},
                ]
            },
        )

    def __call__(self, request):
        self.calls.append(request)
        path = request.url.path
        if path.endswith("/runtime"):
            if "Lightricks" in path:
                raise httpx.ConnectError("down")
            return httpx.Response(200, json={"stage": "PAUSED" if "multimodalart" in path else "RUNNING"})
        return {"/config": self.config, "/api/whoami-v2": self.whoami}.get(path, self.join)

    def joined(self):
        return [r for r in self.calls if r.url.path.endswith("/queue/join")]


@pytest.fixture
def hf(monkeypatch):
    fake = FakeHuggingFace()
    monkeypatch.setattr(main, "new_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    monkeypatch.setattr(main, "_status", (0, {}))
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("ACCESS_CODE", raising=False)
    return fake


@pytest.fixture
def shared(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_secret")
    monkeypatch.setenv("ACCESS_CODE", "cödé ✓ (1)")


client = TestClient(main.app)


def generate(params=PARAMS, **headers):
    return client.post("/api/generate", json=params, headers=headers)


def test_page_has_everything_and_no_secrets(hf, shared):
    res = client.get("/")
    assert res.status_code == 200
    assert "connect-src 'self' https://*.hf.space" in res.headers["content-security-policy"]
    assert "hf_secret" not in res.text and "cödé" not in res.text
    for m in MODELS.values():
        assert m.name in res.text
    for asset in ("app.js", "style.css", "icon.svg", "hanken-grotesk.woff2"):
        assert client.get(f"/static/{asset}").status_code == 200


def test_page_hides_the_access_code_option_when_sharing_is_off(hf):
    assert "<fieldset hidden>" in client.get("/").text


def test_own_token(hf):
    res = generate(**{"x-hf-token": "hf_mine"})
    assert res.status_code == 200
    body = res.json()
    assert "hf_mine" not in res.text
    (join,) = hf.joined()
    sent = json.loads(join.content)
    assert join.headers["authorization"] == "Bearer hf_mine"
    assert (sent["fn_index"], sent["trigger_id"], len(sent["data"])) == (4, 10, 7)
    assert body["streamUrl"] == f"{FAST.url}/gradio_api/queue/data?session_hash={sent['session_hash']}"
    assert body["cancelBody"] == {"session_hash": sent["session_hash"], "fn_index": 4, "event_id": "ev"}


def test_shared_token(hf, shared):
    res = generate(**{"x-access-code": quote("cödé ✓ (1)", safe="()")})
    assert res.status_code == 200
    assert "hf_secret" not in res.text
    assert hf.joined()[0].headers["authorization"] == "Bearer hf_secret"


@pytest.mark.parametrize("headers", [{}, {"x-access-code": "nope"}, {"x-access-code": ""}])
def test_wrong_code_contacts_nobody(hf, shared, headers):
    assert generate(**headers).status_code == 401
    assert not hf.calls


@pytest.mark.parametrize("only", ["HF_TOKEN", "ACCESS_CODE"])
def test_sharing_needs_both_secrets(hf, monkeypatch, only):
    monkeypatch.setenv(only, "x")
    for code in ("", "x"):
        assert generate(**{"x-access-code": code}).status_code == 401
    assert not hf.calls


def test_bad_tokens_never_reach_the_space(hf, shared):
    assert generate(**{"x-hf-token": "nope"}).json()["code"] == "token"
    assert not hf.calls
    hf.whoami = httpx.Response(401)
    assert generate(**{"x-hf-token": "hf_revoked"}).json()["code"] == "token"
    assert "site owner" in generate(**{"x-access-code": quote("cödé ✓ (1)", safe="()")}).json()["message"]
    assert not hf.joined()


def test_token_check(hf):
    assert client.post("/api/token", headers={"x-hf-token": "hf_ok"}).status_code == 200
    assert client.post("/api/token").status_code == 401
    hf.whoami = httpx.Response(401)
    assert client.post("/api/token", headers={"x-hf-token": "hf_bad"}).status_code == 401


def test_bad_requests(hf):
    auth = {"x-hf-token": "hf_mine"}
    assert generate({**PARAMS, "duration": 999}, **auth).status_code == 400
    assert client.post("/api/generate", content=b"{", headers=auth).status_code == 400
    assert client.post("/api/result", json=[]).status_code == 400


def test_space_problems(hf):
    auth = {"x-hf-token": "hf_mine"}
    hf.join = httpx.Response(503, json={"detail": "Queue is full."})
    assert generate(**auth).json()["code"] == "offline"
    hf.config = httpx.Response(200, text="<html>asleep</html>")
    assert generate(**auth).json()["code"] == "offline"
    hf.config = httpx.Response(200, json={"dependencies": [{"id": 1, "api_name": "generate", "inputs": [0]}]})
    assert "has changed" in generate(**auth).json()["message"]


def test_status(hf):
    assert client.get("/api/status").json() == {"h3-fast": True, "h3-quality": False, "ltx": None}
    asked = len(hf.calls)
    client.get("/api/status")
    assert len(hf.calls) == asked


def done(file):
    return {"msg": "process_completed", "success": True, "output": {"data": [file]}}


URL = "https://x.hf.space/a.mp4"


@pytest.mark.parametrize(
    ("file", "url"),
    [
        ({"video": {"url": URL}}, URL),
        ({"url": URL}, URL),
        ({"path": "/tmp/a.mp4"}, f"{FAST.url}/gradio_api/file=/tmp/a.mp4"),
    ],
)
def test_result_video(file, url):
    res = client.post("/api/result", json={"modelId": "h3-fast", "event": done(file)})
    assert res.json() == {"url": url}


@pytest.mark.parametrize(
    ("event", "code"),
    [
        (done({"url": "https://evil.com/a.mp4"}), "failed"),
        (done({"url": "http://[bad"}), "failed"),
        (done(None), "failed"),
        (None, "failed"),
        ({"msg": "process_completed", "title": "ZeroGPU quota exceeded"}, "quota"),
        ({"msg": "unexpected_error", "message": "GPU task aborted"}, "offline"),
    ],
)
def test_result_errors(event, code):
    with pytest.raises(AppError) as e:
        read_result(FAST, event)
    assert e.value.code == code
