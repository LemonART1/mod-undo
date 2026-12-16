# -*- coding: utf-8 -*-
"""Каркас настольной программы: локальный сервер и окно Edge без адресной строки.

Только стандартная библиотека. Использование:

    from shell import run, pick_folder
    run("web", {"scan": lambda body: {...}}, title="Название")

Обработчик получает словарь из запроса и возвращает словарь. ValueError превращается
в понятную ошибку для пользователя.
"""
from __future__ import annotations

import json
import mimetypes
import os
import secrets
import shutil
import subprocess
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

IDLE_SECONDS = 15


def pick_folder(title: str = "Выберите папку") -> str:
    """Системный диалог выбора папки. Пустая строка, если пользователь отменил."""
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return filedialog.askdirectory(title=title, parent=root) or ""
    finally:
        root.destroy()


def language_handler(path: Path):
    """Выбранный язык хранится в файле: порт меняется при запуске, localStorage не переживает."""

    def handler(body: dict) -> dict:
        choice = body.get("set")
        if choice in ("en", "ru"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(choice, encoding="utf-8")
        try:
            saved = path.read_text(encoding="utf-8").strip()
        except OSError:
            saved = "en"
        return {"lang": saved if saved in ("en", "ru") else "en"}

    return handler


def make_server(web_dir: str | Path, handlers: dict, token: str) -> ThreadingHTTPServer:
    web = Path(web_dir).resolve()
    state = {"seen": time.monotonic() + IDLE_SECONDS, "busy": 0}
    dialog_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # тишина в консоли
            pass

        def _local(self) -> bool:
            # Защита от DNS rebinding: принимаем только обращения по локальному адресу.
            host = self.headers.get("Host", "")
            return host == f"127.0.0.1:{self.server.server_port}"

        def _send(self, status: int, data: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, status: int, data: dict) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self):
            if not self._local():
                return self._json(403, {"error": "Запрещено"})
            path = self.path.split("?", 1)[0].lstrip("/") or "index.html"
            target = (web / path).resolve()
            if not target.is_relative_to(web) or not target.is_file():
                return self._json(404, {"error": "Не найдено"})
            kind = "text/javascript" if target.suffix == ".js" else mimetypes.guess_type(target.name)[0]
            self._send(200, target.read_bytes(), f"{kind or 'application/octet-stream'}; charset=utf-8")

        def do_POST(self):
            token_ok = secrets.compare_digest(self.headers.get("X-Token", ""), token)
            if not self._local() or not token_ok:
                return self._json(403, {"error": "Запрещено"})
            name = self.path.removeprefix("/api/")
            state["seen"] = time.monotonic()
            if name == "ping":
                return self._json(200, {})
            handler = handlers.get(name)
            if handler is None:
                return self._json(404, {"error": "Неизвестная команда"})
            state["busy"] += 1
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                if name.startswith("pick"):
                    with dialog_lock:
                        result = handler(body)
                else:
                    result = handler(body)
                self._json(200, result or {})
            except ValueError as error:
                self._json(400, {"error": str(error)})
            except Exception as error:  # окно не должно зависать из-за непредвиденной ошибки
                self._json(500, {"error": f"Внутренняя ошибка: {error}"})
            finally:
                state["busy"] -= 1
                state["seen"] = time.monotonic()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.state = state
    return server


def _find_edge() -> str | None:
    found = shutil.which("msedge")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if base:
            path = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if path.is_file():
                return str(path)
    return None


def run(web_dir: str | Path, handlers: dict, title: str = "App", size: tuple[int, int] = (1200, 780)) -> None:
    settings = Path(os.environ.get("LOCALAPPDATA", ".")) / title / "lang.txt"
    handlers = {"lang": language_handler(settings), **handlers}
    token = secrets.token_urlsafe(24)
    server = make_server(web_dir, handlers, token)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/?t={token}"

    edge = _find_edge()
    if edge:
        profile = Path(os.environ.get("LOCALAPPDATA", ".")) / title / "window"
        subprocess.Popen([
            edge, f"--app={url}", f"--user-data-dir={profile}",
            f"--window-size={size[0]},{size[1]}", "--no-first-run", "--no-default-browser-check",
        ])
    else:
        webbrowser.open(url)

    # Фоновые окна браузер притормаживает, поэтому запас большой.
    try:
        while server.state["busy"] or time.monotonic() - server.state["seen"] < IDLE_SECONDS * 6:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    server.shutdown()
