# -*- coding: utf-8 -*-
"""Тесты ядра Mod Undo на временных папках."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from modundo import shell
from modundo.core.paths import validate_game_folder
from modundo.core.service import ModUndoService
from modundo.core.store import (
    blob_path,
    compare_tree,
    create_snapshot,
    load_manifest,
    manifest_path,
    restore_changes,
    undo_restore,
)


def write(path: Path, content: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def tree_hashes(root: Path) -> dict[str, str]:
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


@pytest.fixture()
def game(tmp_path):
    root = tmp_path / "game one"
    write(root / "Data" / "config.ini", b"original config\n")
    write(root / "Data" / "movies" / "intro.bik", b"original intro" * 20)
    write(root / "Bin" / "engine.dll", b"original engine" * 20)
    store = tmp_path / "store"
    result = create_snapshot(root, store, "game1", snapshot_id="snap1")
    manifest = load_manifest(Path(result["manifest_path"]))
    return root, store, manifest


def test_snapshot_and_compare_three_kinds(game):
    root, _store, manifest = game
    write(root / "Data" / "config.ini", b"modded config\n")
    write(root / "Data" / "textures" / "new.pak", b"new mod file")
    (root / "Data" / "movies" / "intro.bik").unlink()
    compared = compare_tree(root, manifest)
    assert compared["counts"] == {"added": 1, "changed": 1, "removed": 1}
    kinds = {change["path"]: change["kind"] for change in compared["changes"]}
    assert kinds["Data/config.ini"] == "changed"
    assert kinds["Data/textures/new.pak"] == "added"
    assert kinds["Data/movies/intro.bik"] == "removed"


def test_full_restore_byte_for_byte(game):
    root, store, manifest = game
    original = tree_hashes(root)
    write(root / "Data" / "config.ini", b"modded config\n")
    write(root / "Data" / "textures" / "new.pak", b"new mod file")
    (root / "Data" / "movies" / "intro.bik").unlink()
    compared = compare_tree(root, manifest)
    result = restore_changes(root, store, manifest, compared["changes"], "game1")
    assert result["errors"] == []
    assert tree_hashes(root) == original
    # Убранные файлы лежат в removed, а не удалены.
    removed = store / "removed" / result["restore_id"] / "files" / "Data" / "textures" / "new.pak"
    assert removed.is_file()


def test_partial_restore_only_selected(game):
    root, store, manifest = game
    write(root / "Data" / "config.ini", b"modded config\n")
    (root / "Data" / "movies" / "intro.bik").unlink()
    compared = compare_tree(root, manifest)
    only_config = [c for c in compared["changes"] if c["path"] == "Data/config.ini"]
    result = restore_changes(root, store, manifest, only_config, "game1")
    assert result["errors"] == []
    assert (root / "Data" / "config.ini").read_bytes() == b"original config\n"
    assert not (root / "Data" / "movies" / "intro.bik").exists()


def test_undo_restore_returns_modded_state(game):
    root, store, manifest = game
    write(root / "Data" / "config.ini", b"modded config\n")
    write(root / "Data" / "textures" / "new.pak", b"new mod file")
    (root / "Data" / "movies" / "intro.bik").unlink()
    modded = tree_hashes(root)
    compared = compare_tree(root, manifest)
    result = restore_changes(root, store, manifest, compared["changes"], "game1")
    assert result["errors"] == []
    undo = undo_restore(root, store, result["restore_id"])
    assert undo["errors"] == []
    assert tree_hashes(root) == modded


def test_corrupt_blob_does_not_overwrite_current(game):
    root, store, manifest = game
    write(root / "Data" / "config.ini", b"modded config\n")
    compared = compare_tree(root, manifest)
    entry = next(item for item in manifest["files"] if item["path"] == "Data/config.ini")
    blob = blob_path(store, entry["sha256"])
    blob.write_bytes(b"corrupt")
    result = restore_changes(root, store, manifest, compared["changes"], "game1")
    assert result["errors"]
    assert (root / "Data" / "config.ini").read_bytes() == b"modded config\n"


def test_interrupted_snapshot_is_not_visible(tmp_path, monkeypatch):
    root = tmp_path / "game"
    write(root / "a.txt", b"a" * 100)
    write(root / "b.txt", b"b" * 100)
    store = tmp_path / "store"

    import modundo.core.store as store_module

    original_copy = store_module._copy_blob_atomic
    calls = {"count": 0}

    def failing_copy(source, store_dir, expected_hash):
        calls["count"] += 1
        if calls["count"] > 1:
            raise OSError("simulated copy failure")
        return original_copy(source, store_dir, expected_hash)

    monkeypatch.setattr(store_module, "_copy_blob_atomic", failing_copy)
    with pytest.raises(OSError):
        create_snapshot(root, store, "game1", snapshot_id="broken")
    assert not manifest_path(store, "game1", "broken").exists()
    service = ModUndoService(tmp_path / "data", store_dir=store, program_dir=tmp_path / "program")
    added = service.add_game(root, game_id="game1")
    assert added["latest_snapshot_id"] is None


def test_forbidden_folders(tmp_path):
    store = tmp_path / "store"
    program = tmp_path / "program"
    home = Path.home()
    with pytest.raises(ValueError, match="folder_forbidden"):
        validate_game_folder("C:\\", store_dir=store, program_dir=program)
    with pytest.raises(ValueError, match="folder_forbidden"):
        validate_game_folder(Path("C:\\Windows"), store_dir=store, program_dir=program)
    with pytest.raises(ValueError, match="folder_forbidden"):
        validate_game_folder(home, store_dir=store, program_dir=program)
    with pytest.raises(ValueError, match="folder_forbidden"):
        validate_game_folder(store, store_dir=store, program_dir=program)
    with pytest.raises(ValueError, match="folder_forbidden"):
        validate_game_folder(tmp_path, store_dir=store, program_dir=program)


def test_junction_is_not_followed(tmp_path):
    root = tmp_path / "game"
    outside = tmp_path / "outside"
    write(root / "ok.txt", b"ok")
    write(outside / "secret.txt", b"secret")
    junction = root / "linked"
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        pytest.skip("junction creation is not available in this environment")
    store = tmp_path / "store"
    result = create_snapshot(root, store, "game1", snapshot_id="snapj")
    manifest = load_manifest(Path(result["manifest_path"]))
    paths = [item["path"] for item in manifest["files"]]
    assert paths == ["ok.txt"]
    assert any(item["path"] == "linked" for item in manifest["skipped"])


def test_manifest_path_traversal_rejected(game, tmp_path):
    root, store, manifest = game
    bad_path = manifest_path(store, "game1", "snap1")
    payload = json.loads(bad_path.read_text(encoding="utf-8"))
    payload["files"][0]["path"] = "../evil.txt"
    bad_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="path_unsafe"):
        load_manifest(bad_path)
    with pytest.raises(ValueError):
        compare_tree(root, payload)


def test_spaces_and_cyrillic_paths(tmp_path):
    root = tmp_path / "игра с пробелами"
    write(root / "данные" / "файл мода.dat", b"cyrillic content")
    store = tmp_path / "хранилище"
    result = create_snapshot(root, store, "игра", snapshot_id="snapc")
    manifest = load_manifest(Path(result["manifest_path"]))
    assert manifest["files"][0]["path"] == "данные/файл мода.dat"
    (root / "данные" / "файл мода.dat").write_bytes(b"changed")
    compared = compare_tree(root, manifest)
    assert compared["counts"] == {"added": 0, "changed": 1, "removed": 0}


def test_locked_file_records_error_and_others_continue(game, monkeypatch):
    root, store, manifest = game
    write(root / "Data" / "config.ini", b"modded config\n")
    (root / "Data" / "movies" / "intro.bik").unlink()
    compared = compare_tree(root, manifest)
    real_replace = os.replace
    config_abs = (root / "Data" / "config.ini").resolve()

    def failing_replace(src, dst):
        if Path(dst).resolve() == config_abs:
            raise PermissionError("locked")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", failing_replace)
    result = restore_changes(root, store, manifest, compared["changes"], "game1")
    assert any(error["path"] == "Data/config.ini" for error in result["errors"])
    assert (root / "Data" / "movies" / "intro.bik").exists()


def test_server_without_token_answers_403(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<html></html>", encoding="utf-8")
    server = shell.make_server(web, {"ping2": lambda body: {"ok": True}}, "secret-token")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_port
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/ping2",
            data=b"{}",
            headers={"Content-Type": "application/json", "Host": f"127.0.0.1:{port}"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request, timeout=5)
        assert raised.value.code == 403

        ok_request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/ping2",
            data=b"{}",
            headers={"Content-Type": "application/json", "Host": f"127.0.0.1:{port}", "X-Token": "secret-token"},
            method="POST",
        )
        with urllib.request.urlopen(ok_request, timeout=5) as response:
            assert response.status == 200
    finally:
        server.shutdown()
        server.server_close()


def test_strings_have_same_keys_in_both_languages():
    import re

    text = (Path(__file__).resolve().parents[1] / "src" / "modundo" / "web" / "strings.js").read_text(encoding="utf-8")
    en_block = text.split("en: {", 1)[1].split("\n  },", 1)[0]
    ru_block = text.split("ru: {", 1)[1].rsplit("\n  },", 1)[0]
    en_keys = re.findall(r"^\s{4}(\w+):", en_block, flags=re.M)
    ru_keys = re.findall(r"^\s{4}(\w+):", ru_block, flags=re.M)
    assert en_keys == ru_keys
    assert len(en_keys) > 30
