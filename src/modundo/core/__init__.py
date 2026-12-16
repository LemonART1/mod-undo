# -*- coding: utf-8 -*-
"""Core logic of Mod Undo. No UI dependencies."""

from .paths import safe_target_path, validate_game_folder, validate_relative_path
from .service import ModUndoService, create_demo_service, default_data_dir, default_program_dir
from .store import (
    compare_tree,
    create_snapshot,
    list_restore_journals,
    load_manifest,
    prepare_snapshot,
    restore_changes,
    scan_tree,
    undo_restore,
)

__all__ = [
    "ModUndoService",
    "compare_tree",
    "create_demo_service",
    "create_snapshot",
    "default_data_dir",
    "default_program_dir",
    "list_restore_journals",
    "load_manifest",
    "prepare_snapshot",
    "restore_changes",
    "safe_target_path",
    "scan_tree",
    "undo_restore",
    "validate_game_folder",
    "validate_relative_path",
]
