from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

MAX_CHATS = 100
MAX_MESSAGES_PER_CHAT = 500


@dataclass(frozen=True)
class Chat:
    chat_id: str
    title: str
    preview: str
    updated_at: str
    unread: int
    messages: tuple[dict[str, Any], ...]


def _walk(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def find_array(payload: Any, key: str) -> list[Any]:
    for obj in _walk(payload):
        candidate = obj.get(key)
        if isinstance(candidate, list):
            return candidate
    return []


def as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        for key in ("text", "title", "name", "value", "message"):
            if key in value:
                text = as_text(value[key])
                if text:
                    return text
    return ""


def message_time(message: dict[str, Any]) -> tuple[int, str]:
    raw = message.get("createdAt", message.get("created_at", ""))
    text = as_text(raw)
    if isinstance(raw, (int, float)):
        numeric = int(raw)
        return (numeric * 1000 if numeric < 10**12 else numeric, text)
    digits = re.sub(r"\D", "", text)
    if digits:
        try:
            return int(digits[:13]), text
        except ValueError:
            pass
    return 0, text


def is_mine(message: dict[str, Any]) -> bool | None:
    value = message.get("isMine", message.get("is_mine", message.get("from_me")))
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("true", "1", "yes"):
            return True
        if normalized in ("false", "0", "no"):
            return False
    return None


def parse_incoming_chats(chats_text: str, histories_text: dict[str, tuple[int, str]]) -> tuple[list[Chat], int]:
    payload = json.loads(chats_text)
    raw_chats = find_array(payload, "chats")
    if not raw_chats and isinstance(payload, list):
        raw_chats = payload
    result: list[Chat] = []
    unknown_direction = 0
    for raw_chat in raw_chats[:MAX_CHATS]:
        if not isinstance(raw_chat, dict):
            continue
        raw_id = raw_chat.get("id", raw_chat.get("externalId"))
        if raw_id is None:
            continue
        chat_id = str(raw_id)
        if not chat_id.isdecimal() or len(chat_id) > 64:
            continue
        status, history_text = histories_text.get(chat_id, (0, ""))
        if status != 200:
            continue
        try:
            history_payload = json.loads(history_text)
        except json.JSONDecodeError:
            continue
        raw_messages = find_array(history_payload, "messages")
        messages = [message for message in raw_messages if isinstance(message, dict)][-MAX_MESSAGES_PER_CHAT:]
        if not messages:
            continue
        latest = max(enumerate(messages), key=lambda entry: (message_time(entry[1])[0], entry[0]))[1]
        mine = is_mine(latest)
        if mine is None:
            unknown_direction += 1
            continue
        if mine:
            continue
        contact = raw_chat.get("contactData")
        nested_contact = contact if isinstance(contact, dict) else {}
        title = as_text(raw_chat.get("name")) or as_text(nested_contact.get("name")) or f"Чат {chat_id}"
        preview = as_text(latest.get("text", latest.get("message", "")))
        updated = message_time(latest)[1] or as_text(raw_chat.get("updatedAt"))
        unread_raw = raw_chat.get("unreadMessages", 0)
        unread = unread_raw if isinstance(unread_raw, int) and unread_raw >= 0 else 0
        result.append(Chat(chat_id, title, preview, updated, unread, tuple(messages)))
    result.sort(
        key=lambda chat: max((message_time(message)[0] for message in chat.messages), default=0),
        reverse=True,
    )
    return result, unknown_direction
