# -*- coding: utf-8 -*-
"""Точка входа Mod Undo: handlers поверх shell-каркаса и запуск окна или serve-only."""
from __future__ import annotations

import argparse
import os
import secrets
import shutil
import tempfile
import threading
from pathlib import Path

from . import shell
from .core.service import ModUndoService, create_demo_service, default_data_dir, remove_tree_quietly


def build_handlers(service: ModUndoService) -> dict:
    def state(body: dict) -> dict:
        return service.state(body.get("game_id"))

    def pick_game_folder(body: dict) -> dict:
        title = str(body.get("title") or "Select a folder")
        path = shell.pick_folder(title)
        if not path:
            return {"path": "", "state": service.state()}
        game = service.add_game(path)
        return {"path": path, "game": game, "state": service.state(str(game["id"]))}

    def open_folder(body: dict) -> dict:
        path = Path(str(body.get("path") or ""))
        if not path.is_dir():
            raise ValueError("folder_not_found")
        os.startfile(str(path))  # noqa: S606, локальная папка игры
        return {}

    return {
        "state": state,
        "pick_game_folder": pick_game_folder,
        "open_folder": open_folder,
        "prepare_snapshot": lambda body: service.prepare_snapshot(str(body.get("game_id") or "")),
        "confirm_snapshot": lambda body: service.confirm_snapshot(str(body.get("job_id") or "")),
        "check_game": lambda body: service.check_game(str(body.get("game_id") or "")),
        "restore": lambda body: service.restore(str(body.get("game_id") or ""), list(body.get("paths") or [])),
        "undo_restore": lambda body: service.undo_restore(str(body.get("game_id") or ""), str(body.get("restore_id") or "")),
        "job_status": lambda body: service.job_status(str(body.get("job_id") or "")),
    }


def run_app(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="modundo")
    parser.add_argument("--demo", action="store_true", help="Open with invented demo games in a temporary folder")
    parser.add_argument("--serve-only", action="store_true", help="Print the local URL and do not open a window")
    args = parser.parse_args(argv)

    web_dir = Path(__file__).resolve().parent / "web"
    temp_root: Path | None = None
    try:
        if args.demo:
            temp_root = Path(tempfile.mkdtemp(prefix="modundo-demo-"))
            service = create_demo_service(temp_root)
        else:
            service = ModUndoService(default_data_dir())
        handlers = build_handlers(service)

        if args.serve_only:
            title = "ModUndo"
            settings = Path(os.environ.get("LOCALAPPDATA", ".")) / title / "lang.txt"
            all_handlers = {"lang": shell.language_handler(settings), **handlers}
            token = secrets.token_urlsafe(24)
            server = shell.make_server(web_dir, all_handlers, token)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            print(f"http://127.0.0.1:{server.server_port}/?t={token}", flush=True)
            try:
                thread.join()
            except KeyboardInterrupt:
                pass
            finally:
                server.shutdown()
        else:
            shell.run(web_dir, handlers, title="ModUndo")
        return 0
    finally:
        if temp_root is not None:
            remove_tree_quietly(temp_root)


def main() -> int:
    return run_app()


if __name__ == "__main__":
    raise SystemExit(main())
