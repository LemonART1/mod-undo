# -*- coding: utf-8 -*-
"""Снимки файлов игры, comparison, restore и undo поверх content addressed store."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .paths import is_link_or_junction, safe_target_path, validate_relative_path


@dataclass(frozen=True)
class FileEntry:
    path: str
    size: int
    mtime_ns: int
    sha256: str


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def blob_path(store_dir: Path, sha256: str) -> Path:
    return Path(store_dir) / "objects" / sha256[:2] / sha256


def verify_blob(store_dir: Path, sha256: str) -> Path:
    path = blob_path(store_dir, sha256)
    if not path.is_file() or is_link_or_junction(path):
        raise ValueError("blob_missing")
    if hash_file(path) != sha256:
        raise ValueError("blob_corrupt")
    return path


def _fsync_file(path: Path) -> None:
    try:
        descriptor = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError:
        pass


def atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.tmp")
    temp.write_bytes(data)
    _fsync_file(temp)
    os.replace(temp, dest)


def atomic_write_json(dest: Path, payload: dict) -> None:
    atomic_write_bytes(dest, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def scan_tree(root: Path, progress=None) -> tuple[dict[str, FileEntry], list[dict]]:
    root = Path(root).resolve()
    entries: dict[str, FileEntry] = {}
    skipped: list[dict] = []
    total_seen = 0
    for current, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        safe_dirs = []
        for dirname in dirnames:
            child = current_path / dirname
            if is_link_or_junction(child):
                skipped.append({"path": child.relative_to(root).as_posix(), "reason": "link"})
            else:
                safe_dirs.append(dirname)
        dirnames[:] = safe_dirs
        for filename in filenames:
            path = current_path / filename
            rel = path.relative_to(root).as_posix()
            total_seen += 1
            if progress:
                progress(total_seen, rel)
            if is_link_or_junction(path):
                skipped.append({"path": rel, "reason": "link"})
                continue
            if not path.is_file():
                skipped.append({"path": rel, "reason": "not_file"})
                continue
            try:
                stat = path.stat()
                digest = hash_file(path)
            except PermissionError:
                skipped.append({"path": rel, "reason": "locked"})
                continue
            entries[rel] = FileEntry(path=rel, size=stat.st_size, mtime_ns=stat.st_mtime_ns, sha256=digest)
    return entries, skipped


def prepare_snapshot(root: Path, store_dir: Path, progress=None) -> dict:
    entries, skipped = scan_tree(root, progress=progress)
    unique: dict[str, int] = {}
    for entry in entries.values():
        unique[entry.sha256] = entry.size
    required = 0
    existing = 0
    for digest, size in unique.items():
        dest = blob_path(store_dir, digest)
        if dest.is_file() and not is_link_or_junction(dest):
            try:
                if hash_file(dest) == digest:
                    existing += size
                    continue
            except OSError:
                pass
        required += size
    usage_root = Path(store_dir)
    while not usage_root.exists() and usage_root.parent != usage_root:
        usage_root = usage_root.parent
    try:
        free = shutil.disk_usage(usage_root).free
    except OSError:
        free = 0
    return {
        "entries": entries,
        "skipped": skipped,
        "unique_hashes": unique,
        "required_bytes": required,
        "existing_bytes": existing,
        "free_bytes": free,
        "file_count": len(entries),
        "total_bytes": sum(entry.size for entry in entries.values()),
    }


def _copy_blob_atomic(source: Path, store_dir: Path, expected_hash: str) -> Path:
    dest = blob_path(store_dir, expected_hash)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name(f".blob-{uuid.uuid4().hex}.tmp")
    try:
        shutil.copyfile(source, temp)
        _fsync_file(temp)
        actual = hash_file(temp)
        if actual != expected_hash:
            raise ValueError("snapshot_changed")
        if dest.exists():
            if not is_link_or_junction(dest) and hash_file(dest) == expected_hash:
                temp.unlink(missing_ok=True)
                return dest
        os.replace(temp, dest)
        return dest
    except Exception:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def copy_blobs(root: Path, store_dir: Path, prepared: dict, progress=None) -> None:
    entries: dict[str, FileEntry] = prepared["entries"]
    by_hash: dict[str, FileEntry] = {}
    for entry in entries.values():
        by_hash.setdefault(entry.sha256, entry)
    hashes = sorted(by_hash)
    for index, digest in enumerate(hashes, start=1):
        if progress:
            progress(index, len(hashes), by_hash[digest].path)
        dest = blob_path(store_dir, digest)
        if dest.is_file() and not is_link_or_junction(dest):
            try:
                if hash_file(dest) == digest:
                    continue
            except OSError:
                pass
        _copy_blob_atomic(Path(root) / by_hash[digest].path, store_dir, digest)


def manifest_path(store_dir: Path, game_id: str, snapshot_id: str) -> Path:
    return Path(store_dir) / "snapshots" / game_id / f"{snapshot_id}.json"


def write_manifest(store_dir: Path, game_id: str, snapshot_id: str, root: Path, prepared: dict) -> Path:
    payload = {
        "version": 1,
        "snapshot_id": snapshot_id,
        "game_id": game_id,
        "created_at": utc_now_iso(),
        "files": [
            {"path": entry.path, "size": entry.size, "mtime_ns": entry.mtime_ns, "sha256": entry.sha256}
            for entry in sorted(prepared["entries"].values(), key=lambda item: item.path.lower())
        ],
        "skipped": prepared.get("skipped", []),
    }
    dest = manifest_path(store_dir, game_id, snapshot_id)
    atomic_write_json(dest, payload)
    return dest


def load_manifest(path: Path) -> dict:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as error:
        raise ValueError("manifest_invalid") from error
    if not isinstance(payload, dict) or payload.get("version") != 1 or not isinstance(payload.get("files"), list):
        raise ValueError("manifest_invalid")
    for item in payload["files"]:
        if not isinstance(item, dict):
            raise ValueError("manifest_invalid")
        validate_relative_path(str(item.get("path", "")))
        digest = str(item.get("sha256", ""))
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest.lower()):
            raise ValueError("manifest_invalid")
        item["path"] = validate_relative_path(str(item["path"]))
        item["path"] = "/".join(item["path"])
        item["size"] = int(item.get("size", 0))
        item["sha256"] = digest.lower()
    return payload


def create_snapshot(root: Path, store_dir: Path, game_id: str, snapshot_id: str | None = None, progress=None) -> dict:
    snapshot_id = snapshot_id or new_snapshot_id()
    prepared = prepare_snapshot(root, store_dir)
    copy_blobs(root, store_dir, prepared, progress=progress)
    path = write_manifest(store_dir, game_id, snapshot_id, root, prepared)
    return {"snapshot_id": snapshot_id, "manifest_path": str(path), "prepared": prepared}


def new_snapshot_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def compare_tree(root: Path, manifest: dict, progress=None) -> dict:
    root_path = Path(root)
    # Сначала проверяем все пути манифеста, даже если файлов уже нет.
    manifest_map: dict[str, dict] = {}
    for item in manifest.get("files", []):
        validate_relative_path(item["path"])
        safe_target_path(root_path, item["path"])
        manifest_map[item["path"]] = item
    current, skipped = scan_tree(root_path, progress=progress)
    # Пропущенное (занято, ссылка) при снимке или сейчас не сравниваем: про эти файлы ничего не известно.
    unknown = [str(item.get("path", "")) for item in skipped + list(manifest.get("skipped") or [])]

    def is_unknown(rel: str) -> bool:
        return any(rel == path or rel.startswith(path + "/") for path in unknown if path)

    changes = []
    for rel in sorted(current, key=str.lower):
        entry = current[rel]
        old = manifest_map.get(rel)
        if is_unknown(rel):
            continue
        if old is None:
            changes.append(_change(rel, "added", entry.size, entry.sha256, None, entry.size))
        elif entry.sha256 != old["sha256"] or entry.size != int(old["size"]):
            changes.append(_change(rel, "changed", entry.size, entry.sha256, old["sha256"], entry.size))
    for rel in sorted(manifest_map, key=str.lower):
        if rel not in current and not is_unknown(rel):
            old = manifest_map[rel]
            changes.append(_change(rel, "removed", int(old["size"]), None, old["sha256"], int(old["size"])))
    changes.sort(key=lambda item: item["path"].lower())
    counts = {"added": 0, "changed": 0, "removed": 0}
    for change in changes:
        counts[change["kind"]] += 1
    return {"changes": changes, "counts": counts, "skipped": skipped, "current": current, "manifest_map": manifest_map}


def _change(path: str, kind: str, size: int, current_hash: str | None, snapshot_hash: str | None, snapshot_size: int) -> dict:
    return {
        "path": path,
        "kind": kind,
        "size": int(size),
        "current_sha256": current_hash,
        "snapshot_sha256": snapshot_hash,
        "snapshot_size": int(snapshot_size),
    }


class Journal:
    def __init__(self, path: Path, header: dict):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a", encoding="utf-8")
        self._write(header)
        self.index = 0

    def _write(self, payload: dict) -> None:
        self.handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.handle.flush()
        os.fsync(self.handle.fileno())

    def action(self, payload: dict) -> int:
        self.index += 1
        event = {"type": "action", "index": self.index, **payload}
        self._write(event)
        return self.index

    def event(self, payload: dict) -> None:
        self._write(payload)

    def close(self) -> None:
        self.handle.close()


def _copy_to_temp_verified(source: Path, dest_dir: Path, expected_hash: str | None = None) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    temp = dest_dir / f".modundo-{uuid.uuid4().hex}.tmp"
    shutil.copyfile(source, temp)
    _fsync_file(temp)
    if expected_hash is not None and hash_file(temp) != expected_hash:
        temp.unlink(missing_ok=True)
        raise ValueError("blob_corrupt")
    return temp


def _install_from_file(source: Path, dest: Path, expected_hash: str | None = None) -> None:
    temp = _copy_to_temp_verified(source, dest.parent, expected_hash)
    try:
        os.replace(temp, dest)
    except PermissionError as error:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise PermissionError("file_locked") from error
    except Exception:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _move_current_to_removed(current: Path, removed_dest: Path, expected_hash: str | None = None) -> None:
    removed_dest.parent.mkdir(parents=True, exist_ok=True)
    if removed_dest.exists():
        raise ValueError("removed_exists")
    temp = _copy_to_temp_verified(current, removed_dest.parent, expected_hash)
    try:
        os.replace(temp, removed_dest)
    except Exception:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    try:
        current.unlink()
    except PermissionError as error:
        raise PermissionError("file_locked") from error


def restore_changes(root: Path, store_dir: Path, manifest: dict, changes: list[dict], game_id: str, progress=None) -> dict:
    root_path = Path(root)
    store = Path(store_dir)
    restore_id = new_snapshot_id()
    removed_root = store / "removed" / restore_id
    journal_path = removed_root / "journal.jsonl"
    journal = Journal(journal_path, {
        "type": "header",
        "restore_id": restore_id,
        "game_id": game_id,
        "snapshot_id": manifest.get("snapshot_id"),
        "started_at": utc_now_iso(),
    })
    restored = 0
    removed_count = 0
    errors: list[dict] = []
    changes = sorted(changes, key=lambda item: item.get("kind") != "added")
    try:
        for position, change in enumerate(changes, start=1):
            if progress:
                progress(position, len(changes), change.get("path", ""))
            rel = str(change.get("path", ""))
            kind = str(change.get("kind", ""))
            try:
                target = safe_target_path(root_path, rel)
                removed_dest = removed_root / "files" / Path(*validate_relative_path(rel))
                if kind == "added":
                    if not target.is_file() or is_link_or_junction(target):
                        raise ValueError("file_missing")
                    _move_current_to_removed(target, removed_dest, change.get("current_sha256"))
                    journal.action({"action": "remove_added", "path": rel, "hash": change.get("current_sha256"), "size": change.get("size"), "removed_rel": rel})
                    removed_count += 1
                    restored += 1
                elif kind == "changed":
                    snapshot_hash = str(change.get("snapshot_sha256") or "")
                    blob = verify_blob(store, snapshot_hash)
                    temp = _copy_to_temp_verified(blob, target.parent, snapshot_hash)
                    try:
                        _move_current_to_removed(target, removed_dest, change.get("current_sha256"))
                    except Exception:
                        try:
                            temp.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise
                    try:
                        os.replace(temp, target)
                    except PermissionError as error:
                        # Пытаемся вернуть текущий файл на место из removed копии.
                        try:
                            _install_from_file(removed_dest, target, change.get("current_sha256"))
                        except Exception:
                            pass
                        raise PermissionError("file_locked") from error
                    journal.action({
                        "action": "replace_changed",
                        "path": rel,
                        "hash": change.get("current_sha256"),
                        "snapshot_hash": snapshot_hash,
                        "size": change.get("size"),
                        "removed_rel": rel,
                    })
                    removed_count += 1
                    restored += 1
                elif kind == "removed":
                    snapshot_hash = str(change.get("snapshot_sha256") or "")
                    if target.exists():
                        raise ValueError("file_exists")
                    blob = verify_blob(store, snapshot_hash)
                    _install_from_file(blob, target, snapshot_hash)
                    journal.action({"action": "restore_deleted", "path": rel, "snapshot_hash": snapshot_hash, "size": change.get("size")})
                    restored += 1
                else:
                    raise ValueError("manifest_invalid")
            except PermissionError:
                errors.append({"path": rel, "error": "file_locked"})
                journal.event({"type": "error", "path": rel, "error": "file_locked"})
            except ValueError as error:
                code = str(error) or "error"
                errors.append({"path": rel, "error": code})
                journal.event({"type": "error", "path": rel, "error": code})
            except OSError:
                errors.append({"path": rel, "error": "file_locked"})
                journal.event({"type": "error", "path": rel, "error": "file_locked"})
    finally:
        journal.event({"type": "done", "restore_id": restore_id, "restored": restored, "removed_count": removed_count, "errors": errors, "finished_at": utc_now_iso()})
        journal.close()
    return {"restore_id": restore_id, "restored": restored, "removed_count": removed_count, "errors": errors, "journal_path": str(journal_path)}


def load_journal(store_dir: Path, restore_id: str) -> list[dict]:
    path = Path(store_dir) / "removed" / restore_id / "journal.jsonl"
    if not path.is_file():
        raise ValueError("restore_not_found")
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            events.append(json.loads(line))
    return events


def list_restore_journals(store_dir: Path, game_id: str | None = None) -> list[dict]:
    removed_root = Path(store_dir) / "removed"
    if not removed_root.is_dir():
        return []
    result = []
    for journal_path in sorted(removed_root.glob("*/journal.jsonl"), reverse=True):
        try:
            events = [json.loads(line) for line in journal_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        except Exception:
            continue
        header = next((event for event in events if event.get("type") == "header"), {})
        if game_id is not None and header.get("game_id") != game_id:
            continue
        done = next((event for event in reversed(events) if event.get("type") == "done"), {})
        actions = [event for event in events if event.get("type") == "action"]
        result.append({
            "restore_id": journal_path.parent.name,
            "game_id": header.get("game_id"),
            "snapshot_id": header.get("snapshot_id"),
            "started_at": header.get("started_at"),
            "finished_at": done.get("finished_at"),
            "restored": int(done.get("restored", len(actions)) or 0),
            "removed_count": int(done.get("removed_count", 0) or 0),
            "errors": done.get("errors", []),
            "undone": bool(done.get("undone")),
            "action_count": len(actions),
        })
    result.sort(key=lambda item: str(item.get("started_at") or ""), reverse=True)
    return result


def undo_restore(root: Path, store_dir: Path, restore_id: str, progress=None) -> dict:
    root_path = Path(root)
    store = Path(store_dir)
    removed_root = store / "removed" / restore_id
    events = load_journal(store, restore_id)
    header = next((event for event in events if event.get("type") == "header"), {})
    actions = [event for event in events if event.get("type") == "action"]
    undone_indexes = {event.get("index") for event in events if event.get("type") == "undo" and "index" in event}
    pending = [event for event in actions if event.get("index") not in undone_indexes]
    journal = Journal(removed_root / "journal.jsonl", {"type": "noop"})
    # Journal appends a noop header above; undo events below are the real record.
    restored = 0
    errors: list[dict] = []
    try:
        for position, event in enumerate(reversed(pending), start=1):
            rel = str(event.get("path", ""))
            if progress:
                progress(position, len(pending), rel)
            try:
                target = safe_target_path(root_path, rel)
                action = str(event.get("action", ""))
                if action == "remove_added":
                    source = removed_root / "files" / Path(*validate_relative_path(rel))
                    if target.exists():
                        raise ValueError("file_exists")
                    _install_from_file(source, target, event.get("hash"))
                    try:
                        source.unlink()
                    except OSError:
                        pass
                elif action == "restore_deleted":
                    if not target.is_file():
                        raise ValueError("file_missing")
                    undo_dest = removed_root / "undo" / Path(*validate_relative_path(rel))
                    _move_current_to_removed(target, undo_dest, event.get("snapshot_hash"))
                elif action == "replace_changed":
                    source = removed_root / "files" / Path(*validate_relative_path(rel))
                    undo_dest = removed_root / "undo" / Path(*validate_relative_path(rel))
                    _move_current_to_removed(target, undo_dest, event.get("snapshot_hash"))
                    try:
                        _install_from_file(source, target, event.get("hash"))
                    except Exception:
                        try:
                            _install_from_file(undo_dest, target, event.get("snapshot_hash"))
                        except Exception:
                            pass
                        raise
                else:
                    raise ValueError("manifest_invalid")
                journal.event({"type": "undo", "index": event.get("index"), "path": rel, "action": action})
                restored += 1
            except PermissionError:
                errors.append({"path": rel, "error": "file_locked"})
                journal.event({"type": "error", "path": rel, "error": "file_locked"})
            except ValueError as error:
                code = str(error) or "error"
                errors.append({"path": rel, "error": code})
                journal.event({"type": "error", "path": rel, "error": code})
            except OSError:
                errors.append({"path": rel, "error": "file_locked"})
                journal.event({"type": "error", "path": rel, "error": "file_locked"})
    finally:
        journal.event({"type": "done", "restore_id": restore_id, "undone": not errors, "restored": restored, "errors": errors, "finished_at": utc_now_iso()})
        journal.close()
    return {"restore_id": restore_id, "restored": restored, "errors": errors, "game_id": header.get("game_id")}
