"""Saved chats, so a conversation can be reopened and continued later."""

import json
import re
import time
import uuid
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app.deps import get_app_state
from app.security import client_identity

router = APIRouter(tags=["conversations"])

TTL_SECONDS = 30 * 24 * 3600
MAX_LISTED = 50
_ID = re.compile(r"^[a-f0-9]{32}$")


class Message(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=20000)
    result: dict[str, Any] | None = None


class Conversation(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    messages: list[Message] = Field(default_factory=list, max_length=200)


def _owner(request: Request, user: str | None) -> str:
    return client_identity(request) + (f":{user[:64]}" if user else "")


def _keys(owner: str, conv_id: str | None = None) -> tuple[str, str]:
    index = f"opsmind:convs:{owner}"
    return index, f"opsmind:conv:{owner}:{conv_id}" if conv_id else ""


def _check_id(conv_id: str) -> None:
    if not _ID.match(conv_id):
        raise HTTPException(404, "Conversation not found")


async def append_turn(request: Request, user: str | None, conv_id: str, question: str, result: dict) -> None:
    """Save a finished question and answer server-side, so it survives the browser closing mid-answer."""
    _check_id(conv_id)
    redis = get_app_state(request).redis
    owner = _owner(request, user)
    index, key = _keys(owner, conv_id)
    raw = await redis.get(key)
    conv = json.loads(raw) if raw else {"title": None, "messages": []}
    conv["messages"] = (conv["messages"] + [
        {"role": "user", "content": question, "result": None},
        {"role": "assistant", "content": result.get("answer", ""), "result": {**result, "question": question}},
    ])[-200:]
    if not conv.get("title"):
        conv["title"] = question[:60] + ("…" if len(question) > 60 else "")
    await redis.set(key, json.dumps(conv), ex=TTL_SECONDS)
    await redis.zadd(index, {conv_id: time.time()})
    await redis.expire(index, TTL_SECONDS)


@router.get("/conversations")
async def list_conversations(request: Request, x_opsmind_user: str | None = Header(default=None)):
    redis = get_app_state(request).redis
    owner = _owner(request, x_opsmind_user)
    index, _ = _keys(owner)
    ids = await redis.zrevrange(index, 0, MAX_LISTED - 1, withscores=True)
    out = []
    for conv_id, updated in ids:
        raw = await redis.get(_keys(owner, conv_id)[1])
        if raw is None:
            await redis.zrem(index, conv_id)
            continue
        conv = json.loads(raw)
        if not conv.get("messages"):
            continue
        out.append({
            "id": conv_id,
            "title": conv.get("title") or "Untitled chat",
            "messages": len(conv.get("messages", [])),
            "updated_at": updated,
        })
    return {"conversations": out}


@router.get("/conversations/{conv_id}")
async def get_conversation(conv_id: str, request: Request, x_opsmind_user: str | None = Header(default=None)):
    _check_id(conv_id)
    raw = await get_app_state(request).redis.get(_keys(_owner(request, x_opsmind_user), conv_id)[1])
    if raw is None:
        raise HTTPException(404, "Conversation not found")
    return {"id": conv_id, **json.loads(raw)}


@router.post("/conversations")
async def create_conversation(
    body: Conversation, request: Request, x_opsmind_user: str | None = Header(default=None)
):
    return await save_conversation(uuid.uuid4().hex, body, request, x_opsmind_user)


@router.put("/conversations/{conv_id}")
async def save_conversation(
    conv_id: str, body: Conversation, request: Request, x_opsmind_user: str | None = Header(default=None)
):
    _check_id(conv_id)
    redis = get_app_state(request).redis
    owner = _owner(request, x_opsmind_user)
    index, key = _keys(owner, conv_id)
    first_question = next((m.content for m in body.messages if m.role == "user"), "")
    title = body.title or (first_question[:60] + ("…" if len(first_question) > 60 else "")) or None
    now = time.time()
    await redis.set(key, json.dumps({"title": title, "messages": [m.model_dump() for m in body.messages]}),
                    ex=TTL_SECONDS)
    await redis.zadd(index, {conv_id: now})
    await redis.expire(index, TTL_SECONDS)
    return {"id": conv_id, "title": title, "updated_at": now}


@router.delete("/conversations/{conv_id}")
async def delete_conversation(conv_id: str, request: Request, x_opsmind_user: str | None = Header(default=None)):
    _check_id(conv_id)
    redis = get_app_state(request).redis
    index, key = _keys(_owner(request, x_opsmind_user), conv_id)
    await redis.delete(key)
    await redis.zrem(index, conv_id)
    return {"status": "deleted", "id": conv_id}
