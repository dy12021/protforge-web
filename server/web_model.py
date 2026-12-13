"""Run a numeric dashboard summary through the host's signed-in Codex CLI."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

DEFAULT_MODEL = "gpt-6.2-sol"
ALTERNATE_MODEL = "gpt-5.6-sol"
MODEL_ENV = "PROTFORGE_WEB_CODEX_MODEL"
EXECUTABLE_ENV = "PROTFORGE_WEB_CODEX_EXECUTABLE"
TIMEOUT_SECONDS = 40
_CAPACITY = threading.BoundedSemaphore(2)
_LOG = logging.getLogger(__name__)
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_DISABLED_FEATURES = (
    "apps", "browser_use", "browser_use_external", "browser_use_full_cdp_access",
    "code_mode", "code_mode_only", "computer_use", "goals", "hooks",
    "image_generation", "in_app_browser", "memories", "multi_agent",
    "multi_agent_v2", "plugins", "remote_plugin", "send_async_message",
    "shell_snapshot", "shell_tool", "skill_mcp_dependency_install", "skill_search",
    "sleep_tool", "tool_suggest", "view_image", "workspace_dependencies",
)
_OVERRIDES = (
    'web_search="disabled"', 'mcp_servers={}', 'project_doc_max_bytes=0',
    'skills.include_instructions=false', 'skills.bundled.enabled=false',
    'tools.update_plan.enabled=false', 'history.persistence="none"',
    'tools.experimental_request_user_input.enabled=false',
    'suppress_unstable_features_warning=true',
    'model_provider="openai"', 'forced_login_method="chatgpt"',
    'shell_environment_policy.inherit="none"',
)
_PROMPT = (
    "你只负责把给出的看板计数归纳成简短的中文概览。"
    "只用给出的数字，不推测原因，不给操作建议。"
    "用两三句纯文本回答，不用标题、列表、链接或 Markdown。"
    "total 是任务总数，active 是执行中（含打包），不含 queued（排队）。"
    "review 是待复核，已包含在 done（已完成）中。failed 是失败数。"
    "workflows 是单独统计的工作流数。\n"
)


class CodexError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class Connection:
    model: str
    executable: str | None

    @property
    def choices(self) -> tuple[str, ...]:
        # A server override pins a single model. Switching is otherwise always explicit.
        if self.model == DEFAULT_MODEL and not os.environ.get(MODEL_ENV, "").strip():
            return self.model, ALTERNATE_MODEL
        return (self.model,)


def connection() -> Connection:
    model = os.environ.get(MODEL_ENV, "").strip() or DEFAULT_MODEL
    if not _MODEL_NAME.fullmatch(model):
        raise CodexError(503, "Web 模型的服务器配置无效。")

    configured = os.environ.get(EXECUTABLE_ENV, "codex.exe" if os.name == "nt" else "codex")
    # On Windows batch wrappers may start a shell even when shell=False.
    executable = shutil.which(configured, path=os.environ.get("PATH", os.defpath)) if configured else None
    if executable and os.name == "nt" and Path(executable).suffix.lower() != ".exe":
        executable = None
    return Connection(model, str(Path(executable).resolve()) if executable else None)


def _child_environment(root: Path) -> dict[str, str]:
    allowed = ("SYSTEMROOT", "WINDIR", "USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "CODEX_HOME")
    environment = {key: os.environ[key] for key in allowed if key in os.environ}
    home = Path(environment.get("CODEX_HOME") or Path.home() / ".codex").resolve()
    # The CLI's ignore-user-config flag leaves its global instructions active.
    if any(os.path.lexists(home / name) for name in ("AGENTS.md", "AGENTS.override.md")):
        raise CodexError(503, "请为 Web 概览配置没有全局 AGENTS 指令的 Codex 登录目录。")
    environment["CODEX_HOME"] = str(home)
    environment.update(TMP=str(root), TEMP=str(root), TMPDIR=str(root))
    return environment


def _write_model_profile(path: Path, model: str) -> None:
    # Codex uses its model metadata to register built-in tools such as apply_patch.
    # Supply a text-only profile for the exact model id sent to the OpenAI provider.
    profile = {
        "slug": model, "display_name": model, "description": "Dashboard summary",
        "default_reasoning_level": "low",
        "supported_reasoning_levels": [{"effort": "low", "description": "Low"}],
        "shell_type": "disabled", "visibility": "list", "supported_in_api": True,
        "priority": 0, "base_instructions": "Write short Chinese summaries of supplied counts.",
        "support_verbosity": False, "truncation_policy": {"mode": "tokens", "limit": 10000},
        "experimental_supported_tools": [], "supports_search_tool": False,
        "include_skills_usage_instructions": False, "include_plugin_usage_instructions": False,
        "include_apps_usage_instructions": False,
    }
    path.write_text(json.dumps({"models": [profile]}), encoding="utf-8")


def _arguments(executable: str, model: str, cwd: Path, catalog: Path) -> list[str]:
    args = [
        executable, "-a", "never", "exec", "--sandbox", "read-only", "--strict-config",
        "--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
        "--json", "--color", "never", "--model", model, "--cd", str(cwd),
    ]
    for feature in _DISABLED_FEATURES:
        args.extend(("--disable", feature))
    args.extend(("--enable", "skip_host_skill_discovery"))
    for override in (*_OVERRIDES, "model_catalog_json=" + json.dumps(catalog.as_posix())):
        args.extend(("-c", override))
    return [*args, "-"]


def _provider_error(event: dict) -> CodexError:
    # Upstream strings may include request details. Classify them without logging or returning them.
    pending = event.get("item") or event.get("error") or event
    message = str(pending.get("message", "") if isinstance(pending, dict) else pending).lower()
    if "model" in message and any(term in message for term in (
        "not supported", "does not exist", "not found", "don't have access", "not available",
    )):
        return CodexError(502, "当前 Codex 账号无法使用所配置的模型。")
    if any(term in message for term in ("unauthorized", "not logged in", "authentication", "sign in")):
        return CodexError(502, "Codex 登录不可用，请在服务器上检查登录状态。")
    return CodexError(502, "Codex 未能生成看板概览。")


async def _read_summary(process: asyncio.subprocess.Process, prompt: bytes) -> str:
    process.stdin.write(prompt)
    await process.stdin.drain()
    process.stdin.close()

    summary = ""
    completed = False
    async for line in process.stdout:
        event = json.loads(line)
        kind = event.get("type")
        if kind in ("error", "turn.failed"):
            raise _provider_error(event)
        if kind in ("model.rerouted", "model_rerouted", "model.reroute", "model_reroute"):
            raise CodexError(502, "Codex 更换了所配置的模型。")
        if kind == "turn.completed":
            completed = True
        if kind in ("item.started", "item.updated", "item.completed"):
            item = event.get("item") or {}
            item_kind = item.get("type")
            if item_kind == "error":
                raise _provider_error(event)
            if item_kind not in ("agent_message", "reasoning"):
                raise CodexError(502, "Codex 请求了概览功能不允许的操作。")
            if kind == "item.completed" and item_kind == "agent_message":
                summary = item.get("text", "").strip()

    if await process.wait() != 0 or not completed:
        raise CodexError(502, "Codex 未能生成看板概览。")
    if (not 1 <= len(summary) <= 600 or not re.search(r"[\u4e00-\u9fff]", summary)
            or any(char in summary for char in "<>`")
            or any(ord(char) < 32 and char != "\n" for char in summary)):
        raise CodexError(502, "Codex 未返回有效的中文概览。")
    return summary


async def summarize(config: Connection, counts: dict[str, int]) -> str:
    if not config.executable:
        raise CodexError(503, "服务器找不到 Codex 可执行文件。")
    if not _CAPACITY.acquire(blocking=False):
        raise CodexError(503, "Codex 概览正在处理其他请求，请稍后重试。")

    try:
        with tempfile.TemporaryDirectory(prefix="web-model-") as directory:
            root = Path(directory)
            cwd = root / "empty"
            cwd.mkdir()
            catalog = root / "models.json"
            _write_model_profile(catalog, config.model)
            process = await asyncio.create_subprocess_exec(
                *_arguments(config.executable, config.model, cwd, catalog),
                cwd=cwd, env=_child_environment(root),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                prompt = (_PROMPT + json.dumps(counts)).encode("utf-8")
                return await asyncio.wait_for(_read_summary(process, prompt), timeout=TIMEOUT_SECONDS)
            finally:
                if process.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        process.kill()
                await process.communicate()
    except TimeoutError:
        raise CodexError(504, "Codex 生成概览超时，请稍后重试。") from None
    except (OSError, ValueError, TypeError, AttributeError, NotImplementedError) as exc:
        _LOG.warning("Codex dashboard connector failed (%s)", type(exc).__name__)
        raise CodexError(502, "Codex 连接器未能完成请求。") from None
    finally:
        _CAPACITY.release()
