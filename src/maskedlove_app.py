from __future__ import annotations

import json
import os
import queue
from collections import Counter
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any
from urllib.parse import quote

from maskedlove_core import Chat, as_text, find_array, is_mine, message_time, parse_incoming_chats

SITE_HOME = "https://masked.love/home/"
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_HISTORY_RESPONSE_BYTES = 256 * 1024
MAX_TOTAL_HISTORY_BYTES = 12 * 1024 * 1024
MAX_CHATS = 100
MAX_PHRASES = 200
MAX_PHRASE_CHARS = 2000


def data_directory() -> Path:
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(root) / "MaskedLoveSession"
    root = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(root) / "masked-love-session"


def browser_profile_directory() -> Path:
    return data_directory() / "BrowserProfile"


def browser_candidates() -> list[Path]:
    if os.name == "nt":
        roots = [os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"),
                 os.environ.get("LOCALAPPDATA")]
        suffixes = [Path("Microsoft/Edge/Application/msedge.exe"),
                    Path("Google/Chrome/Application/chrome.exe")]
        return [Path(root) / suffix for root in roots if root for suffix in suffixes]
    if sys.platform == "darwin":
        return [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    return [Path("/usr/bin/microsoft-edge"), Path("/usr/bin/google-chrome"),
            Path("/usr/bin/chromium"), Path("/usr/bin/chromium-browser")]


_FETCH_ONE = r"""
async ([path, maxBytes]) => {
  const stored = localStorage.getItem('flutter.ACCESS_TOKEN_KEY');
  if (!stored) return {status: 0, text: ''};
  let token = stored;
  try { const decoded = JSON.parse(stored); if (typeof decoded === 'string') token = decoded; } catch (_) {}
  token = token.trim();
  if (!token) return {status: 0, text: ''};
  const authorization = /^Bearer\s/i.test(token) ? token : `Bearer ${token}`;
  const response = await fetch(`https://api.masked.love${path}`, {
    method: 'GET', credentials: 'include',
    headers: {Authorization: authorization, Accept: 'application/json'}
  });
  const text = await response.text();
  if (new TextEncoder().encode(text).length > maxBytes) return {status: 413, text: ''};
  return {status: response.status, text};
}
"""

_FETCH_MANY = r"""
async ([chats, maxResponseBytes, maxTotalBytes]) => {
  const stored = localStorage.getItem('flutter.ACCESS_TOKEN_KEY');
  if (!stored) return {error: 'not_logged_in', results: {}};
  let token = stored;
  try { const decoded = JSON.parse(stored); if (typeof decoded === 'string') token = decoded; } catch (_) {}
  token = token.trim();
  if (!token) return {error: 'not_logged_in', results: {}};
  const authorization = /^Bearer\s/i.test(token) ? token : `Bearer ${token}`;
  const results = {};
  let cursor = 0;
  let totalBytes = 0;
  async function worker() {
    while (cursor < chats.length) {
      const index = cursor++;
      const chat = chats[index];
      const candidates = [...new Set([chat.id, chat.externalId].filter(Boolean).map(String))];
      if (!candidates.length) continue;
      for (const lookupId of candidates) {
        try {
          const response = await fetch(`https://api.masked.love/messenger/chat/${encodeURIComponent(lookupId)}/history`, {
            method: 'GET', credentials: 'include',
            headers: {Authorization: authorization, Accept: 'application/json'}
          });
          const text = await response.text();
          const bytes = new TextEncoder().encode(text).length;
          if (bytes > maxResponseBytes || totalBytes + bytes > maxTotalBytes) {
            results[chat.id] = {status: 413, text: ''};
            break;
          }
          totalBytes += bytes;
          if (response.status === 404 && candidates.length > 1 && lookupId !== candidates[candidates.length - 1]) continue;
          results[chat.id] = {status: response.status, text, lookupId};
          break;
        } catch (_) {
          results[chat.id] = {status: 0, text: ''};
          break;
        }
      }
    }
  }
  await Promise.all(Array.from({length: Math.min(4, chats.length)}, () => worker()));
  return {results};
}
"""


class BrowserWorker(threading.Thread):
    def __init__(self, events: queue.Queue, commands: queue.Queue):
        super().__init__(daemon=True)
        self.events = events
        self.commands = commands
        self.context = None
        self.page = None

    def run(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
            browser_path = next((path for path in browser_candidates() if path.is_file()), None)
            if browser_path is None:
                self.events.put(("error", "Установи Microsoft Edge или Google Chrome."))
                return
            profile = browser_profile_directory()
            profile.mkdir(parents=True, exist_ok=True)
            with sync_playwright() as playwright:
                self.context = playwright.chromium.launch_persistent_context(
                    user_data_dir=str(profile), executable_path=str(browser_path),
                    headless=False, locale="ru-RU", args=["--lang=ru-RU", "--no-first-run"])
                self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
                self.page.goto(SITE_HOME, wait_until="domcontentloaded", timeout=60000)
                self.events.put(("ready", str(profile)))
                while True:
                    try:
                        command, payload = self.commands.get(timeout=0.25)
                    except queue.Empty:
                        continue
                    if command == "stop":
                        break
                    if command == "refresh":
                        self._refresh()
                    elif command == "open_chat":
                        self._open_chat(str(payload))
                    elif command == "prepare_reply":
                        chat_id, text = payload
                        self._prepare_reply(str(chat_id), str(text))
                self.context.close()
        except Exception as error:
            self.events.put(("error", f"Браузер: {type(error).__name__}: {error}"))

    def _refresh(self) -> None:
        try:
            if self.page is None or self.page.is_closed():
                self.events.put(("error", "Окно браузера закрыто. Перезапусти приложение."))
                return
            chats_response = self.page.evaluate(_FETCH_ONE, ["/messenger/chats", MAX_RESPONSE_BYTES])
            if chats_response.get("status") != 200:
                status = chats_response.get("status", 0)
                message = "Войди в Masked Love в открытом браузере, затем нажми «Обновить»." if status in (0, 401, 403) else f"API списка чатов вернул HTTP {status}."
                self.events.put(("status", message))
                return
            try:
                chat_payload = json.loads(chats_response["text"])
            except json.JSONDecodeError:
                self.events.put(("status", "Ответ списка чатов не является JSON."))
                return
            raw_chats = find_array(chat_payload, "chats")
            if not raw_chats and isinstance(chat_payload, list):
                raw_chats = chat_payload
            requests = []
            for chat in raw_chats[:MAX_CHATS]:
                if not isinstance(chat, dict):
                    continue
                chat_id = chat.get("id", chat.get("externalId"))
                external_id = chat.get("externalId")
                if chat_id is None or not str(chat_id).isdecimal() or len(str(chat_id)) > 64:
                    continue
                request = {"id": str(chat_id)}
                if external_id is not None and str(external_id).isdecimal() and len(str(external_id)) <= 64:
                    request["externalId"] = str(external_id)
                requests.append(request)
            history_result = self.page.evaluate(_FETCH_MANY, [requests, MAX_HISTORY_RESPONSE_BYTES, MAX_TOTAL_HISTORY_BYTES])
            if history_result.get("error"):
                self.events.put(("status", "Войди в Masked Love в открытом браузере, затем нажми «Обновить»."))
                return
            history_records = history_result.get("results", {})
            histories = {
                chat_id: (record.get("status", 0), record.get("text", ""))
                for chat_id, record in history_records.items()
            }
            parsed, unknown = parse_incoming_chats(chats_response["text"], histories)
            status_counts = Counter(str(record.get("status", 0)) for record in history_records.values()
                                    if record.get("status") != 200)
            failure_summary = ", ".join(f"{status}×{count}" for status, count in sorted(status_counts.items()))
            has_more = bool(chat_payload.get("hasMore")) if isinstance(chat_payload, dict) else False
            self.events.put(("chats", (parsed, unknown, len(requests), failure_summary, has_more)))
        except Exception as error:
            self.events.put(("error", f"Не удалось обновить чаты: {type(error).__name__}: {error}"))

    def _open_chat(self, chat_id: str) -> bool:
        if not chat_id.isdecimal() or len(chat_id) > 64:
            self.events.put(("error", "Некорректный ID чата."))
            return False
        try:
            assert self.page is not None
            self.page.goto(f"https://masked.love/messages?id={quote(chat_id)}", wait_until="domcontentloaded", timeout=60000)
            return True
        except Exception as error:
            self.events.put(("error", f"Не удалось открыть чат: {type(error).__name__}: {error}"))
            return False

    def _prepare_reply(self, chat_id: str, text: str) -> None:
        if not text or len(text) > MAX_PHRASE_CHARS:
            self.events.put(("error", f"Текст ответа должен быть длиной от 1 до {MAX_PHRASE_CHARS} символов."))
            return
        if self._open_chat(chat_id):
            self.events.put(("prepared", text))


class MaskedLoveDesk:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Masked Love — входящие чаты")
        self.root.geometry("1120x720")
        self.root.minsize(880, 560)
        self.events: queue.Queue = queue.Queue()
        self.commands: queue.Queue = queue.Queue()
        self.worker = BrowserWorker(self.events, self.commands)
        self.chats: list[Chat] = []
        self.selected: Chat | None = None
        self.phrases_path = data_directory() / "phrases.json"
        self.phrases = self._load_phrases()
        self._build_ui()
        self.worker.start()
        self.root.after(100, self._drain_events)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

    def _load_phrases(self) -> list[str]:
        try:
            payload = json.loads(self.phrases_path.read_text(encoding="utf-8"))
            if isinstance(payload, list):
                return [item for item in payload if isinstance(item, str) and item.strip()][:MAX_PHRASES]
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def _save_phrases(self) -> None:
        self.phrases_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.phrases_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.phrases, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.phrases_path)

    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self.root, padding=8)
        toolbar.pack(fill="x")
        ttk.Button(toolbar, text="Обновить", command=lambda: self.commands.put(("refresh", None))).pack(side="left")
        ttk.Button(toolbar, text="Открыть чат на сайте", command=self._open_selected).pack(side="left", padx=(8, 0))
        self.status = tk.StringVar(value="Запускаю браузер…")
        ttk.Label(toolbar, textvariable=self.status).pack(side="left", padx=12)

        body = ttk.Panedwindow(self.root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        left = ttk.Frame(body, padding=4)
        right = ttk.Frame(body, padding=4)
        body.add(left, weight=2)
        body.add(right, weight=3)

        ttk.Label(left, text="Входящие — последнее сообщение не от меня").pack(anchor="w", pady=(0, 5))
        self.chat_list = tk.Listbox(left, activestyle="dotbox", exportselection=False)
        self.chat_list.pack(fill="both", expand=True)
        self.chat_list.bind("<<ListboxSelect>>", self._select_chat)

        self.chat_heading = tk.StringVar(value="Выбери чат")
        ttk.Label(right, textvariable=self.chat_heading, font=("Segoe UI", 12, "bold")).pack(anchor="w")
        self.transcript = tk.Text(right, wrap="word", state="disabled", height=25)
        self.transcript.pack(fill="both", expand=True, pady=(6, 8))

        phrases = ttk.LabelFrame(right, text="Мои заготовки", padding=6)
        phrases.pack(fill="x")
        phrase_row = ttk.Frame(phrases)
        phrase_row.pack(fill="x")
        self.phrase_list = tk.Listbox(phrase_row, height=4, exportselection=False)
        self.phrase_list.pack(side="left", fill="both", expand=True)
        self.phrase_list.bind("<Double-Button-1>", self._prepare_selected_phrase)
        actions = ttk.Frame(phrase_row)
        actions.pack(side="left", padx=(8, 0), fill="y")
        ttk.Button(actions, text="Добавить заготовку…", command=self._add_phrase_dialog).pack(fill="x")
        ttk.Button(actions, text="Удалить заготовку", command=self._delete_phrase).pack(fill="x", pady=(5, 0))
        ttk.Button(actions, text="Подготовить фразу", command=self._prepare_selected_phrase).pack(fill="x", pady=(5, 0))
        self._render_phrases()

        manual = ttk.LabelFrame(right, text="Написать свой ответ", padding=6)
        manual.pack(fill="x", pady=(8, 0))
        self.manual_reply = tk.Text(manual, height=3, wrap="word")
        self.manual_reply.pack(fill="x", expand=True)
        ttk.Button(manual, text="Открыть чат и скопировать текст", command=self._prepare_manual_reply).pack(anchor="e", pady=(5, 0))

        note = "Отправка и удаление выполняются на сайте: проверь собеседника и подтверди действие там."
        ttk.Label(right, text=note, wraplength=700).pack(anchor="w", pady=(6, 0))

    def _render_phrases(self) -> None:
        self.phrase_list.delete(0, tk.END)
        for phrase in self.phrases:
            self.phrase_list.insert(tk.END, phrase.replace("\n", " ")[:100])

    def _drain_events(self) -> None:
        while True:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "ready":
                self.status.set("Войди в сайт в открытом окне, затем нажми «Обновить».")
            elif kind == "status":
                self.status.set(payload)
            elif kind == "error":
                self.status.set(payload)
            elif kind == "chats":
                self.chats, unknown, checked, failures, has_more = payload
                self._render_chats()
                more_note = "; есть следующая страница" if has_more else ""
                failure_note = f"; ошибки историй {failures}" if failures else ""
                self.status.set(f"Входящих: {len(self.chats)}/{checked}; неизвестно: {unknown}{failure_note}{more_note}.")
            elif kind == "prepared":
                self.root.clipboard_clear()
                self.root.clipboard_append(payload)
                self.status.set("Чат открыт, текст скопирован. Проверь адресата и отправь его кнопкой сайта.")
        self.root.after(100, self._drain_events)

    def _render_chats(self) -> None:
        self.chat_list.delete(0, tk.END)
        for chat in self.chats:
            unread = f" [{chat.unread}]" if chat.unread else ""
            preview = chat.preview.replace("\n", " ")[:64]
            self.chat_list.insert(tk.END, f"{chat.title}{unread} — {preview}")

    def _select_chat(self, _event=None) -> None:
        selected = self.chat_list.curselection()
        if not selected:
            return
        self.selected = self.chats[selected[0]]
        self._render_messages(self.selected, self.selected.messages)

    def _render_messages(self, chat: Chat, messages: tuple[dict[str, Any], ...] | list[dict[str, Any]]) -> None:
        self.chat_heading.set(f"{chat.title} · {chat.chat_id}")
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", tk.END)
        for message in messages:
            label = "Я" if is_mine(message) is True else chat.title
            stamp = message_time(message)[1]
            text = as_text(message.get("text", message.get("message", "[без текста]")))
            self.transcript.insert(tk.END, f"{label}  {stamp}\n{text}\n\n")
        self.transcript.configure(state="disabled")
        self.transcript.see(tk.END)

    def _open_selected(self) -> None:
        if not self.selected:
            self.status.set("Сначала выбери чат.")
            return
        self.commands.put(("open_chat", self.selected.chat_id))

    def _prepare_selected_phrase(self, _event=None) -> None:
        if not self.selected:
            self.status.set("Сначала выбери чат.")
            return
        selection = self.phrase_list.curselection()
        if not selection:
            self.status.set("Выбери заготовку.")
            return
        phrase = self.phrases[selection[0]]
        self.commands.put(("prepare_reply", (self.selected.chat_id, phrase)))

    def _prepare_manual_reply(self) -> None:
        if not self.selected:
            self.status.set("Сначала выбери чат.")
            return
        text = self.manual_reply.get("1.0", "end-1c").strip()
        if not text or len(text) > MAX_PHRASE_CHARS:
            self.status.set(f"Ответ должен быть непустым и не длиннее {MAX_PHRASE_CHARS} символов.")
            return
        self.commands.put(("prepare_reply", (self.selected.chat_id, text)))

    def _add_phrase_dialog(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Новая заготовка")
        dialog.transient(self.root)
        dialog.grab_set()
        ttk.Label(dialog, text=f"Фраза (до {MAX_PHRASE_CHARS} символов):").pack(anchor="w", padx=10, pady=(10, 4))
        entry = tk.Text(dialog, width=60, height=5, wrap="word")
        entry.pack(padx=10, pady=4)
        def save() -> None:
            phrase = entry.get("1.0", "end-1c").strip()
            if not phrase or len(phrase) > MAX_PHRASE_CHARS:
                messagebox.showerror("Проверка", "Фраза должна быть непустой и не длиннее 2000 символов.", parent=dialog)
                return
            if len(self.phrases) >= MAX_PHRASES:
                messagebox.showerror("Лимит", f"Можно хранить не более {MAX_PHRASES} фраз.", parent=dialog)
                return
            self.phrases.append(phrase)
            self._save_phrases()
            self._render_phrases()
            dialog.destroy()
        buttons = ttk.Frame(dialog)
        buttons.pack(fill="x", padx=10, pady=10)
        ttk.Button(buttons, text="Сохранить", command=save).pack(side="right")
        ttk.Button(buttons, text="Отмена", command=dialog.destroy).pack(side="right", padx=5)
        entry.focus_set()

    def _delete_phrase(self) -> None:
        selected = self.phrase_list.curselection()
        if not selected:
            return
        del self.phrases[selected[0]]
        self._save_phrases()
        self._render_phrases()

    def _close(self) -> None:
        self.commands.put(("stop", None))
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    MaskedLoveDesk(root)
    root.mainloop()


if __name__ == "__main__":
    main()
