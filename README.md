# TFTP Web File Manager

A single-file Python application that combines:
- A Flask web UI for upload/list/rename/delete
- A built-in TFTP download server sharing the same `uploads/` folder
- Realtime transfer status in the web UI
- A `Preferences` page for runtime tuning (including MTU fallback)

## Features

- Upload files from browser
- List hosted files with readable size
- Rename files (full filename in one field)
- Delete files
- TFTP RRQ download support
- TFTP option negotiation support:
  - `blksize`
  - `windowsize` (if client supports it)
  - `tsize`
- Realtime transfer status panel in web UI
- Runtime MTU fallback update in Preferences page
- Config file support (`app.conf`)
- Exe/frozen-friendly runtime path logic

## Project Files

- `app.py`: Main application (Flask + TFTP + templates)
- `app.conf`: Runtime configuration
- `uploads/`: Hosted files folder for both web UI and TFTP

## Run From Source

### 1) Install dependencies

```bash
pip install Flask
```

### 2) Start app

```bash
python app.py
```

If using TFTP port `69`, run with admin privileges (Windows/macOS/Linux requirement for privileged ports).

### 3) Open web UI

- `http://<server-ip>:8080/`
- Preferences page: `http://<server-ip>:8080/preferences`

## Configuration (`app.conf`)

Example:

```ini
[app]
web_host = 0.0.0.0
web_port = 8080
tftp_host = 0.0.0.0
tftp_port = 69
tftp_timeout_sec = 5
tftp_max_retries = 5
tftp_max_blksize = 65464
tftp_fallback_mtu = 1500
flask_secret_key = change-me
upload_dir = uploads
```

Environment variables override config values.

## Build on macOS: no Python env required for end users

You can build a self-contained macOS executable so users do not need Python installed.

### 1) Install PyInstaller

```bash
pip install pyinstaller
```

### 2) Build one-file executable

```bash
pyinstaller --onefile --name tftp-file-manager app.py
```

Output binary:

- `dist/tftp-file-manager`

### 3) Package runtime files beside the binary

```bash
mkdir -p release/uploads
cp dist/tftp-file-manager release/
cp app.conf release/
```

### 4) Run

```bash
./release/tftp-file-manager
```

This binary includes Python runtime internally, so target users do not need Python installed.

## Important: `.exe` for Windows from a Mac

A native Windows `.exe` is not reliably produced by building directly on macOS.

Recommended approach:
- Build on a Windows machine/VM, or
- Build in CI on a Windows runner (GitHub Actions/Azure DevOps)

## Build Windows `.exe` with GitHub Actions

This repository now includes:

- `.github/workflows/build-windows-exe.yml`

What it does:
- Runs on `windows-latest`
- Installs Python + `Flask` + `pyinstaller`
- Builds `tftp-file-manager.exe`
- Packages `app.conf`, `README.md`, and `uploads/`
- Uploads artifact named `tftp-file-manager-windows`

Triggers:
- Manual run: **Actions** -> **Build Windows EXE** -> **Run workflow**
- Push to `main`/`master` when relevant files change

How to download:
1. Open your workflow run in GitHub Actions.
2. Download artifact: `tftp-file-manager-windows`.
3. Extract and run `tftp-file-manager.exe` on Windows.

### Fastest practical route

1. Push this project to GitHub.
2. Use a Windows CI runner to run:

```powershell
pip install Flask pyinstaller
pyinstaller --onefile --name tftp-file-manager app.py
```

3. Collect artifact from `dist/tftp-file-manager.exe`.
4. Distribute `.exe` with `app.conf` and `uploads/` folder alongside it.

## Throughput Notes

If transfer speed is low:
- Ensure client supports and sends `windowsize` option.
- Check negotiated `blksize`/`windowsize` in logs.
- Tune `tftp_fallback_mtu` from Preferences page for your network.
- Avoid oversized UDP payloads that cause fragmentation/loss.

## Known Behavior

- Web server and TFTP server run in the same process.
- TFTP transfer handling is currently single active transfer flow (busy requests may be asked to retry).
- Runtime changes in Preferences (MTU fallback) apply to new transfers immediately and are persisted to `app.conf`.
