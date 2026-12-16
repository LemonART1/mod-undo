# -*- coding: utf-8 -*-
"""Проверка папок игр и безопасных относительных путей."""
from __future__ import annotations

import os
from pathlib import Path


def is_link_or_junction(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
    except OSError:
        return True
    try:
        return path.is_junction()
    except (AttributeError, OSError):
        return False


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _same_or_inside(path: Path, parent: Path) -> bool:
    return path == parent or _is_relative_to(path, parent)


def _is_same_or_ancestor(path: Path, other: Path) -> bool:
    return path == other or _is_relative_to(other, path)


def validate_game_folder(path: str | Path, store_dir: str | Path | None = None, program_dir: str | Path | None = None) -> Path:
    candidate = Path(path)
    resolved = candidate.resolve()
    if str(resolved) == resolved.anchor:
        raise ValueError("folder_forbidden")

    drive = Path(resolved.anchor)
    exact_forbidden = [
        drive / "Windows",
        drive / "Program Files",
        drive / "Program Files (x86)",
        Path.home().resolve(),
        Path.home().resolve() / "Desktop",
        Path.home().resolve() / "Documents",
        Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop",
        Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Documents",
    ]
    for forbidden in exact_forbidden:
        try:
            forbidden = forbidden.resolve()
        except OSError:
            continue
        if resolved == forbidden:
            raise ValueError("folder_forbidden")

    # Папка пользователя и родительские папки запретных мест тоже опасны целиком.
    ancestor_forbidden = [Path.home().resolve()]
    for forbidden in list(exact_forbidden):
        ancestor_forbidden.append(forbidden.resolve())
    for forbidden in ancestor_forbidden:
        if _is_same_or_ancestor(resolved, forbidden):
            raise ValueError("folder_forbidden")

    system = Path(os.environ.get("SystemRoot", str(drive / "Windows"))).resolve()
    if _same_or_inside(resolved, system):
        raise ValueError("folder_forbidden")

    for protected in (store_dir, program_dir):
        if protected is None:
            continue
        protected_resolved = Path(protected).resolve()
        if _same_or_inside(resolved, protected_resolved) or _is_same_or_ancestor(resolved, protected_resolved):
            raise ValueError("folder_forbidden")
    if not candidate.exists():
        raise ValueError("folder_not_found")
    if not candidate.is_dir():
        raise ValueError("folder_not_directory")
    if is_link_or_junction(candidate):
        raise ValueError("folder_forbidden")
    return resolved


def validate_relative_path(rel: str) -> tuple[str, ...]:
    if not isinstance(rel, str) or not rel:
        raise ValueError("path_unsafe")
    if "\x00" in rel:
        raise ValueError("path_unsafe")
    normalized = rel.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) > 1 and normalized[1] == ":"):
        raise ValueError("path_unsafe")
    parts = tuple(part for part in normalized.split("/") if part not in ("", "."))
    if not parts or any(part == ".." for part in parts):
        raise ValueError("path_unsafe")
    return parts


def safe_target_path(game_root: Path, rel: str) -> Path:
    parts = validate_relative_path(rel)
    root = Path(game_root).resolve()
    target = root.joinpath(*parts)
    current = root
    for part in parts:
        current = current / part
        if current.exists() or current.is_symlink():
            if is_link_or_junction(current):
                raise ValueError("path_unsafe")
    resolved_parent = target.parent.resolve() if target.parent.exists() else None
    if resolved_parent is not None and not _same_or_inside(resolved_parent, root):
        raise ValueError("path_unsafe")
    if target.exists():
        if is_link_or_junction(target):
            raise ValueError("path_unsafe")
        try:
            target.resolve().relative_to(root)
        except ValueError as error:
            raise ValueError("path_unsafe") from error
    return target
