# SmartSort — Intelligent Download Organizer

A lightweight, cross-platform desktop utility that automatically monitors, analyzes, and organizes files downloaded by users.

> **Operating Systems Course Project — Semester 5**

---

## Features (Milestones 1–8)

- **Extension-based classification** — 100+ file extensions mapped to a hierarchical category tree
- **Filename keyword analysis** — descriptive names matched against category keywords
- **Metadata & content analysis** — bounded text extraction from PDF, DOCX, EPUB, TXT, MD, RST
- **TF-IDF semantic classification** — pure-Python bag-of-words similarity over category descriptions/keywords
- **Custom rules engine** — priority-ordered user rules override the classifier; create, edit, enable/disable, and reorder from the Rules panel
- **Rule learning prompt** — after correcting a file in the Review Queue, optionally encode the correction as a reusable filename rule
- **Confidence routing** — auto-move, suggest, or send to the Review Queue based on tuned thresholds
- **Interactive Review Queue** — accept the suggestion, move to another category, or dismiss
- **Safe file moves** — atomic rename on same filesystem; copy-verify-delete across filesystems
- **Conflict resolution** — automatic `file (1).pdf` renaming, never silent overwrites
- **Activity history** — every operation recorded in SQLite with undo support
- **Filterable history** — search by filename, filter by status or category, and inspect original/destination paths
- **Dashboard insights** — status counters, recent activity, and a category distribution chart
- **Category management** — editable tree with create/edit/delete, enable/disable, and re-seed defaults
- **Full settings parity** — watched directories, thresholds, extraction limits, workers, monitoring, automation, and notifications
- **In-app notifications** — dismissible banners for review requests, successful moves, and errors
- **Conflict-aware undo** — restore any successful move; existing files are renamed instead of overwritten
- **Classification cache** — bounded LRU cache keyed by path, size, mtime, and thresholds
- **Rotating logs** — 5 MB log files with 3 backups for post-mortem diagnostics
- **Crash-resilient errors** — partial cross-filesystem copies are rolled back and unhandled exceptions are logged
- **Watched directory management** — add/remove directories from the Settings panel
- **Automatic background monitoring** — Watchdog observers detect new files as they appear
- **Download-completion detection** — size-polling stability checker + platform file-lock probe
- **Temp-file handling** — `.part` / `.crdownload` files wait for the browser's final rename
- **Live monitoring dashboard** — start/stop toggle, watch status, and a live event log
- **Cross-platform** — Windows, Linux, macOS via a single codebase
- **Packaged builds** — PyInstaller specs and build scripts for Windows, Linux, and macOS
- **System tray controls** — close to keep monitoring, reopen, organize now, or quit from the tray

## Quick Start

```bash
# 1. Create a virtual environment
python -m venv .venv

# Windows:
.venv\Scripts\activate
# Linux/macOS:
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run the application
python -m app.main

# 4. Run tests
pip install -r requirements-dev.txt
pytest tests/ -v
```

## Building a Standalone Executable

PyInstaller specs live in `packaging/`. Build scripts install
`requirements-build.txt` and produce a self-contained folder in `dist/`.

```powershell
# Windows
.\packaging\build_windows.ps1 -Clean
# Output: dist\SmartSort\SmartSort.exe
```

```bash
# Linux
chmod +x packaging/build_linux.sh
./packaging/build_linux.sh
# Output: dist/SmartSort/SmartSort

# macOS (.app bundle)
chmod +x packaging/build_macos.sh
./packaging/build_macos.sh
# Output: dist/SmartSort.app
```

The specs bundle `resources/categories_default.json` and collect the
platform-specific `watchdog` observer modules. `.github/workflows/ci.yml`
runs the test suite on Windows, Linux, and macOS and builds the Windows/Linux
artifacts on every push.

## Project Structure

```
smart-sort/
├── app/
│   ├── main.py                    # Entry point
│   ├── core/
│   │   ├── classification/        # Multi-stage pipeline (extension → filename → TF-IDF)
│   │   ├── extraction/            # Bounded PDF/DOCX/EPUB/TXT extractors
│   │   ├── rules/                 # Priority rule engine + starter rules
│   │   ├── file_ops/              # safe_move, conflict resolution
│   │   ├── monitoring/            # Watchdog, event queue, stability, dedup
│   │   ├── history/               # Operation recording + undo
│   │   └── sync/                  # Per-path locks (PathLockManager)
│   ├── platform/                  # OS adapters (Windows/Linux/macOS)
│   ├── database/                  # SQLite layer (WAL mode + migrations)
│   ├── services/                  # OrganizerService coordinator
│   └── ui/                        # PySide6 panels + system tray
├── resources/
│   └── categories_default.json   # Default category hierarchy
├── tests/
│   ├── unit/                     # pytest unit tests
│   └── integration/              # Monitoring + classification workflows
├── requirements.txt
└── requirements-dev.txt
```

PyInstaller specs and build scripts live in `packaging/`; cross-platform CI
configuration lives in `.github/workflows/ci.yml`.

## OS Concepts Demonstrated

| Concept | Where |
|---|---|
| **Filesystem monitoring** | `watchdog` (Milestone 2) |
| **Directory traversal** | `OrganizerService.organize_existing_files()` using `os.scandir()` |
| **File metadata access** | `FileTypeClassifier` — extension lookup without opening files |
| **Safe file I/O** | `safe_move()` — atomic rename vs. copy-verify-delete |
| **Multithreading** | `ThreadPoolExecutor`, `QThread` workers |
| **Synchronization** | `PathLockManager` (per-path mutex), `threading.RLock` on config |
| **Memory management** | Bounded extraction: size, page, character and time limits |
| **OS abstraction** | `PlatformAdapter` hides Win/Linux/macOS differences |
| **IPC via signals** | Qt signals carry results across thread boundaries |

## Classification Pipeline

```
File detected
     ↓
Stage 0: User rules (highest priority match wins)
     ↓ (no rule matched)
Stage 1: Extension → category (zero I/O)
     ↓ (if confidence < auto_confirm_threshold)
Stage 2: Filename keyword analysis
     ↓
Stage 3: Bounded document extraction (PDF/DOCX/EPUB/TXT)
     ↓
Stage 4: TF-IDF semantic classification
     ↓
Stage 5: Confidence threshold decision
     ↓
Auto-move · Suggest (Review Queue) · Manual review
```

## Milestone Status

- [x] **M1** Foundation — extension classification, safe moves, UI shell, SQLite history
- [x] **M2** Filesystem monitoring — Watchdog, download-completion detection, live dashboard
- [x] **M3** Intelligent classification — filename/metadata/content analysis, TF-IDF, Review Queue
- [x] **M4** Custom rules — priority engine, built-in starters, Rules CRUD UI, learning prompt
- [x] **M5** Full UI polish and notifications
- [x] **M6** Undo, conflict handling, error recovery, caching, rotating logs
- [x] **M7** Cross-platform validation and packaging
- [x] **M8** System tray integration

## Platform Notes

### Windows
- Full unit/integration suite passes on Windows (Python 3.13).
- Data: `%LOCALAPPDATA%\SmartSort` · config: `%APPDATA%\SmartSort` · logs: `%LOCALAPPDATA%\SmartSort\Logs`.
- Download detection uses mandatory file locking (open `rb` probe).
- Build: `packaging\build_windows.ps1` → `dist\SmartSort\SmartSort.exe`.

### Linux
- XDG paths: `~/.config/smartsort`, `~/.local/share/smartsort`, `~/.cache/smartsort`.
- Open-file detection scans `/proc/<pid>/fd`, with `fcntl` advisory locking as fallback.
- For large download folders raise the inotify watch limit:
  `sudo sysctl fs.inotify.max_user_watches=524288`.
- Tests run on Ubuntu in CI; build: `packaging/build_linux.sh` → `dist/SmartSort/SmartSort`.
- Tray support needs a StatusNotifier/XEmbed host; GNOME may require an extension.

### macOS
- Data/config: `~/Library/Application Support/SmartSort` · logs: `~/Library/Logs/SmartSort`.
- Advisory `fcntl` locking; `/proc` is unavailable.
- Tests run on macOS in CI; build: `packaging/build_macos.sh` → `dist/SmartSort.app`.
- Tray icon appears in the macOS menu bar.
- Not manually validated on Apple hardware yet.

## Technology Stack

| Component | Library |
|---|---|
| GUI | PySide6 |
| FS monitoring | watchdog |
| PDF extraction | pypdf (stdlib fallback) |
| DOCX extraction | stdlib `zipfile` + `xml.etree` |
| EPUB extraction | stdlib `zipfile` + `html.parser` |
| Text analysis | Built-in pure-Python TF-IDF |
| Custom rules | Built-in priority condition engine (stdlib) |
| Database | SQLite (stdlib) |
| Paths | platformdirs + pathlib |
| Packaging | PyInstaller (per-platform specs) |
| Testing | pytest |

## License

University course project — not for redistribution.
