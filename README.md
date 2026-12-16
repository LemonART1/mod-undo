[Русская версия](README.ru.md)

# Mod Undo

Snapshot a game folder before installing mods, then check what changed and restore the original files.
Removed or replaced files are first moved into the store, never deleted right away, and a restore can be undone.
Run it with `python -m modundo`, or try `python -m modundo --demo` with invented games in a temporary folder.

![Mod Undo main screen](docs/screenshot.png)

## How it works

1. Add a game folder.
2. Take a snapshot. Mod Undo scans every file, computes SHA-256 hashes, and copies the files into the store, deduplicated by hash. Before copying it shows how much new space is needed and how much is free.
3. Install mods as usual.
4. Check again. Mod Undo lists added, changed and removed files with sizes, and filters can show one kind at a time.
5. Restore everything, or only the files you ticked. Before restoring you confirm how many files will be processed.

The store defaults to `%LOCALAPPDATA%\mod-undo\store` and can be seen in the app data folder next to the saved game list. Snapshot manifests are written atomically only after every copy is made and verified, so an interrupted snapshot does not count as a snapshot.

## Safety rules

- Nothing is deleted outright. Files removed or replaced during a restore are first moved to `store\removed\<restore date>\files\` with the same relative path and recorded in a journal. Undo restore puts them back.
- The stored copy is verified by hash before it is used. If a copy is missing or damaged, the current file stays untouched and the error is shown for that file.
- New file content is written to a temporary file next to the target, verified, and only then moved into place with `os.replace`.
- Hard links and symbolic links are never used for stored copies, so a mod rewriting a game file cannot corrupt the snapshot copy.
- The scanner does not follow symbolic links or junctions and never leaves the game folder. Paths from a manifest are validated the same way before use.
- A busy file, for example while the game is running, produces a clear message for that file and the rest continue.
- Root folders, `Windows`, whole `Program Files` folders, the user profile folder, Desktop, Documents, the program folder and the store folder or their parents cannot be added as games.

## What Mod Undo cannot do

- It cannot tell a game update apart from mods. If you snapshot, the game updates itself, and then you restore, the update will be rolled back too. The restore dialog says this. After game updates, take a new snapshot.
- It cannot restore a file whose stored copy is missing or damaged. In that case it leaves the current file alone and reports the error.
- It skips symbolic links, junctions and unreadable files during scans and shows them in the skipped list on the check screen data.
- It does not uninstall mods cleanly for launchers that keep their own records outside the game folder. It only returns the folder contents to the snapshot state.
- It does not watch the folder in the background. Checks run when you press the button.

## Run from source

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install -e .
python -m modundo
```

Demo mode creates three invented games with real temporary files, so restore really works there:

```powershell
python -m modundo --demo
```

For screenshots and automation, serve-only mode prints the local address and does not open a window:

```powershell
python -m modundo --serve-only --demo
```

## Build

```powershell
.\scripts\build.ps1
```

The script creates a clean `.venv`, installs build dependencies, runs PyInstaller in onedir mode, copies `LICENSE` and `THIRD_PARTY.md` into the dist folder together with the Python license text in `licenses\`, and packs `dist\ModUndo-v1.0-win64.zip`.

## Tests

```powershell
python -m pytest -q
```

## License

MIT, Copyright (c) 2026 LemonART1. See `LICENSE` and `THIRD_PARTY.md`.

More from the author: [ModVault](https://modvault.space) and [Vault 3D](https://vault3d.app), also shown in the app sidebar promo.
