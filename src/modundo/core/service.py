# -*- coding: utf-8 -*-
"""Сервисный слой поверх ядра: реестр игр, фоновые задания и демо данные."""
from __future__ import annotations

import hashlib
import shutil
import sys
import threading
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

from .paths import validate_game_folder
from .store import (
    atomic_write_json,
    compare_tree,
    copy_blobs,
    create_snapshot,
    list_restore_journals,
    load_manifest,
    manifest_path,
    prepare_snapshot,
    restore_changes,
    undo_restore,
    utc_now_iso,
    write_manifest,
)


def default_data_dir() -> Path:
    base = Path(__import__("os").environ.get("LOCALAPPDATA") or Path.home())
    return base / "mod-undo"


def default_program_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    parents = Path(__file__).resolve().parents
    if len(parents) > 3 and parents[2].name == "src":
        return parents[3]
    return parents[1]


@dataclass
class Job:
    id: str
    kind: str
    game_id: str | None = None
    phase: str = "running"
    current: int = 0
    total: int = 0
    path: str = ""
    required_bytes: int = 0
    existing_bytes: int = 0
    free_bytes: int = 0
    file_count: int = 0
    error: str = ""
    result: dict = field(default_factory=dict)
    prepared: dict | None = None
    thread: threading.Thread | None = None


class ModUndoService:
    def __init__(self, data_dir: Path, store_dir: Path | None = None, program_dir: Path | None = None):
        self.data_dir = Path(data_dir)
        self.store_dir = Path(store_dir) if store_dir is not None else self.data_dir / "store"
        self.program_dir = Path(program_dir) if program_dir is not None else default_program_dir()
        self.games_file = self.data_dir / "games.json"
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._games = self._load_games()

    def _load_games(self) -> list[dict]:
        try:
            import json

            payload = json.loads(self.games_file.read_text(encoding="utf-8"))
            if isinstance(payload, list):
                return [item for item in payload if isinstance(item, dict) and item.get("id") and item.get("path")]
        except Exception:
            pass
        return []

    def _save_games(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.games_file, self._games)

    def _save_games_unlocked_data(self) -> None:
        self._save_games()

    def _find_game(self, game_id: str) -> dict:
        for game in self._games:
            if str(game.get("id")) == str(game_id):
                return game
        raise ValueError("unknown_game")

    def list_games(self) -> list[dict]:
        result = []
        for game in self._games:
            item = deepcopy(game)
            item["status"] = self._status_for(game)
            result.append(item)
        return result

    def _status_for(self, game: dict) -> dict:
        snapshot_id = game.get("latest_snapshot_id")
        if not snapshot_id:
            return {"kind": "no_snapshot", "changes": None}
        last = game.get("last_check") or {}
        counts = last.get("counts") if isinstance(last, dict) else None
        if isinstance(counts, dict):
            total = int(counts.get("added", 0)) + int(counts.get("changed", 0)) + int(counts.get("removed", 0))
            return {"kind": "clean" if total == 0 else "changes", "changes": total, "counts": counts}
        return {"kind": "snapshot", "changes": None}

    def add_game(self, path: str | Path, game_id: str | None = None, name: str | None = None) -> dict:
        resolved = validate_game_folder(path, store_dir=self.store_dir, program_dir=self.program_dir)
        for game in self._games:
            try:
                if Path(game.get("path", "")).resolve() == resolved:
                    return self._public_game(game)
            except OSError:
                continue
        gid = game_id or hashlib.sha256(str(resolved).lower().encode("utf-8")).hexdigest()[:12]
        game = {
            "id": gid,
            "name": name or resolved.name or str(resolved),
            "path": str(resolved),
            "created_at": utc_now_iso(),
            "latest_snapshot_id": None,
            "last_check": None,
        }
        self._games.append(game)
        self._save_games()
        return self._public_game(game)

    def _public_game(self, game: dict) -> dict:
        item = deepcopy(game)
        item["status"] = self._status_for(game)
        return item

    def get_game(self, game_id: str) -> dict:
        return self._public_game(self._find_game(game_id))

    def _manifest_for_game(self, game: dict) -> tuple[dict, Path]:
        snapshot_id = game.get("latest_snapshot_id")
        if not snapshot_id:
            raise ValueError("snapshot_missing")
        path = manifest_path(self.store_dir, str(game["id"]), str(snapshot_id))
        if not path.is_file():
            raise ValueError("snapshot_missing")
        return load_manifest(path), path

    def state(self, game_id: str | None = None) -> dict:
        games = self.list_games()
        if not games:
            return {"games": [], "selected": None, "changes": [], "counts": None, "history": []}
        selected = None
        for game in games:
            if str(game["id"]) == str(game_id):
                selected = game
                break
        if selected is None:
            selected = games[0]
        result = {
            "games": games,
            "selected": selected,
            "changes": [],
            "counts": None,
            "history": list_restore_journals(self.store_dir, str(selected["id"])),
            "skipped": [],
            "snapshot_total_bytes": 0,
        }
        if selected.get("latest_snapshot_id"):
            last = selected.get("last_check") or {}
            result["changes"] = last.get("changes", []) if isinstance(last, dict) else []
            result["counts"] = last.get("counts") if isinstance(last, dict) else None
            result["skipped"] = last.get("skipped", []) if isinstance(last, dict) else []
            result["snapshot_total_bytes"] = int(last.get("snapshot_total_bytes", 0) or 0)
        return result

    def _new_job(self, kind: str, game_id: str | None = None) -> Job:
        job = Job(id=hashlib.sha256(f"{kind}-{utc_now_iso()}-{threading.get_ident()}".encode()).hexdigest()[:16], kind=kind, game_id=game_id)
        with self._lock:
            self.jobs[job.id] = job
        return job

    def job_status(self, job_id: str) -> dict:
        with self._lock:
            job = self.jobs.get(str(job_id))
        if job is None:
            raise ValueError("job_not_found")
        return {
            "id": job.id,
            "kind": job.kind,
            "game_id": job.game_id,
            "phase": job.phase,
            "current": job.current,
            "total": job.total,
            "path": job.path,
            "required_bytes": job.required_bytes,
            "existing_bytes": job.existing_bytes,
            "free_bytes": job.free_bytes,
            "file_count": job.file_count,
            "error": job.error,
            "result": job.result,
        }

    def _progress(self, job: Job, current: int, total: int | None = None, path: str = "") -> None:
        job.current = int(current)
        if total is not None:
            job.total = int(total)
        job.path = str(path)

    def prepare_snapshot(self, game_id: str) -> dict:
        game = self._find_game(game_id)
        job = self._new_job("snapshot", str(game["id"]))

        def work() -> None:
            try:
                prepared = prepare_snapshot(
                    Path(game["path"]),
                    self.store_dir,
                    progress=lambda current, path: self._progress(job, current, 0, path),
                )
                job.prepared = prepared
                job.required_bytes = int(prepared["required_bytes"])
                job.existing_bytes = int(prepared["existing_bytes"])
                job.free_bytes = int(prepared["free_bytes"])
                job.file_count = int(prepared["file_count"])
                job.total = int(prepared["file_count"])
                job.current = int(prepared["file_count"])
                job.phase = "confirm"
                job.result = {
                    "required_bytes": job.required_bytes,
                    "existing_bytes": job.existing_bytes,
                    "free_bytes": job.free_bytes,
                    "file_count": job.file_count,
                    "total_bytes": int(prepared["total_bytes"]),
                }
            except Exception as error:
                job.phase = "error"
                job.error = str(error) or "snapshot_failed"

        job.thread = threading.Thread(target=work, daemon=True)
        job.thread.start()
        return self.job_status(job.id)

    def confirm_snapshot(self, job_id: str) -> dict:
        with self._lock:
            job = self.jobs.get(str(job_id))
        if job is None:
            raise ValueError("job_not_found")
        if job.phase != "confirm" or job.prepared is None:
            raise ValueError("job_not_ready")
        game = self._find_game(str(job.game_id))
        prepared = job.prepared
        job.phase = "running"
        job.current = 0

        def work() -> None:
            try:
                copy_blobs(
                    Path(game["path"]),
                    self.store_dir,
                    prepared,
                    progress=lambda current, total, path: self._progress(job, current, total, path),
                )
                from .store import new_snapshot_id

                snapshot_id = new_snapshot_id()
                manifest_path = write_manifest(self.store_dir, str(game["id"]), snapshot_id, Path(game["path"]), prepared)
                game["latest_snapshot_id"] = snapshot_id
                game["last_check"] = {
                    "counts": {"added": 0, "changed": 0, "removed": 0},
                    "changes": [],
                    "skipped": prepared.get("skipped", []),
                    "snapshot_total_bytes": int(prepared["total_bytes"]),
                    "checked_at": utc_now_iso(),
                }
                self._save_games()
                job.phase = "done"
                job.result = {"snapshot_id": snapshot_id, "manifest_path": str(manifest_path)}
                job.prepared = None
            except Exception as error:
                job.phase = "error"
                job.error = str(error) or "snapshot_failed"
                job.prepared = None

        job.thread = threading.Thread(target=work, daemon=True)
        job.thread.start()
        return self.job_status(job.id)

    def take_snapshot_sync(self, game_id: str) -> dict:
        game = self._find_game(game_id)
        result = create_snapshot(Path(game["path"]), self.store_dir, str(game["id"]))
        game["latest_snapshot_id"] = result["snapshot_id"]
        prepared = result["prepared"]
        game["last_check"] = {
            "counts": {"added": 0, "changed": 0, "removed": 0},
            "changes": [],
            "skipped": prepared.get("skipped", []),
            "snapshot_total_bytes": int(prepared["total_bytes"]),
            "checked_at": utc_now_iso(),
        }
        self._save_games()
        return result

    def check_game(self, game_id: str) -> dict:
        game = self._find_game(game_id)
        manifest, _path = self._manifest_for_game(game)
        job = self._new_job("check", str(game["id"]))

        def work() -> None:
            try:
                compared = compare_tree(
                    Path(game["path"]),
                    manifest,
                    progress=lambda current, path: self._progress(job, current, 0, path),
                )
                game["last_check"] = {
                    "counts": compared["counts"],
                    "changes": compared["changes"],
                    "skipped": compared["skipped"],
                    "snapshot_total_bytes": sum(int(item.get("size", 0)) for item in manifest.get("files", [])),
                    "checked_at": utc_now_iso(),
                }
                self._save_games()
                job.current = len(compared["current"])
                job.total = len(compared["current"])
                job.phase = "done"
                job.result = {"counts": compared["counts"], "changes": compared["changes"]}
            except Exception as error:
                job.phase = "error"
                job.error = str(error) or "check_failed"

        job.thread = threading.Thread(target=work, daemon=True)
        job.thread.start()
        return self.job_status(job.id)

    def restore(self, game_id: str, selected_paths: list[str]) -> dict:
        game = self._find_game(game_id)
        manifest, _path = self._manifest_for_game(game)
        last = game.get("last_check") or {}
        changes = last.get("changes") if isinstance(last, dict) else None
        if not isinstance(changes, list):
            compared = compare_tree(Path(game["path"]), manifest)
            changes = compared["changes"]
        wanted = set(str(item) for item in (selected_paths or []))
        chosen = [change for change in changes if str(change.get("path")) in wanted]
        if not chosen:
            raise ValueError("nothing_selected")
        job = self._new_job("restore", str(game["id"]))
        job.total = len(chosen)

        def work() -> None:
            try:
                result = restore_changes(
                    Path(game["path"]),
                    self.store_dir,
                    manifest,
                    chosen,
                    str(game["id"]),
                    progress=lambda current, total, path: self._progress(job, current, total, path),
                )
                job.phase = "done"
                job.result = result
                compared = compare_tree(Path(game["path"]), manifest)
                game["last_check"] = {
                    "counts": compared["counts"],
                    "changes": compared["changes"],
                    "skipped": compared["skipped"],
                    "snapshot_total_bytes": sum(int(item.get("size", 0)) for item in manifest.get("files", [])),
                    "checked_at": utc_now_iso(),
                }
                self._save_games()
            except Exception as error:
                job.phase = "error"
                job.error = str(error) or "restore_failed"

        job.thread = threading.Thread(target=work, daemon=True)
        job.thread.start()
        return self.job_status(job.id)

    def undo_restore(self, game_id: str, restore_id: str) -> dict:
        game = self._find_game(game_id)
        job = self._new_job("undo", str(game["id"]))

        def work() -> None:
            try:
                result = undo_restore(
                    Path(game["path"]),
                    self.store_dir,
                    str(restore_id),
                    progress=lambda current, total, path: self._progress(job, current, total, path),
                )
                job.phase = "done"
                job.result = result
                manifest, _path = self._manifest_for_game(game)
                compared = compare_tree(Path(game["path"]), manifest)
                game["last_check"] = {
                    "counts": compared["counts"],
                    "changes": compared["changes"],
                    "skipped": compared["skipped"],
                    "snapshot_total_bytes": sum(int(item.get("size", 0)) for item in manifest.get("files", [])),
                    "checked_at": utc_now_iso(),
                }
                self._save_games()
            except Exception as error:
                job.phase = "error"
                job.error = str(error) or "undo_failed"

        job.thread = threading.Thread(target=work, daemon=True)
        job.thread.start()
        return self.job_status(job.id)


def _write_demo_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def create_demo_service(data_dir: Path) -> ModUndoService:
    data_dir = Path(data_dir)
    store_dir = data_dir / "store"
    service = ModUndoService(data_dir, store_dir=store_dir)
    games_root = data_dir / "games"

    quest = games_root / "Example Quest"
    _write_demo_file(quest / "Data" / "config.ini", b"version=original\nfullscreen=false\n")
    _write_demo_file(quest / "Data" / "textures" / "armor.pak", b"ORIGINAL-ARMOR" * 64)
    _write_demo_file(quest / "Data" / "movies" / "intro.bik", b"ORIGINAL-INTRO" * 64)
    _write_demo_file(quest / "Bin" / "engine.dll", b"ORIGINAL-ENGINE" * 32)
    quest_game = service.add_game(quest, game_id="example-quest", name="Example Quest")
    service.take_snapshot_sync(str(quest_game["id"]))
    _write_demo_file(quest / "Data" / "config.ini", b"version=modded\nfullscreen=true\n")
    _write_demo_file(quest / "Data" / "textures" / "armor_new.pak", b"MOD-ARMOR" * 128)
    _write_demo_file(quest / "Bin" / "dinput8.dll", b"MOD-DINPUT" * 96)
    (quest / "Data" / "movies" / "intro.bik").unlink()
    service.check_game(str(quest_game["id"]))
    if service.jobs:
        for job in list(service.jobs.values()):
            if job.thread:
                job.thread.join(timeout=10)

    racer = games_root / "Sample Racer"
    _write_demo_file(racer / "cars" / "car.dat", b"RACER-CAR" * 80)
    _write_demo_file(racer / "tracks" / "track1.dat", b"RACER-TRACK" * 80)
    racer_game = service.add_game(racer, game_id="sample-racer", name="Sample Racer")
    service.take_snapshot_sync(str(racer_game["id"]))

    farm = games_root / "Demo Farm"
    _write_demo_file(farm / "crops.txt", b"wheat\ncorn\n")
    _write_demo_file(farm / "tools.dat", b"FARM-TOOLS" * 40)
    service.add_game(farm, game_id="demo-farm", name="Demo Farm")
    return service


def remove_tree_quietly(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
