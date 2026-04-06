#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Filename: app.py
Author: Xiaochuan Qian
Date: 2026-4-6
Version: 1.0
Description: 
  This is a simple tftp server and web-based file manager. 
  Designed for simple hosting of files for tftp download.

License: MIT License
Contact: xiaochuanqian@icloud.com
Dependencies: Flask
"""


"""
Single-file Flask + TFTP file hosting app.

Run on Windows Server (PowerShell or CMD):
1) Install dependencies:
  pip install Flask

2) Optional app.conf file (same folder as app.py or app.exe):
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

3) Optional environment variables (override app.conf values):
  set APP_CONFIG=C:\\path\\to\\app.conf
   set WEB_HOST=0.0.0.0
   set WEB_PORT=8080
   set TFTP_HOST=0.0.0.0
   set TFTP_PORT=69
  set TFTP_TIMEOUT_SEC=5
  set TFTP_MAX_RETRIES=5
  set TFTP_MAX_BLKSIZE=65464
    set TFTP_FALLBACK_MTU=1500
   set FLASK_SECRET_KEY=change-me
  set UPLOAD_DIR=uploads

4) Start (use an Administrator shell if TFTP uses port 69):
   py app.py

5) Open web UI:
   http://<server-ip>:8080/

6) TFTP download example (from another machine):
   tftp <server-ip> GET <filename>

Notes:
- The app auto-creates app.conf template (if missing) and uploads/.
- When packaged as an exe, config and uploads are read from the exe folder.
- Flask and TFTP run concurrently in one process via threading.
- Web server binds to 0.0.0.0 (all IPv4 interfaces).
"""

import configparser
import errno
import logging
import os
import socket
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List

from flask import Flask, flash, jsonify, redirect, render_template_string, request, url_for
from werkzeug.utils import secure_filename


def get_runtime_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


RUNTIME_DIR = get_runtime_dir()


DEFAULT_CONFIG = {
    "web_host": "0.0.0.0",
    "web_port": "8080",
    "tftp_host": "0.0.0.0",
    "tftp_port": "69",
    "tftp_timeout_sec": "5",
    "tftp_max_retries": "5",
    "tftp_max_blksize": "65464",
    "tftp_fallback_mtu": "1500",
    "flask_secret_key": "dev-only-secret-key",
    "upload_dir": "uploads",
}


DEFAULT_CONFIG_TEXT = """[app]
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
"""


def resolve_config_path() -> Path:
    configured = os.getenv("APP_CONFIG", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return (RUNTIME_DIR / "app.conf").resolve()


CONFIG_PATH = resolve_config_path()


def ensure_default_config_file(path: Path) -> None:
    if path.exists():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG_TEXT, encoding="utf-8")
    except OSError:
        # If writing fails, app continues with defaults/env overrides.
        pass


def load_file_config(path: Path) -> dict[str, str]:
    parser = configparser.ConfigParser()
    values = DEFAULT_CONFIG.copy()
    if not path.exists():
        return values

    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, OSError):
        return values

    if parser.has_section("app"):
        for key in DEFAULT_CONFIG:
            raw = parser.get("app", key, fallback=values[key]).strip()
            values[key] = raw or values[key]
    return values


def get_config_value(env_name: str, file_key: str) -> str:
  env_value = os.getenv(env_name, "").strip()
  if env_value:
    return env_value
  return FILE_CONFIG.get(file_key, DEFAULT_CONFIG[file_key])


def parse_int(value: str, default: int) -> int:
  try:
    return int(value)
  except (TypeError, ValueError):
    return default


def env_int(name: str, default: int) -> int:
  value = os.getenv(name, "").strip()
  if not value:
    return default
  try:
    return int(value)
  except ValueError:
    return default


ensure_default_config_file(CONFIG_PATH)
FILE_CONFIG = load_file_config(CONFIG_PATH)

WEB_HOST = get_config_value("WEB_HOST", "web_host")
WEB_PORT = env_int("WEB_PORT", parse_int(FILE_CONFIG.get("web_port", DEFAULT_CONFIG["web_port"]), 8080))
TFTP_HOST = get_config_value("TFTP_HOST", "tftp_host")
TFTP_PORT = env_int("TFTP_PORT", parse_int(FILE_CONFIG.get("tftp_port", DEFAULT_CONFIG["tftp_port"]), 69))
TFTP_TIMEOUT_SEC = env_int(
    "TFTP_TIMEOUT_SEC",
    parse_int(FILE_CONFIG.get("tftp_timeout_sec", DEFAULT_CONFIG["tftp_timeout_sec"]), 5),
)
TFTP_MAX_RETRIES = env_int(
    "TFTP_MAX_RETRIES",
    parse_int(FILE_CONFIG.get("tftp_max_retries", DEFAULT_CONFIG["tftp_max_retries"]), 5),
)
TFTP_MAX_BLKSIZE = env_int(
    "TFTP_MAX_BLKSIZE",
    parse_int(FILE_CONFIG.get("tftp_max_blksize", DEFAULT_CONFIG["tftp_max_blksize"]), 65464),
)
TFTP_FALLBACK_MTU = env_int(
    "TFTP_FALLBACK_MTU",
    parse_int(FILE_CONFIG.get("tftp_fallback_mtu", DEFAULT_CONFIG["tftp_fallback_mtu"]), 1500),
)
UPLOAD_DIR_VALUE = get_config_value("UPLOAD_DIR", "upload_dir")
UPLOAD_DIR_RAW = Path(UPLOAD_DIR_VALUE)
UPLOAD_DIR = (UPLOAD_DIR_RAW if UPLOAD_DIR_RAW.is_absolute() else (RUNTIME_DIR / UPLOAD_DIR_RAW)).resolve()

app = Flask(__name__)
app.config["SECRET_KEY"] = get_config_value("FLASK_SECRET_KEY", "flask_secret_key")

file_lock = threading.Lock()
config_file_lock = threading.Lock()
runtime_tftp_lock = threading.Lock()
tftp_status_lock = threading.Lock()

runtime_tftp_settings = {
    "timeout_sec": max(1, TFTP_TIMEOUT_SEC),
    "max_retries": max(1, TFTP_MAX_RETRIES),
    "max_blksize": max(8, TFTP_MAX_BLKSIZE),
    "fallback_mtu": max(576, TFTP_FALLBACK_MTU),
}

tftp_status = {
    "active": False,
    "current": {},
    "last": {},
}


def get_runtime_tftp_timeout_sec() -> int:
    with runtime_tftp_lock:
        return int(runtime_tftp_settings["timeout_sec"])


def get_runtime_tftp_max_retries() -> int:
    with runtime_tftp_lock:
        return int(runtime_tftp_settings["max_retries"])


def get_runtime_tftp_max_blksize() -> int:
    with runtime_tftp_lock:
        return int(runtime_tftp_settings["max_blksize"])


def get_runtime_tftp_fallback_mtu() -> int:
    with runtime_tftp_lock:
        return int(runtime_tftp_settings["fallback_mtu"])


def set_runtime_tftp_fallback_mtu(new_mtu: int) -> int:
    safe = max(576, new_mtu)
    with runtime_tftp_lock:
        runtime_tftp_settings["fallback_mtu"] = safe
    return safe


def save_app_config_updates(updates: dict[str, str]) -> None:
    parser = configparser.ConfigParser()
    with config_file_lock:
        if CONFIG_PATH.exists():
            parser.read(CONFIG_PATH, encoding="utf-8")
        if not parser.has_section("app"):
            parser.add_section("app")
        for key, value in updates.items():
            parser.set("app", key, value)
            FILE_CONFIG[key] = value
        with CONFIG_PATH.open("w", encoding="utf-8") as cfg:
            parser.write(cfg)


def get_preferences_view_data() -> dict[str, str]:
    return {
        "web_host": WEB_HOST,
        "web_port": str(WEB_PORT),
        "tftp_host": TFTP_HOST,
        "tftp_port": str(TFTP_PORT),
        "tftp_timeout_sec": str(get_runtime_tftp_timeout_sec()),
        "tftp_max_retries": str(get_runtime_tftp_max_retries()),
        "tftp_max_blksize": str(get_runtime_tftp_max_blksize()),
        "tftp_fallback_mtu": str(get_runtime_tftp_fallback_mtu()),
        "flask_secret_key": app.config.get("SECRET_KEY", ""),
        "upload_dir": str(UPLOAD_DIR),
    }


def tftp_status_start(client_addr: tuple[str, int], requested_name: str, mode: str, options: dict[str, str]) -> None:
    with tftp_status_lock:
        tftp_status["active"] = True
        tftp_status["current"] = {
            "client": f"{client_addr[0]}:{client_addr[1]}",
            "requested_name": requested_name,
            "mode": mode,
            "options": dict(options),
            "status": "starting",
            "started_at": time.time(),
            "updated_at": time.time(),
            "bytes_sent": 0,
            "blksize": None,
            "windowsize": None,
            "path_mtu": None,
            "path_mtu_source": None,
            "file_size": None,
        }


def tftp_status_update(**fields: object) -> None:
    with tftp_status_lock:
        current = tftp_status.get("current", {})
        if not current:
            return
        current.update(fields)
        current["updated_at"] = time.time()
        tftp_status["current"] = current


def tftp_status_finish(**fields: object) -> None:
    with tftp_status_lock:
        current = dict(tftp_status.get("current", {}))
        current.update(fields)
        current["ended_at"] = time.time()
        current["updated_at"] = time.time()
        tftp_status["last"] = current
        tftp_status["current"] = {}
        tftp_status["active"] = False


def get_tftp_status_snapshot() -> dict[str, object]:
    with tftp_status_lock:
        return {
            "active": bool(tftp_status.get("active")),
            "current": dict(tftp_status.get("current", {})),
            "last": dict(tftp_status.get("last", {})),
        }


@dataclass
class FileEntry:
    filename: str
    stem: str
    extension: str
    size: int


def format_file_size(size_bytes: int) -> str:
  if size_bytes < 1024:
    return f"{size_bytes} B"

  units = ["KB", "MB", "GB", "TB"]
  value = float(size_bytes)
  unit_index = -1
  while value >= 1024 and unit_index < len(units) - 1:
    value /= 1024
    unit_index += 1

  if value >= 100:
    return f"{value:.0f} {units[unit_index]}"
  if value >= 10:
    return f"{value:.1f} {units[unit_index]}"
  return f"{value:.2f} {units[unit_index]}"


def ensure_upload_dir() -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def sanitize_filename(raw_name: str) -> str:
    candidate = secure_filename((raw_name or "").strip())
    if not candidate or candidate in {".", ".."}:
        raise ValueError("Invalid filename")
    return candidate


def resolve_upload_path(filename: str) -> Path:
    target = (UPLOAD_DIR / filename).resolve()
    upload_root = UPLOAD_DIR.resolve()
    if target.parent != upload_root:
        raise ValueError("Path traversal rejected")
    return target


def split_name(filename: str) -> tuple[str, str]:
    path = Path(filename)
    stem = path.stem
    extension = path.suffix[1:] if path.suffix.startswith(".") else ""
    return stem, extension


def build_filename(stem: str, extension: str) -> str:
    safe_stem = secure_filename((stem or "").strip())
    safe_extension = secure_filename((extension or "").strip().lstrip("."))

    if not safe_stem:
        raise ValueError("Filename part cannot be empty")

    full = f"{safe_stem}.{safe_extension}" if safe_extension else safe_stem
    return sanitize_filename(full)


def list_hosted_files() -> List[FileEntry]:
    entries: List[FileEntry] = []
    for item in sorted(UPLOAD_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_file():
            continue
        stem, extension = split_name(item.name)
        entries.append(
            FileEntry(
                filename=item.name,
                stem=stem,
                extension=extension,
                size=item.stat().st_size,
            )
        )
    return entries


def discover_ipv4_endpoints() -> List[str]:
    ips = {"127.0.0.1"}
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, family=socket.AF_INET):
            ip = info[4][0]
            if ip:
                ips.add(ip)
    except socket.gaierror:
        pass

    endpoints = []
    if WEB_HOST == "0.0.0.0":
        for ip in sorted(ips):
            endpoints.append(f"http://{ip}:{WEB_PORT}/")
    else:
        endpoints.append(f"http://{WEB_HOST}:{WEB_PORT}/")
    return endpoints


HTML_TEMPLATE = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>TFTP File Manager</title>
</head>
<body bgcolor="#c0c0c0" text="#000000">
  <center>
    <table border="2" cellpadding="8" cellspacing="0" width="980" bgcolor="#efefef">
      <tr>
        <td bgcolor="#000080">
          <font color="#ffffff"><b>TFTP File Manager</b></font>
        </td>
      </tr>
      <tr>
        <td>
          <p><b>Web binding:</b> {{ web_host }}:{{ web_port }} (all IPv4 interfaces when host is 0.0.0.0)</p>
          <p><b>TFTP binding:</b> {{ tftp_host }}:{{ tftp_port }}</p>
          <p><b>Reachable web URLs:</b></p>
          <ul>
            {% for endpoint in endpoints %}
              <li><a href="{{ endpoint }}">{{ endpoint }}</a></li>
            {% endfor %}
          </ul>
                    <p><a href="{{ url_for('preferences') }}">Preferences</a></p>

                    <table border="1" cellpadding="6" cellspacing="0" width="100%" bgcolor="#ffffff">
                        <tr bgcolor="#d9d9d9">
                            <td colspan="2"><b>Realtime TFTP Transfer Status</b></td>
                        </tr>
                        <tr>
                            <td width="220">State</td>
                            <td><span id="tftp-state">idle</span></td>
                        </tr>
                        <tr>
                            <td>Client</td>
                            <td><span id="tftp-client">-</span></td>
                        </tr>
                        <tr>
                            <td>File</td>
                            <td><span id="tftp-file">-</span></td>
                        </tr>
                        <tr>
                            <td>Bytes sent</td>
                            <td><span id="tftp-bytes">0</span></td>
                        </tr>
                        <tr>
                            <td>Throughput</td>
                            <td><span id="tftp-rate">-</span></td>
                        </tr>
                        <tr>
                            <td>Block / Window</td>
                            <td><span id="tftp-bw">-</span></td>
                        </tr>
                        <tr>
                            <td>Path MTU</td>
                            <td><span id="tftp-mtu">-</span></td>
                        </tr>
                    </table>

                    <br>

          {% with messages = get_flashed_messages(with_categories=true) %}
            {% if messages %}
              <table border="1" cellpadding="6" cellspacing="0" width="100%" bgcolor="#ffffff">
                {% for category, message in messages %}
                  <tr>
                    <td><b>[{{ category|upper }}]</b> {{ message }}</td>
                  </tr>
                {% endfor %}
              </table>
              <br>
            {% endif %}
          {% endwith %}

          <table border="1" cellpadding="6" cellspacing="0" width="100%" bgcolor="#ffffff">
            <tr bgcolor="#d9d9d9">
              <td colspan="2"><b>Upload New File</b></td>
            </tr>
            <tr>
              <td width="220">Select file</td>
              <td>
                <form action="{{ url_for('upload_file') }}" method="post" enctype="multipart/form-data">
                                    <input type="file" name="files" multiple required>
                  <input type="submit" value="Upload">
                </form>
              </td>
            </tr>
          </table>

          <br>

          <table border="1" cellpadding="6" cellspacing="0" width="100%" bgcolor="#ffffff">
            <tr bgcolor="#d9d9d9">
              <th>Filename</th>
              <th>Name</th>
              <th>Extension</th>
              <th>Size</th>
              <th>Rename</th>
              <th>Delete</th>
            </tr>
            {% if files %}
              {% for file in files %}
                <tr>
                  <td>{{ file.filename }}</td>
                  <td>{{ file.stem }}</td>
                  <td>{{ file.extension if file.extension else "(none)" }}</td>
                  <td title="{{ file.size }} bytes">{{ format_size(file.size) }}</td>
                  <td>
                    <form action="{{ url_for('rename_file') }}" method="post">
                      <input type="hidden" name="current_name" value="{{ file.filename }}">
                      <input type="text" name="new_filename" value="{{ file.filename }}" size="28" maxlength="140">
                      <input type="submit" value="Rename">
                    </form>
                  </td>
                  <td>
                    <form action="{{ url_for('delete_file') }}" method="post">
                      <input type="hidden" name="filename" value="{{ file.filename }}">
                      <input type="submit" value="Delete" onclick="return confirm('Delete {{ file.filename }}?');">
                    </form>
                  </td>
                </tr>
              {% endfor %}
            {% else %}
              <tr>
                <td colspan="6"><i>No files in uploads folder.</i></td>
              </tr>
            {% endif %}
          </table>
        </td>
      </tr>
    </table>
    <br>
    <table border="1" cellpadding="6" cellspacing="0" width="980" bgcolor="#efefef">
      <tr>
        <td align="center">
          <small>ver. 1.0 ©Copyright Xiaochuan Qian, 2026</small>
        </td>
      </tr>
    </table>
  </center>
    <script>
        function formatRate(rateKiB) {
            if (rateKiB === null || rateKiB === undefined || isNaN(rateKiB)) {
                return "-";
            }
            if (rateKiB >= 1024) {
                return (rateKiB / 1024).toFixed(2) + " MiB/s";
            }
            return Number(rateKiB).toFixed(1) + " KiB/s";
        }

        function chooseStatus(data) {
            if (data.active && data.current) {
                return data.current;
            }
            if (data.last) {
                return data.last;
            }
            return null;
        }

        function renderStatus(data) {
            const stateEl = document.getElementById("tftp-state");
            const clientEl = document.getElementById("tftp-client");
            const fileEl = document.getElementById("tftp-file");
            const bytesEl = document.getElementById("tftp-bytes");
            const rateEl = document.getElementById("tftp-rate");
            const bwEl = document.getElementById("tftp-bw");
            const mtuEl = document.getElementById("tftp-mtu");

            const status = chooseStatus(data);
            if (!status) {
                stateEl.textContent = "idle";
                clientEl.textContent = "-";
                fileEl.textContent = "-";
                bytesEl.textContent = "0";
                rateEl.textContent = "-";
                bwEl.textContent = "-";
                mtuEl.textContent = "-";
                return;
            }

            const statePrefix = data.active ? "active" : "last";
            stateEl.textContent = statePrefix + " / " + (status.status || "unknown");
            clientEl.textContent = status.client || "-";
            fileEl.textContent = status.file || status.requested_name || "-";
            bytesEl.textContent = String(status.bytes_sent || 0);
            rateEl.textContent = formatRate(status.rate_kib);

            const bwText = (status.blksize || "-") + " / " + (status.windowsize || "-");
            bwEl.textContent = bwText;

            const mtuSource = status.path_mtu_source ? (" (" + status.path_mtu_source + ")") : "";
            mtuEl.textContent = (status.path_mtu || "-") + mtuSource;
        }

        async function pollTftpStatus() {
            try {
                const response = await fetch("/api/tftp-status", { cache: "no-store" });
                if (!response.ok) {
                    return;
                }
                const data = await response.json();
                renderStatus(data);
            } catch (err) {
                // Keep UI stable when polling fails.
            }
        }

        setInterval(pollTftpStatus, 1000);
        pollTftpStatus();
    </script>
</body>
</html>
"""


PREFERENCES_TEMPLATE = """
<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>TFTP Preferences</title>
</head>
<body bgcolor="#c0c0c0" text="#000000">
    <center>
        <table border="2" cellpadding="8" cellspacing="0" width="980" bgcolor="#efefef">
            <tr>
                <td bgcolor="#000080">
                    <font color="#ffffff"><b>Preferences</b></font>
                </td>
            </tr>
            <tr>
                <td>
                    <p><a href="{{ url_for('index') }}">Back to File Manager</a></p>
                    <p><b>Config file:</b> {{ config_path }}</p>

                    {% with messages = get_flashed_messages(with_categories=true) %}
                        {% if messages %}
                            <table border="1" cellpadding="6" cellspacing="0" width="100%" bgcolor="#ffffff">
                                {% for category, message in messages %}
                                    <tr>
                                        <td><b>[{{ category|upper }}]</b> {{ message }}</td>
                                    </tr>
                                {% endfor %}
                            </table>
                            <br>
                        {% endif %}
                    {% endwith %}

                    <table border="1" cellpadding="6" cellspacing="0" width="100%" bgcolor="#ffffff">
                        <tr bgcolor="#d9d9d9">
                            <th>Setting</th>
                            <th>Value</th>
                            <th>Notes</th>
                        </tr>
                        <tr><td>web_host</td><td>{{ settings.web_host }}</td><td>Restart required</td></tr>
                        <tr><td>web_port</td><td>{{ settings.web_port }}</td><td>Restart required</td></tr>
                        <tr><td>tftp_host</td><td>{{ settings.tftp_host }}</td><td>Restart required</td></tr>
                        <tr><td>tftp_port</td><td>{{ settings.tftp_port }}</td><td>Restart required</td></tr>
                        <tr><td>tftp_timeout_sec</td><td>{{ settings.tftp_timeout_sec }}</td><td>Runtime</td></tr>
                        <tr><td>tftp_max_retries</td><td>{{ settings.tftp_max_retries }}</td><td>Runtime</td></tr>
                        <tr><td>tftp_max_blksize</td><td>{{ settings.tftp_max_blksize }}</td><td>Runtime</td></tr>
                        <tr><td>tftp_fallback_mtu</td><td>{{ settings.tftp_fallback_mtu }}</td><td>Runtime</td></tr>
                        <tr><td>flask_secret_key</td><td>{{ settings.flask_secret_key }}</td><td>Restart recommended</td></tr>
                        <tr><td>upload_dir</td><td>{{ settings.upload_dir }}</td><td>Restart required</td></tr>
                    </table>

                    <br>

                    <table border="1" cellpadding="6" cellspacing="0" width="100%" bgcolor="#ffffff">
                        <tr bgcolor="#d9d9d9">
                            <td colspan="2"><b>Change MTU Fallback (Realtime)</b></td>
                        </tr>
                        <tr>
                            <td width="260">tftp_fallback_mtu</td>
                            <td>
                                <form action="{{ url_for('preferences') }}" method="post">
                                    <input type="number" name="tftp_fallback_mtu" value="{{ settings.tftp_fallback_mtu }}" min="{{ min_fallback_mtu }}" step="1" required>
                                    <input type="submit" value="Apply Now">
                                </form>
                                <small>Minimum allowed: {{ min_fallback_mtu }}. This applies to new transfers immediately and is saved to app.conf.</small>
                            </td>
                        </tr>
                    </table>
                </td>
            </tr>
        </table>
    </center>
</body>
</html>
"""


@app.route("/api/tftp-status", methods=["GET"])
def api_tftp_status():
        return jsonify(get_tftp_status_snapshot())


@app.route("/preferences", methods=["GET", "POST"])
def preferences():
        if request.method == "POST":
                raw = request.form.get("tftp_fallback_mtu", "").strip()
                if not raw:
                        flash("MTU value is required.", "error")
                        return redirect(url_for("preferences"))

                try:
                        mtu_value = int(raw)
                except ValueError:
                        flash("MTU must be an integer.", "error")
                        return redirect(url_for("preferences"))

                applied = set_runtime_tftp_fallback_mtu(mtu_value)
                try:
                        save_app_config_updates({"tftp_fallback_mtu": str(applied)})
                        flash(f"Updated tftp_fallback_mtu to {applied} (applies to new transfers immediately).", "success")
                except OSError as exc:
                        flash(f"MTU applied in memory, but failed to save config: {exc}", "error")
                return redirect(url_for("preferences"))

        settings = get_preferences_view_data()
        return render_template_string(
                PREFERENCES_TEMPLATE,
                settings=settings,
                config_path=str(CONFIG_PATH),
                min_fallback_mtu=TFTP_MIN_FALLBACK_MTU,
        )


@app.route("/", methods=["GET"])
def index():
    ensure_upload_dir()
    files = list_hosted_files()
    return render_template_string(
        HTML_TEMPLATE,
        files=files,
      format_size=format_file_size,
        endpoints=discover_ipv4_endpoints(),
        web_host=WEB_HOST,
        web_port=WEB_PORT,
        tftp_host=TFTP_HOST,
        tftp_port=TFTP_PORT,
    )


@app.route("/upload", methods=["POST"])
def upload_file():
    ensure_upload_dir()
    uploads = request.files.getlist("files")
    if not uploads:
        single = request.files.get("file")
        if single is not None:
            uploads = [single]

    uploads = [item for item in uploads if item is not None and item.filename]
    if not uploads:
        flash("No file selected for upload.", "error")
        return redirect(url_for("index"))

    success_files: list[str] = []
    failed_items: list[str] = []

    for upload in uploads:
        try:
            filename = sanitize_filename(upload.filename)
            target = resolve_upload_path(filename)
            with file_lock:
                upload.save(str(target))
            success_files.append(filename)
        except (ValueError, OSError) as exc:
            failed_items.append(f"{upload.filename}: {exc}")

    if success_files:
        preview = ", ".join(success_files[:5])
        suffix = " ..." if len(success_files) > 5 else ""
        flash(f"Uploaded {len(success_files)} file(s): {preview}{suffix}", "success")

    if failed_items:
        preview = " | ".join(failed_items[:3])
        suffix = " | ..." if len(failed_items) > 3 else ""
        flash(f"Failed {len(failed_items)} file(s): {preview}{suffix}", "error")

    return redirect(url_for("index"))


@app.route("/rename", methods=["POST"])
def rename_file():
  ensure_upload_dir()

  current_raw = request.form.get("current_name", "")
  new_filename_raw = request.form.get("new_filename", "")

  try:
    current_name = sanitize_filename(current_raw)
    desired_name = new_filename_raw.strip() or current_name
    new_name = sanitize_filename(desired_name)

    src = resolve_upload_path(current_name)
    dst = resolve_upload_path(new_name)

    with file_lock:
      if not src.exists() or not src.is_file():
        raise ValueError("Source file does not exist")
      if src == dst:
        flash("No changes detected.", "info")
        return redirect(url_for("index"))
      if dst.exists():
        raise ValueError("Target filename already exists")
      src.rename(dst)

    flash(f"Renamed: {current_name} -> {new_name}", "success")
  except ValueError as exc:
    flash(str(exc), "error")
  except OSError as exc:
    flash(f"Rename failed: {exc}", "error")

  return redirect(url_for("index"))


@app.route("/delete", methods=["POST"])
def delete_file():
    ensure_upload_dir()
    raw_name = request.form.get("filename", "")

    try:
        filename = sanitize_filename(raw_name)
        target = resolve_upload_path(filename)

        with file_lock:
            if not target.exists() or not target.is_file():
                raise ValueError("File does not exist")
            target.unlink()

        flash(f"Deleted: {filename}", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    except OSError as exc:
        flash(f"Delete failed: {exc}", "error")

    return redirect(url_for("index"))


TFTP_OPCODE_RRQ = 1
TFTP_OPCODE_DATA = 3
TFTP_OPCODE_ACK = 4
TFTP_OPCODE_ERROR = 5
TFTP_OPCODE_OACK = 6
TFTP_DEFAULT_BLOCK_SIZE = 512
TFTP_MIN_BLOCK_SIZE = 8
TFTP_PROTOCOL_MAX_BLOCK_SIZE = 65464
TFTP_DEFAULT_WINDOW_SIZE = 1
TFTP_MIN_WINDOW_SIZE = 1
TFTP_MAX_WINDOW_SIZE = 64
TFTP_IPV4_HEADER_BYTES = 20
TFTP_UDP_HEADER_BYTES = 8
TFTP_HEADER_BYTES = 4
TFTP_MIN_FALLBACK_MTU = 576


def build_tftp_error(code: int, message: str) -> bytes:
    return b"\x00\x05" + code.to_bytes(2, "big") + message.encode("ascii", "ignore") + b"\x00"


def build_tftp_data(block_number: int, payload: bytes) -> bytes:
    return b"\x00\x03" + block_number.to_bytes(2, "big") + payload


def build_tftp_oack(options: dict[str, str]) -> bytes:
  payload = bytearray(b"\x00\x06")
  for key, value in options.items():
    payload.extend(key.encode("ascii", "ignore"))
    payload.append(0)
    payload.extend(str(value).encode("ascii", "ignore"))
    payload.append(0)
  return bytes(payload)


def parse_rrq(packet: bytes) -> tuple[str, str, dict[str, str]] | None:
    if len(packet) < 4:
        return None
    opcode = int.from_bytes(packet[:2], "big")
    if opcode != TFTP_OPCODE_RRQ:
        return None

    fields = packet[2:].split(b"\x00")
    if len(fields) < 2:
        return None

    filename = fields[0].decode("utf-8", "ignore").strip()
    mode = fields[1].decode("ascii", "ignore").strip().lower()
    if not filename:
        return None

    options: dict[str, str] = {}
    index = 2
    while index + 1 < len(fields):
      key = fields[index].decode("ascii", "ignore").strip().lower()
      value = fields[index + 1].decode("ascii", "ignore").strip()
      if key:
        options[key] = value
      index += 2

    return filename, mode, options


def parse_ack(packet: bytes) -> int | None:
    if len(packet) < 4:
        return None
    opcode = int.from_bytes(packet[:2], "big")
    if opcode != TFTP_OPCODE_ACK:
        return None
    return int.from_bytes(packet[2:4], "big")


def parse_opcode(packet: bytes) -> int:
    if len(packet) < 2:
        return 0
    return int.from_bytes(packet[:2], "big")


def parse_requested_block_size(options: dict[str, str]) -> int | None:
    requested = options.get("blksize")
    if not requested:
        return None

    try:
        value = int(requested)
    except ValueError:
        return None

    if value < TFTP_MIN_BLOCK_SIZE:
        return TFTP_MIN_BLOCK_SIZE

    return value


def parse_requested_window_size(options: dict[str, str]) -> int | None:
    requested = options.get("windowsize")
    if not requested:
        return None

    try:
        value = int(requested)
    except ValueError:
        return None

    if value < TFTP_MIN_WINDOW_SIZE:
        return TFTP_MIN_WINDOW_SIZE
    return min(value, TFTP_MAX_WINDOW_SIZE)


def get_server_max_blksize() -> int:
    runtime_max = get_runtime_tftp_max_blksize()
    return max(TFTP_MIN_BLOCK_SIZE, min(runtime_max, TFTP_PROTOCOL_MAX_BLOCK_SIZE))


def estimate_path_safe_blksize(client_addr: tuple[str, int]) -> tuple[int, int, str]:
    mtu = None
    mtu_source = "fallback"
    ip_mtu_opt = getattr(socket, "IP_MTU", None)

    if ip_mtu_opt is not None:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect(client_addr)
                discovered = probe.getsockopt(socket.IPPROTO_IP, ip_mtu_opt)
                if discovered and discovered > 0:
                    mtu = discovered
                    mtu_source = "system"
        except OSError:
            mtu = None

    if mtu is None:
        mtu = max(TFTP_MIN_FALLBACK_MTU, get_runtime_tftp_fallback_mtu())

    payload_room = mtu - TFTP_IPV4_HEADER_BYTES - TFTP_UDP_HEADER_BYTES - TFTP_HEADER_BYTES
    return max(TFTP_MIN_BLOCK_SIZE, payload_room), mtu, mtu_source


def parse_tftp_error(packet: bytes) -> tuple[int, str] | None:
    if len(packet) < 5:
        return None
    if parse_opcode(packet) != TFTP_OPCODE_ERROR:
        return None
    code = int.from_bytes(packet[2:4], "big")
    message = packet[4:].split(b"\x00", 1)[0].decode("ascii", "ignore")
    return code, message


def wait_for_client_event(
    server_sock: socket.socket,
    client_addr: tuple[str, int],
) -> tuple[str, int | None]:
    response, responder = server_sock.recvfrom(2048)
    opcode = parse_opcode(response)

    if responder != client_addr:
        if opcode == TFTP_OPCODE_RRQ:
            send_tftp_error(server_sock, responder, 0, "Server busy, retry shortly")
        return "ignore", None

    if opcode == TFTP_OPCODE_ACK:
        return "ack", parse_ack(response)

    if opcode == TFTP_OPCODE_ERROR:
        err = parse_tftp_error(response)
        if err is None:
            logging.warning("Client sent malformed TFTP error: %s", client_addr)
        else:
            err_code, err_message = err
            logging.warning(
                "Client sent TFTP error: client=%s code=%s message=%s",
                client_addr,
                err_code,
                err_message,
            )
        return "error", None

    return "other", None


def negotiate_tftp_options(
    server_sock: socket.socket,
    client_addr: tuple[str, int],
    options: dict[str, str],
    file_size: int,
) -> tuple[int, int, int, str] | None:
    negotiated: dict[str, str] = {}

    requested_block_size = parse_requested_block_size(options)
    server_max_blksize = get_server_max_blksize()
    path_safe_blksize, path_mtu, path_mtu_source = estimate_path_safe_blksize(client_addr)
    effective_max_blksize = min(server_max_blksize, path_safe_blksize)

    if requested_block_size is None:
        block_size = min(TFTP_DEFAULT_BLOCK_SIZE, effective_max_blksize)
    else:
        block_size = min(requested_block_size, effective_max_blksize)
        if block_size != requested_block_size:
            logging.info(
                "TFTP blksize adjusted client=%s requested=%s effective=%s server_max=%s path_safe=%s path_mtu=%s path_mtu_source=%s",
                client_addr,
                requested_block_size,
                block_size,
                server_max_blksize,
                path_safe_blksize,
                path_mtu,
                path_mtu_source,
            )

    requested_window_size = parse_requested_window_size(options)
    window_size = requested_window_size or TFTP_DEFAULT_WINDOW_SIZE

    if requested_block_size is not None:
        negotiated["blksize"] = str(block_size)
    if requested_window_size is not None:
        negotiated["windowsize"] = str(window_size)
    if "tsize" in options:
        negotiated["tsize"] = str(file_size)

    if not negotiated:
        return block_size, window_size, path_mtu, path_mtu_source

    oack_packet = build_tftp_oack(negotiated)
    for attempt in range(get_runtime_tftp_max_retries()):
        try:
            server_sock.sendto(oack_packet, client_addr)
            while True:
                event, ack_block = wait_for_client_event(server_sock, client_addr)
                if event == "ignore" or event == "other":
                    continue
                if event == "error":
                    return None
                if event == "ack" and ack_block == 0:
                    return block_size, window_size, path_mtu, path_mtu_source
        except socket.timeout:
            if attempt == get_runtime_tftp_max_retries() - 1:
                logging.error("Timeout waiting ACK(0) for OACK from %s", client_addr)
            continue

    return None


def send_tftp_error(sock: socket.socket, addr: tuple[str, int], code: int, message: str) -> None:
    try:
        sock.sendto(build_tftp_error(code, message), addr)
    except OSError:
        logging.exception("Failed to send TFTP error to %s", addr)


def transfer_file_to_client(
    server_sock: socket.socket,
    client_addr: tuple[str, int],
    requested_name: str,
    mode: str,
    options: dict[str, str],
) -> None:
    started_at = time.monotonic()
    bytes_sent = 0
    status = "unknown"
    resolved_name = requested_name
    negotiated_blksize = TFTP_DEFAULT_BLOCK_SIZE
    negotiated_windowsize = TFTP_DEFAULT_WINDOW_SIZE
    transfer_path_mtu = 0
    transfer_path_mtu_source = "unknown"
    requested_blksize = options.get("blksize", "-")
    requested_windowsize = options.get("windowsize", "-")
    previous_timeout = server_sock.gettimeout()
    timeout_updated = False

    logging.info(
        "TFTP transfer START client=%s requested=%s mode=%s requested_blksize=%s requested_windowsize=%s",
        client_addr,
        requested_name,
        mode,
        requested_blksize,
        requested_windowsize,
    )
    tftp_status_start(client_addr, requested_name, mode, options)

    try:
        if mode not in {"octet", "netascii", ""}:
            # 4 = Illegal TFTP operation
            send_tftp_error(server_sock, client_addr, 4, "Unsupported transfer mode")
            status = "unsupported-mode"
            return

        try:
            safe_name = sanitize_filename(requested_name)
            file_path = resolve_upload_path(safe_name)
            resolved_name = file_path.name
        except ValueError:
            send_tftp_error(server_sock, client_addr, 2, "Access violation")
            status = "access-violation"
            return

        if not file_path.exists() or not file_path.is_file():
            # 1 = File not found
            send_tftp_error(server_sock, client_addr, 1, "File not found")
            status = "file-not-found"
            return

        server_sock.settimeout(get_runtime_tftp_timeout_sec())
        timeout_updated = True

        file_size = file_path.stat().st_size
        negotiated = negotiate_tftp_options(server_sock, client_addr, options, file_size)
        if negotiated is None:
            status = "oack-ack-timeout"
            return

        block_size, window_size, transfer_path_mtu, transfer_path_mtu_source = negotiated
        negotiated_blksize = block_size
        negotiated_windowsize = window_size

        logging.info(
            "TFTP transfer negotiated client=%s file=%s size=%s blksize=%s windowsize=%s path_mtu=%s path_mtu_source=%s",
            client_addr,
            file_path.name,
            file_size,
            block_size,
            window_size,
            transfer_path_mtu,
            transfer_path_mtu_source,
        )
        tftp_status_update(
            file=file_path.name,
            file_size=file_size,
            status="transferring",
            blksize=block_size,
            windowsize=window_size,
            path_mtu=transfer_path_mtu,
            path_mtu_source=transfer_path_mtu_source,
        )

        with file_path.open("rb") as source:
            next_block = 1
            while True:
                window_packets: list[tuple[int, bytes, int]] = []
                reached_eof = False

                for _ in range(max(window_size, 1)):
                    chunk = source.read(block_size)
                    packet = build_tftp_data(next_block, chunk)
                    window_packets.append((next_block, packet, len(chunk)))
                    if len(chunk) < block_size:
                        reached_eof = True
                    next_block = (next_block + 1) % 65536
                    if reached_eof:
                        break

                if not window_packets:
                    status = "completed"
                    return

                last_block_in_window = window_packets[-1][0]
                acknowledged = False
                for attempt in range(get_runtime_tftp_max_retries()):
                    try:
                        for _, packet, _ in window_packets:
                            server_sock.sendto(packet, client_addr)

                        while True:
                            event, ack_block = wait_for_client_event(server_sock, client_addr)
                            if event in {"ignore", "other"}:
                                continue
                            if event == "error":
                                status = "client-error"
                                return
                            if event == "ack" and ack_block == last_block_in_window:
                                acknowledged = True
                                break

                        if acknowledged:
                            break
                    except socket.timeout:
                        if attempt == get_runtime_tftp_max_retries() - 1:
                            logging.error(
                                "Timeout waiting ACK for window ending block %s from %s",
                                last_block_in_window,
                                client_addr,
                            )
                        continue
                    except OSError as exc:
                        if exc.errno == errno.EMSGSIZE:
                            status = "packet-too-large"
                            logging.error(
                                "TFTP packet too large for path: client=%s file=%s block=%s blksize=%s. "
                                "Lower blksize or MTU constraints apply.",
                                client_addr,
                                resolved_name,
                                last_block_in_window,
                                block_size,
                            )
                            return
                        raise

                if not acknowledged:
                    status = f"ack-timeout-block-{last_block_in_window}"
                    return

                bytes_sent += sum(length for _, _, length in window_packets)
                tftp_status_update(bytes_sent=bytes_sent, status="transferring")

                if reached_eof:
                    status = "completed"
                    return
    except OSError:
        status = "io-error"
        logging.exception("TFTP transfer failed for %s", resolved_name)
    finally:
        if timeout_updated:
            server_sock.settimeout(previous_timeout)
        elapsed = max(time.monotonic() - started_at, 0.0001)
        rate_kib = (bytes_sent / elapsed) / 1024.0
        logging.info(
            "TFTP transfer END client=%s file=%s status=%s bytes=%s elapsed=%.3fs rate=%.1f KiB/s blksize=%s windowsize=%s path_mtu=%s path_mtu_source=%s",
            client_addr,
            resolved_name,
            status,
            bytes_sent,
            elapsed,
            rate_kib,
            negotiated_blksize,
            negotiated_windowsize,
            transfer_path_mtu,
            transfer_path_mtu_source,
        )
        tftp_status_finish(
            client=f"{client_addr[0]}:{client_addr[1]}",
            file=resolved_name,
            status=status,
            bytes_sent=bytes_sent,
            elapsed=elapsed,
            rate_kib=rate_kib,
            blksize=negotiated_blksize,
            windowsize=negotiated_windowsize,
            path_mtu=transfer_path_mtu,
            path_mtu_source=transfer_path_mtu_source,
        )


def run_tftp_server() -> None:
    ensure_upload_dir()
    logging.info(
        "TFTP server is starting on %s:%s (timeout=%ss, retries=%s)",
        TFTP_HOST,
        TFTP_PORT,
        get_runtime_tftp_timeout_sec(),
        get_runtime_tftp_max_retries(),
    )

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server_sock:
            server_sock.bind((TFTP_HOST, TFTP_PORT))
            while True:
                data, client_addr = server_sock.recvfrom(2048)
                rrq = parse_rrq(data)
                if rrq is None:
                    send_tftp_error(server_sock, client_addr, 4, "Only RRQ is supported")
                    continue

                filename, mode, options = rrq
                logging.info("TFTP RRQ client=%s file=%s options=%s", client_addr, filename, options)
                transfer_file_to_client(server_sock, client_addr, filename, mode, options)
    except PermissionError:
        logging.exception(
            "TFTP failed to bind to %s:%s. Use Administrator privileges or change TFTP_PORT.",
            TFTP_HOST,
            TFTP_PORT,
        )
    except OSError:
        logging.exception(
            "TFTP socket error on %s:%s. Check firewall, privileges, or port usage.",
            TFTP_HOST,
            TFTP_PORT,
        )
    except Exception:
        logging.exception("Unexpected TFTP server error")


def print_startup_summary() -> None:
    endpoints = discover_ipv4_endpoints()
    logging.info("Runtime directory: %s", RUNTIME_DIR)
    logging.info("Config path: %s", CONFIG_PATH)
    logging.info("Web server host: %s", WEB_HOST)
    logging.info("Web server port: %s", WEB_PORT)
    logging.info("TFTP server host: %s", TFTP_HOST)
    logging.info("TFTP server port: %s", TFTP_PORT)
    logging.info("TFTP timeout (sec): %s", get_runtime_tftp_timeout_sec())
    logging.info("TFTP max retries: %s", get_runtime_tftp_max_retries())
    logging.info("TFTP max block size: %s", get_server_max_blksize())
    logging.info("TFTP max window size: %s", TFTP_MAX_WINDOW_SIZE)
    logging.info("TFTP fallback MTU: %s", max(TFTP_MIN_FALLBACK_MTU, get_runtime_tftp_fallback_mtu()))
    logging.info("Upload directory: %s", UPLOAD_DIR)
    for endpoint in endpoints:
        logging.info("Web URL: %s", endpoint)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ensure_upload_dir()

    tftp_thread = threading.Thread(target=run_tftp_server, name="tftp-server", daemon=True)
    tftp_thread.start()

    print_startup_summary()
    app.run(host=WEB_HOST, port=WEB_PORT, debug=False, threaded=True)
