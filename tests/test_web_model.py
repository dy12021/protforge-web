"""Dashboard connector tests using synthetic counts and a local process fixture."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

import app
import auth
import web_model
import web_model_api


COUNTS = {"total": 10, "active": 1, "queued": 2, "review": 1,
          "failed": 1, "done": 6, "workflows": 3}


@pytest.fixture
def browser():
    user = auth.create_user("dashboard-user", "dashboard-password")
    client = TestClient(app.create_public_app())
    return client, {"Authorization": "Bearer " + auth.issue_token(user["id"])}


def test_public_users_only_and_status_does_not_call_model(browser, monkeypatch):
    client, headers = browser
    monkeypatch.delenv(web_model.MODEL_ENV, raising=False)
    monkeypatch.setenv(web_model.EXECUTABLE_ENV, sys.executable)

    assert client.get("/api/web-model").status_code == 401
    assert client.post("/api/web-model/summary", json={"counts": COUNTS}).status_code == 401
    assert client.get("/api/web-model", headers=headers).json() == {
        "provider": "codex", "model": "gpt-6.2-sol", "available": True,
        "models": ["gpt-6.2-sol", "gpt-5.6-sol"],
    }
    internal = TestClient(app.create_internal_app())
    assert internal.get("/api/web-model", headers=headers).status_code == 404


@pytest.mark.parametrize("body", [
    {"counts": COUNTS, "prompt": "free text"},
    {"counts": {**COUNTS, "free-text-key": "free text"}},
    {"counts": {**COUNTS, "total": "10"}},
    {"counts": {**COUNTS, "active": False}},
    {"counts": {**COUNTS, "queued": 2.0}},
    {"counts": {**COUNTS, "review": -1}},
    {"counts": {**COUNTS, "failed": 2**53}},
    {"counts": {key: value for key, value in COUNTS.items() if key != "done"}},
    {"counts": []},
])
def test_counts_are_strict_and_errors_are_generic(browser, body, monkeypatch):
    client, headers = browser

    async def should_not_run(*args):
        pytest.fail("Invalid input reached Codex")

    monkeypatch.setattr(web_model, "summarize", should_not_run)
    response = client.post("/api/web-model/summary", headers=headers, json=body)
    assert response.status_code == 422
    assert response.json() == {"detail": "概览请求必须提供规定的七项非负整数计数。"}


def test_duplicate_keys_and_large_request_are_rejected(browser):
    client, headers = browser
    duplicate = json.dumps({"counts": COUNTS}).replace('"total": 10', '"total": 10, "total": 11')
    path = "/api/web-model/summary"
    assert client.post(path, headers=headers, content=duplicate).status_code == 422
    assert client.post(path, headers=headers, content=b" " * 1025).status_code == 413


def test_missing_binary_does_not_fall_back(browser, monkeypatch, tmp_path):
    client, headers = browser
    monkeypatch.setenv(web_model.MODEL_ENV, "configured-model")
    monkeypatch.setenv(web_model.EXECUTABLE_ENV, str(tmp_path / "missing.exe"))
    assert client.get("/api/web-model", headers=headers).json() == {
        "provider": "codex", "model": "configured-model", "available": False,
        "models": ["configured-model"],
    }
    response = client.post("/api/web-model/summary", headers=headers, json={"counts": COUNTS})
    assert response.status_code == 503
    assert str(tmp_path) not in response.text


def test_global_agent_instructions_fail_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "AGENTS.md").write_text("Synthetic instructions", encoding="utf-8")
    with pytest.raises(web_model.CodexError, match="AGENTS"):
        web_model._child_environment(tmp_path)


def test_runs_read_only_with_exact_configured_model(browser, monkeypatch, tmp_path):
    client, headers = browser
    monkeypatch.setenv(web_model.MODEL_ENV, "configured-model")
    monkeypatch.setenv(web_model.EXECUTABLE_ENV, sys.executable)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret")
    monkeypatch.setenv("CODEX_API_KEY", "test-secret")
    monkeypatch.setenv("PATH_SENTINEL", "test-secret")
    original = asyncio.create_subprocess_exec
    path_used = []

    async def emulate(*args, **kwargs):
        path_used.append(kwargs["cwd"])
        assert not list(kwargs["cwd"].iterdir())
        assert args[args.index("--model") + 1] == "configured-model"
        assert args[args.index("--sandbox") + 1] == "read-only"
        assert args[args.index("-a") + 1] == "never"
        assert "--ephemeral" in args and "--ignore-user-config" in args
        assert "shell_tool" in args and "web_search=\"disabled\"" in args
        assert "mcp_servers={}" in args and "skills.include_instructions=false" in args
        catalog_arg = next(arg for arg in args if arg.startswith("model_catalog_json="))
        catalog = Path(json.loads(catalog_arg.split("=", 1)[1]))
        model = json.loads(catalog.read_text("utf-8"))["models"][0]
        assert model["slug"] == "configured-model" and model["shell_type"] == "disabled"
        assert model["experimental_supported_tools"] == []
        assert "test-secret" not in kwargs["env"].values()

        script = (
            "import json, sys\n"
            "counts = json.loads(sys.stdin.buffer.read().splitlines()[-1])\n"
            f"assert counts == {COUNTS!r}\n"
            "print(json.dumps({'type': 'item.completed', 'item': "
            "{'type': 'agent_message', 'text': '\\u51716\\u9879\\u5b8c\\u6210'}}))\n"
            "print(json.dumps({'type': 'turn.completed'}))\n"
        )
        return await original(sys.executable, "-c", script, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", emulate)
    response = client.post("/api/web-model/summary", headers=headers, json={"counts": COUNTS})
    assert response.status_code == 200
    assert response.json() == {"provider": "codex", "model": "configured-model", "summary": "共6项完成"}
    assert len(path_used) == 1 and not path_used[0].exists()


@pytest.mark.parametrize("timed_out", [True, False])
def test_timeout_and_cancellation_reap_process(monkeypatch, tmp_path, timed_out):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    original = asyncio.create_subprocess_exec
    processes = []
    paths = []

    async def run():
        started = asyncio.Event()

        async def emulate(*args, **kwargs):
            process = await original(sys.executable, "-c", "import time; time.sleep(60)", **kwargs)
            processes.append(process)
            paths.append(kwargs["cwd"])
            started.set()
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", emulate)
        monkeypatch.setattr(web_model, "TIMEOUT_SECONDS", 0.01 if timed_out else 40)
        task = asyncio.create_task(web_model.summarize(web_model.Connection("model", sys.executable), COUNTS))
        await asyncio.wait_for(started.wait(), timeout=5)
        if not timed_out:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(web_model.CodexError) as error:
                await task
            assert error.value.status == 504

    asyncio.run(run())
    assert processes[0].returncode is not None and not paths[0].exists()


def test_model_error_redacts_upstream_details():
    error = web_model._provider_error({"error": {"message": "Model not supported: PRIVATE_TOKEN"}})
    assert error.status == 502
    assert str(error) == "当前 Codex 账号无法使用所配置的模型。"


def test_capacity_rejects_before_starting_subprocess(monkeypatch):
    async def should_not_run(*args, **kwargs):
        pytest.fail("Connector launched a subprocess beyond its capacity")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", should_not_run)
    slots = web_model._CAPACITY
    assert slots.acquire(blocking=False) and slots.acquire(blocking=False)
    try:
        with pytest.raises(web_model.CodexError) as error:
            asyncio.run(web_model.summarize(web_model.Connection("model", sys.executable), COUNTS))
        assert error.value.status == 503
    finally:
        slots.release()
        slots.release()


def test_disconnected_client_cancels_model_call(monkeypatch):
    async def run():
        started = asyncio.Event()
        cancelled = asyncio.Event()
        received_body = False

        async def receive():
            nonlocal received_body
            if not received_body:
                received_body = True
                return {"type": "http.request", "body": json.dumps({"counts": COUNTS}).encode()}
            await started.wait()
            return {"type": "http.disconnect"}

        async def generate(*args):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        monkeypatch.setattr(web_model, "summarize", generate)
        request = Request({"type": "http", "method": "POST"}, receive=receive)
        result = await asyncio.wait_for(web_model_api.summary(request), timeout=5)
        assert result.status_code == 499 and cancelled.is_set()

    asyncio.run(run())

def test_explicit_model_selection_only(browser, monkeypatch):
    client, headers = browser
    monkeypatch.delenv(web_model.MODEL_ENV, raising=False)
    calls = []

    async def record(config, counts):
        calls.append(config.model)
        return "看板概览"

    monkeypatch.setattr(web_model, "summarize", record)
    path = "/api/web-model/summary"
    def submit(params):
        return client.post(path, headers=headers, json={"counts": COUNTS}, params=params)

    assert submit({}).json()["model"] == "gpt-6.2-sol"
    assert submit({"model": "gpt-5.6-sol"}).json()["model"] == "gpt-5.6-sol"
    assert submit({"model": "not-allowed"}).status_code == 422
    monkeypatch.setenv(web_model.MODEL_ENV, "gpt-6.2-sol")
    assert submit({"model": "gpt-5.6-sol"}).status_code == 422
    assert calls == ["gpt-6.2-sol", "gpt-5.6-sol"]


@pytest.mark.parametrize("overrides", [{"total": 9}, {"review": 7}])
def test_reject_contradictory_numbers(browser, overrides):
    client, headers = browser
    response = client.post("/api/web-model/summary", headers=headers,
                           json={"counts": {**COUNTS, **overrides}})
    assert response.status_code == 422
