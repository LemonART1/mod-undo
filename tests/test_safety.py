from modundo.core.store import compare_tree, create_snapshot, load_manifest, restore_changes


def test_reappeared_file_is_not_overwritten(tmp_path):
    game, store = tmp_path / "game", tmp_path / "store"
    game.mkdir()
    (game / "a.bin").write_bytes(b"original")
    made = create_snapshot(game, store, "g")
    manifest = load_manifest(made["manifest_path"])
    (game / "a.bin").unlink()
    changes = compare_tree(game, manifest)["changes"]
    (game / "a.bin").write_bytes(b"put back by user")
    result = restore_changes(game, store, manifest, changes, "g")
    assert result["errors"] == [{"path": "a.bin", "error": "file_exists"}]
    assert (game / "a.bin").read_bytes() == b"put back by user"


def test_skipped_files_are_not_reported(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "busy.dat").write_bytes(b"x")
    manifest = {"version": 1, "files": [], "skipped": [{"path": "busy.dat", "reason": "locked"}]}
    assert compare_tree(game, manifest)["changes"] == []
