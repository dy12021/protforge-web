"""Public dashboard model routes."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from starlette.requests import ClientDisconnect

import auth
import web_model

router = APIRouter(prefix="/api/web-model", dependencies=[Depends(auth.current_user)])
_FIELDS = {"total", "active", "queued", "review", "failed", "done", "workflows"}
_BODY_LIMIT = 1024
_MAX_COUNT = 2**53 - 1
_INVALID_COUNTS = "概览请求必须提供规定的七项非负整数计数。"


def _parse_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return result


async def _read_counts(request: Request) -> dict[str, int]:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _BODY_LIMIT:
            raise web_model.CodexError(413, "概览请求内容过大。")
        body.extend(chunk)
    try:
        data = json.loads(body, object_pairs_hook=_parse_object)
    except (ValueError, RecursionError):
        raise web_model.CodexError(422, _INVALID_COUNTS) from None

    if not isinstance(data, dict) or set(data) != {"counts"}:
        raise web_model.CodexError(422, _INVALID_COUNTS)
    counts = data["counts"]
    if (not isinstance(counts, dict) or set(counts) != _FIELDS
            or any(type(value) is not int or not 0 <= value <= _MAX_COUNT for value in counts.values())):
        raise web_model.CodexError(422, _INVALID_COUNTS)
    if (sum(counts[k] for k in ("active", "queued", "failed", "done")) != counts["total"]
            or counts["review"] > counts["done"]):
        raise web_model.CodexError(422, "任务状态计数与总数不一致。")
    return counts


async def _wait_for_disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


@router.get("")
async def status():
    try:
        config = web_model.connection()
        return {"provider": "codex", "model": config.model, "models": config.choices,
                "available": config.executable is not None}
    except web_model.CodexError as exc:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)


@router.post("/summary")
async def summary(request: Request, model: str | None = None):
    try:
        counts = await _read_counts(request)
        config = web_model.connection()
        if model is not None:
            if model not in config.choices:
                raise web_model.CodexError(422, "请选择服务器提供的摘要模型。")
            config = web_model.Connection(model, config.executable)
        generation = asyncio.create_task(web_model.summarize(config, counts))
        disconnected = asyncio.create_task(_wait_for_disconnect(request))
        try:
            await asyncio.wait((generation, disconnected), return_when=asyncio.FIRST_COMPLETED)
            if not generation.done():
                return Response(status_code=499)
            return {"provider": "codex", "model": config.model, "summary": generation.result()}
        finally:
            generation.cancel()
            disconnected.cancel()
            await asyncio.gather(generation, disconnected, return_exceptions=True)
    except ClientDisconnect:
        return Response(status_code=499)
    except web_model.CodexError as exc:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)
