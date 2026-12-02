from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlparse

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from kiteconnect import KiteConnect
from niftybot_stage5.collection_status import stage5_collection_status


# =========================================================
# CONFIGURATION
# =========================================================

BASE_DIR = Path(__file__).resolve().parents[2]

load_dotenv(BASE_DIR / ".env")

API_KEY = os.getenv("KITE_API_KEY", "").strip()
API_SECRET = os.getenv("KITE_API_SECRET", "").strip()

TOKEN_FILE = BASE_DIR / ".secrets" / "access_token.json"
DB_FILE = Path(
    os.getenv("NIFTYBOT_MARKET_DB_FILE", BASE_DIR / "data" / "nifty_bot.sqlite3")
).expanduser()
COLLECTOR_FILE = BASE_DIR / "scripts" / "market_data_collector.py"
LOG_FILE = Path(
    os.getenv("NIFTYBOT_COLLECTOR_LOG_FILE", BASE_DIR / "logs" / "collector.log")
).expanduser()
SNAPSHOT_RUNNER_FILE = BASE_DIR / "scripts" / "option_chain_snapshot_runner.py"
SNAPSHOT_LOG_FILE = BASE_DIR / "logs" / "snapshot_runner.log"

app = FastAPI(title="NIFTY Bot Control Centre")

process: subprocess.Popen | None = None
process_lock = threading.Lock()
snapshot_runner_process: subprocess.Popen | None = None
snapshot_runner_lock = threading.Lock()


# =========================================================
# AUTHENTICATION STATUS
# =========================================================

def token_exists() -> bool:
    try:
        data = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        return bool(data.get("access_token"))
    except Exception:
        return False


# =========================================================
# COLLECTOR STATUS
# =========================================================

def external_collection_active() -> bool:
    collection = stage5_collection_status(
        BASE_DIR / "data", os.getenv("NIFTYBOT_STAGE5_SNAPSHOT_FILE")
    )
    return collection.get("state") in {"RECORDING", "FEED DISCONNECTED"}


def collector_status(collection: dict | None = None) -> str:
    global process

    if process is not None and process.poll() is None:
        return "RUNNING"
    if collection is None:
        collection = stage5_collection_status(
            BASE_DIR / "data", os.getenv("NIFTYBOT_STAGE5_SNAPSHOT_FILE")
        )
    if collection.get("state") in {"RECORDING", "FEED DISCONNECTED"}:
        return "RUNNING"

    return "STOPPED"


# =========================================================
# SNAPSHOT RUNNER STATUS
# =========================================================

def external_snapshot_runner_pids() -> list[int]:
    """Find snapshot runners launched outside this dashboard."""
    try:
        result = subprocess.run(
            ["ps", "-axo", "pid=,command="],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except Exception:
        return []

    found = []
    for line in result.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        command = parts[1]
        if pid == os.getpid() or "option_chain_snapshot_runner.py" not in command:
            continue

        try:
            cwd_result = subprocess.run(
                ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
                capture_output=True, text=True, timeout=3, check=False,
            )
            cwd_paths = [
                line[1:] for line in cwd_result.stdout.splitlines()
                if line.startswith("n")
            ]
            if str(BASE_DIR) in cwd_paths or str(SNAPSHOT_RUNNER_FILE) in command:
                found.append(pid)
        except Exception:
            if str(SNAPSHOT_RUNNER_FILE) in command:
                found.append(pid)

    return sorted(set(found))


def snapshot_runner_status_info() -> dict:
    global snapshot_runner_process

    if snapshot_runner_process is not None:
        if snapshot_runner_process.poll() is None:
            return {
                "status": "RUNNING",
                "pid": snapshot_runner_process.pid,
                "message": "Managed by this dashboard.",
            }
        snapshot_runner_process = None

    external = external_snapshot_runner_pids()
    if external:
        return {
            "status": "EXTERNAL",
            "pid": external[0],
            "message": (
                "Runner was started outside the dashboard. "
                "Stop it in its original Terminal before starting here."
            ),
        }

    return {
        "status": "STOPPED",
        "pid": None,
        "message": "Snapshot runner is not running.",
    }


def read_snapshot_logs(lines: int = 40) -> str:
    if not SNAPSHOT_LOG_FILE.exists():
        return "No snapshot runner log file yet."
    try:
        content = SNAPSHOT_LOG_FILE.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
        return "\n".join(content[-lines:])
    except Exception:
        return "Unable to read snapshot runner logs."


# =========================================================
# DATABASE STATUS
# =========================================================

def database_status() -> dict:
    result = {
        "tick_count": 0,
        "latest_tick": None,
        "latest_tick_age_seconds": None,
        "symbols": [],
        "latest_feed_event": None,
        "feed_status": "UNKNOWN",
        "error": None,
    }

    if not DB_FILE.exists():
        result["error"] = "Database not created yet"
        return result

    try:
        with sqlite3.connect(DB_FILE, timeout=5) as conn:

            result["tick_count"] = conn.execute(
                "SELECT COUNT(*) FROM market_ticks"
            ).fetchone()[0]

            row = conn.execute("""
                SELECT received_at, tradingsymbol, last_price
                FROM market_ticks
                ORDER BY id DESC
                LIMIT 1
            """).fetchone()

            if row:
                result["latest_tick"] = {
                    "received_at": row[0],
                    "symbol": row[1],
                    "price": row[2],
                }

                try:
                    tick_time = datetime.fromisoformat(
                        row[0].replace("Z", "+00:00")
                    )

                    age = (
                        datetime.now(timezone.utc) - tick_time
                    ).total_seconds()

                    result["latest_tick_age_seconds"] = max(
                        0, round(age, 1)
                    )

                except (ValueError, TypeError):
                    pass

            rows = conn.execute("""
                SELECT tradingsymbol, COUNT(*)
                FROM market_ticks
                GROUP BY tradingsymbol
                ORDER BY tradingsymbol
            """).fetchall()

            result["symbols"] = [
                {
                    "symbol": row[0],
                    "count": row[1],
                }
                for row in rows
            ]

            event = conn.execute("""
                SELECT event_time, event_type, details
                FROM feed_events
                ORDER BY id DESC
                LIMIT 1
            """).fetchone()

            if event:
                result["latest_feed_event"] = {
                    "time": event[0],
                    "type": event[1],
                    "details": event[2],
                }

                event_type = event[1]

                if event_type == "CONNECTED":
                    result["feed_status"] = "CONNECTED"

                elif event_type == "RECONNECT":
                    result["feed_status"] = "RECONNECTING"

                elif event_type in {
                    "CLOSED",
                    "ERROR",
                    "NO_RECONNECT",
                    "STOPPED",
                }:
                    result["feed_status"] = "DISCONNECTED"

    except Exception as exc:
        result["error"] = str(exc)

    return result


# =========================================================
# LOG READER
# =========================================================

def read_logs(lines: int = 40) -> str:

    if not LOG_FILE.exists():
        return "No collector log file yet."

    try:
        content = LOG_FILE.read_text(
            encoding="utf-8",
            errors="replace",
        ).splitlines()

        return "\n".join(content[-lines:])

    except Exception:
        return "Unable to read collector logs."


# =========================================================
# LOCAL ACCESS RESTRICTION
# =========================================================

@app.middleware("http")
async def local_only(request: Request, call_next):

    host = request.headers.get(
        "host", ""
    ).split(":")[0].lower()

    if host not in {"127.0.0.1", "localhost"}:
        return JSONResponse(
            {"error": "Local access only"},
            status_code=403,
        )

    origin = request.headers.get("origin")

    if origin:
        origin_host = (
            urlparse(origin).hostname or ""
        ).lower()

        if origin_host not in {
            "127.0.0.1",
            "localhost",
            "::1",
        }:
            return JSONResponse(
                {"error": "Local requests only"},
                status_code=403,
            )

    return await call_next(request)


# =========================================================
# DASHBOARD PAGE
# =========================================================

@app.get("/", response_class=HTMLResponse)
def dashboard():
    return HTML


# =========================================================
# STATUS API
# =========================================================

@app.get("/api/status")
def status():

    collection = stage5_collection_status(
        BASE_DIR / "data",
        os.getenv("NIFTYBOT_STAGE5_SNAPSHOT_FILE"),
    )
    return {
        "mode": "PAPER ONLY",
        "collector": collector_status(collection),
        "snapshot_runner": snapshot_runner_status_info(),
        "snapshot_logs": read_snapshot_logs(),
        "stage5_collection": collection,
        "kite_token": token_exists(),
        "database": database_status(),
        "logs": read_logs(),
    }


# =========================================================
# ZERODHA LOGIN URL
# =========================================================

@app.get("/api/login-url")
def login_url():

    if not API_KEY:
        return JSONResponse(
            {"error": "KITE_API_KEY is missing from .env"},
            status_code=400,
        )

    url = (
        "https://kite.zerodha.com/connect/login?"
        + urlencode({
            "v": "3",
            "api_key": API_KEY,
        })
    )

    return {"url": url}


# =========================================================
# ZERODHA AUTHENTICATION
# =========================================================

@app.post("/api/authenticate")
async def authenticate(request: Request):

    try:
        body = await request.json()
        request_token = str(
            body.get("request_token", "")
        ).strip()

    except Exception:
        return JSONResponse(
            {"error": "Invalid request"},
            status_code=400,
        )

    if not request_token:
        return JSONResponse(
            {"error": "Enter the request token"},
            status_code=400,
        )

    if not API_KEY or not API_SECRET:
        return JSONResponse(
            {"error": "Kite API credentials are missing from .env"},
            status_code=400,
        )

    try:
        kite = KiteConnect(api_key=API_KEY)

        session = kite.generate_session(
            request_token,
            api_secret=API_SECRET,
        )

        access_token = session.get("access_token")

        if not access_token:
            raise ValueError("No access token returned")

        secrets_dir = BASE_DIR / ".secrets"

        secrets_dir.mkdir(
            mode=0o700,
            parents=True,
            exist_ok=True,
        )

        os.chmod(secrets_dir, 0o700)

        temporary = (
            secrets_dir / "access_token.json.tmp"
        )

        payload = {
            "access_token": access_token,
            "created_at_utc": datetime.now(
                timezone.utc
            ).isoformat(),
            "note": (
                "Short-lived Kite token. "
                "Renew through manual login."
            ),
        }

        temporary.write_text(
            json.dumps(payload, indent=2),
            encoding="utf-8",
        )

        os.chmod(temporary, 0o600)

        temporary.replace(TOKEN_FILE)

        os.chmod(TOKEN_FILE, 0o600)

        return {
            "success": True,
            "message": "Kite authentication successful.",
        }

    except Exception:
        return JSONResponse(
            {
                "error": (
                    "Authentication failed. "
                    "Check the request token and try again."
                )
            },
            status_code=400,
        )


# =========================================================
# START COLLECTOR
# =========================================================

@app.post("/api/collector/start")
def start_collector():

    global process

    with process_lock:

        if ((process is not None and process.poll() is None)
                or external_collection_active()):
            return {
                "success": False,
                "message": "A collector is already running or recording Stage 5 snapshots.",
            }

        configured_snapshot_file = os.getenv("NIFTYBOT_STAGE5_SNAPSHOT_FILE")
        if configured_snapshot_file and Path(configured_snapshot_file).expanduser().exists():
            return {
                "success": False,
                "message": "Choose a new Stage 5 snapshot output path before starting collection.",
            }

        if not token_exists():
            return JSONResponse(
                {
                    "error": (
                        "Authenticate with Zerodha "
                        "before starting the collector."
                    )
                },
                status_code=400,
            )

        if not COLLECTOR_FILE.exists():
            return JSONResponse(
                {"error": "Collector script not found."},
                status_code=500,
            )

        LOG_FILE.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        try:
            log_handle = open(
                LOG_FILE,
                "a",
                encoding="utf-8",
            )

            process = subprocess.Popen(
                [
                    sys.executable,
                    str(COLLECTOR_FILE),
                ],
                cwd=BASE_DIR,
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

            log_handle.close()

            return {
                "success": True,
                "message": "Collector start requested.",
            }

        except Exception:
            return JSONResponse(
                {
                    "error": (
                        "Could not start the collector. "
                        "Check local logs."
                    )
                },
                status_code=500,
            )


# =========================================================
# STOP COLLECTOR
# =========================================================

@app.post("/api/collector/stop")
def stop_collector():

    global process

    with process_lock:

        if process is None or process.poll() is not None:
            if external_collection_active():
                return {
                    "success": False,
                    "message": (
                        "Collector was started outside this dashboard. "
                        "It is scheduled to stop at market close."
                    ),
                }
            return {
                "success": False,
                "message": "Collector is not running.",
            }

        try:
            process.send_signal(signal.SIGINT)

            process.wait(timeout=25)

            return {
                "success": True,
                "message": "Collector stopped gracefully.",
            }

        except subprocess.TimeoutExpired:
            return JSONResponse(
                {
                    "error": (
                        "Collector did not stop within "
                        "25 seconds. It has not been "
                        "force-killed. Check its logs."
                    )
                },
                status_code=500,
            )

        except Exception:
            return JSONResponse(
                {
                    "error": (
                        "Unable to stop collector. "
                        "Check its logs."
                    )
                },
                status_code=500,
            )


# =========================================================
# START SNAPSHOT RUNNER
# =========================================================

@app.post("/api/snapshot-runner/start")
def start_snapshot_runner():
    global snapshot_runner_process

    with snapshot_runner_lock:
        if snapshot_runner_process is not None and snapshot_runner_process.poll() is None:
            return {
                "success": False,
                "message": "Snapshot runner is already running under dashboard control.",
            }

        external = external_snapshot_runner_pids()
        if external:
            return JSONResponse(
                {
                    "success": False,
                    "error": (
                        f"An external snapshot runner is already running "
                        f"(PID {external[0]}). Stop it in its original Terminal "
                        "before starting from the dashboard."
                    ),
                },
                status_code=409,
            )

        if not SNAPSHOT_RUNNER_FILE.exists():
            return JSONResponse(
                {"error": "Snapshot runner script not found."},
                status_code=500,
            )

        SNAPSHOT_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(SNAPSHOT_LOG_FILE, "a", encoding="utf-8") as log_handle:
                snapshot_runner_process = subprocess.Popen(
                    [
                        sys.executable,
                        str(SNAPSHOT_RUNNER_FILE),
                        "--interval", "10",
                    ],
                    cwd=BASE_DIR,
                    stdin=subprocess.DEVNULL,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            return {
                "success": True,
                "message": (
                    f"Snapshot runner start requested. "
                    f"PID {snapshot_runner_process.pid}; interval 10 seconds."
                ),
            }
        except Exception:
            snapshot_runner_process = None
            return JSONResponse(
                {"error": "Could not start snapshot runner. Check its log."},
                status_code=500,
            )


# =========================================================
# STOP SNAPSHOT RUNNER
# =========================================================

@app.post("/api/snapshot-runner/stop")
def stop_snapshot_runner():
    global snapshot_runner_process

    with snapshot_runner_lock:
        if snapshot_runner_process is None or snapshot_runner_process.poll() is not None:
            external = external_snapshot_runner_pids()
            if external:
                return {
                    "success": False,
                    "message": (
                        f"PID {external[0]} is externally managed. "
                        "Stop it in its original Terminal."
                    ),
                }
            return {
                "success": False,
                "message": "Dashboard-managed snapshot runner is not running.",
            }

        try:
            os.killpg(snapshot_runner_process.pid, signal.SIGINT)
            snapshot_runner_process.wait(timeout=25)
            stopped_pid = snapshot_runner_process.pid
            snapshot_runner_process = None
            return {
                "success": True,
                "message": f"Snapshot runner PID {stopped_pid} stopped gracefully.",
            }
        except subprocess.TimeoutExpired:
            return JSONResponse(
                {
                    "error": (
                        "Snapshot runner did not stop within 25 seconds. "
                        "It has not been force-killed. Check its log."
                    )
                },
                status_code=500,
            )
        except ProcessLookupError:
            snapshot_runner_process = None
            return {
                "success": True,
                "message": "Snapshot runner had already stopped.",
            }
        except Exception:
            return JSONResponse(
                {"error": "Unable to stop snapshot runner. Check its log."},
                status_code=500,
            )


@app.on_event("shutdown")
def stop_managed_snapshot_runner_on_shutdown():
    """Stop only a snapshot runner owned by this dashboard process."""
    global snapshot_runner_process

    with snapshot_runner_lock:
        if snapshot_runner_process is None or snapshot_runner_process.poll() is not None:
            return
        try:
            os.killpg(snapshot_runner_process.pid, signal.SIGINT)
            snapshot_runner_process.wait(timeout=25)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass
        except Exception:
            pass


# =========================================================
# DASHBOARD HTML
# =========================================================

HTML = r"""
<!DOCTYPE html>
<html lang="en">

<head>

<meta charset="UTF-8">

<meta name="viewport"
content="width=device-width, initial-scale=1">

<title>NIFTY Bot Control Centre</title>

<style>

* {
    box-sizing: border-box;
}

body {
    margin: 0;
    padding: 24px;
    font-family: -apple-system, BlinkMacSystemFont,
                 "Segoe UI", sans-serif;
    background: #101722;
    color: #edf2f7;
}

main {
    max-width: 1050px;
    margin: auto;
}

h1 {
    margin-bottom: 5px;
}

.sub {
    color: #9eacbd;
    margin-top: 0;
}

.grid {
    display: grid;
    grid-template-columns:
        repeat(auto-fit, minmax(220px, 1fr));
    gap: 14px;
    margin: 22px 0;
}

.card {
    background: #1b2736;
    border: 1px solid #304054;
    border-radius: 12px;
    padding: 18px;
}

.card h3 {
    margin: 0 0 12px;
    color: #aebed0;
    font-size: 14px;
}

.value {
    font-size: 23px;
    font-weight: 700;
}

.paper {
    color: #7ee0a1;
}

button,
a.action {
    border: 0;
    border-radius: 8px;
    padding: 11px 16px;
    cursor: pointer;
    font-size: 14px;
    font-weight: 650;
    text-decoration: none;
    display: inline-block;
    margin: 5px 5px 5px 0;
}

.primary {
    background: #3985ed;
    color: white;
}

.stop {
    background: #c84d58;
    color: white;
}

.neutral {
    background: #34465b;
    color: white;
}

input {
    width: 100%;
    padding: 12px;
    border-radius: 7px;
    border: 1px solid #52657a;
    background: #101722;
    color: white;
    margin: 8px 0;
}

pre {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    background: #0b111a;
    padding: 14px;
    border-radius: 8px;
    max-height: 300px;
    overflow: auto;
    color: #c5d1df;
}

.small {
    color: #9eacbd;
    font-size: 13px;
}

#message {
    margin: 12px 0;
    color: #f2c879;
}

table {
    width: 100%;
    border-collapse: collapse;
}

td, th {
    text-align: left;
    padding: 8px;
    border-bottom: 1px solid #34465b;
}

</style>

</head>

<body>

<main>

<h1>NIFTY Bot Control Centre</h1>

<p class="sub">
Local market-data and paper-trading control panel
</p>


<!-- SAFETY MODE -->

<div class="card">

    <h3>SAFETY MODE</h3>

    <div class="value paper">
        PAPER ONLY — NO LIVE ORDERS
    </div>

    <p class="small">
        This control panel does not place orders.
    </p>

</div>


<!-- STATUS CARDS -->

<div class="grid">

    <div class="card">

        <h3>COLLECTOR STATUS</h3>

        <div class="value" id="collector">
            Loading...
        </div>

    </div>


    <div class="card">

        <h3>Zerodha authentication</h3>

        <div class="value" id="auth">
            Loading...
        </div>

    </div>


    <div class="card">

        <h3>DATABASE TICKS</h3>

        <div class="value" id="ticks">—</div>

    </div>


    <div class="card">

        <h3>LAST RECORDED PRICE</h3>

        <div class="value" id="lastprice">—</div>

        <p class="small" id="lasttime"></p>

    </div>


    <div class="card">

        <h3>WEBSOCKET STATUS</h3>

        <div class="value" id="feed">UNKNOWN</div>

    </div>


    <div class="card">

        <h3>LAST TICK AGE</h3>

        <div class="value" id="tickage">—</div>

        <p class="small">
            Time since last recorded tick
        </p>

    </div>

</div>

<div class="card" style="margin-top:15px">
    <h2>Stage 5 snapshot collection</h2>
    <div class="value" id="stage5State">Loading...</div>
    <p class="small" id="stage5File"></p>
    <p class="small" id="stage5Details"></p>
</div>


<!-- COLLECTOR CONTROLS -->

<div class="card">

    <h2>Collector controls</h2>

    <button class="primary"
        onclick="action('/api/collector/start')">
        Start collector
    </button>

    <button class="stop"
        onclick="action('/api/collector/stop')">
        Stop collector
    </button>

    <button class="neutral"
        onclick="refresh()">
        Refresh status
    </button>

    <div id="message"></div>

</div>


<div class="card" style="margin-top:15px">
    <h2>Option-chain snapshot runner</h2>
    <div class="value" id="snapshotRunner">Loading...</div>
    <p class="small" id="snapshotRunnerInfo">Snapshot runner status</p>
    <button class="primary"
        onclick="action('/api/snapshot-runner/start')">
        Start snapshot runner
    </button>
    <button class="stop"
        onclick="action('/api/snapshot-runner/stop')">
        Stop snapshot runner
    </button>
</div>

<!-- ZERODHA AUTHENTICATION -->

<div class="card" style="margin-top:15px">

    <h2>Zerodha authentication</h2>

    <p class="small">
        Complete the normal Zerodha login.
        Paste the request_token from the redirect URL below.
        Never paste your API secret or access token here.
    </p>

    <button class="primary" onclick="openLogin()">
        Open Zerodha login
    </button>

    <input
        id="requestToken"
        type="password"
        autocomplete="off"
        placeholder="Paste request_token here"
    >

    <button class="neutral" onclick="authenticate()">
        Authenticate and save token
    </button>

    <p class="small">
        The token is exchanged and stored locally by the backend.
    </p>

</div>


<!-- RECORDED INSTRUMENTS -->

<div class="card" style="margin-top:15px">

    <h2>Recorded instruments</h2>

    <div id="symbols" class="small">
        No data yet.
    </div>

</div>


<div class="card" style="margin-top:15px">
    <h2>Snapshot runner logs</h2>
    <pre id="snapshotLogs">Waiting for snapshot runner logs...</pre>
</div>

<!-- LOGS -->

<div class="card" style="margin-top:15px">

    <h2>Collector logs</h2>

    <pre id="logs">Waiting for logs...</pre>

</div>


<p class="small">
Local interface: 127.0.0.1 · Keep this computer secure.
</p>

</main>


<script>

async function refresh() {

    try {

        const r = await fetch('/api/status');
        const d = await r.json();

        document.getElementById('collector').textContent =
            d.collector;
            const runner = d.snapshot_runner || {};
            document.getElementById('snapshotRunner').textContent =
                runner.status || 'UNKNOWN';
            document.getElementById('snapshotRunnerInfo').textContent =
                runner.pid
                    ? `${runner.message} PID: ${runner.pid}`
                    : (runner.message || 'Status unavailable');

        const collection = d.stage5_collection || {};
        document.getElementById('stage5State').textContent =
            collection.state || 'UNKNOWN';
        document.getElementById('stage5File').textContent =
            collection.file
                ? `${collection.file} · ${Number(collection.size_bytes || 0).toLocaleString()} bytes`
                : 'No Stage 5 JSONL file found.';
        document.getElementById('stage5Details').textContent =
            collection.latest_snapshot_as_of
                ? `Snapshot: ${collection.latest_snapshot_as_of} · Feed: ${collection.feed_connected ? 'connected' : 'disconnected'} · Option quotes: ${collection.option_quote_count ?? 'unknown'} · Updated: ${collection.updated_at}`
                : '';

        document.getElementById('auth').textContent =
            d.kite_token
                ? 'TOKEN AVAILABLE'
                : 'LOGIN REQUIRED';

        document.getElementById('ticks').textContent =
            d.database.tick_count.toLocaleString();


        // WebSocket event status

        let feedStatus = d.database.feed_status;

        if (d.collector !== 'RUNNING' &&
            feedStatus === 'CONNECTED') {
            feedStatus = 'UNKNOWN';
        }

        document.getElementById('feed').textContent =
            feedStatus;


        // Latest tick age

        const age =
            d.database.latest_tick_age_seconds;

        document.getElementById('tickage').textContent =
            age === null
                ? 'NO DATA'
                : `${age} seconds`;

        document.getElementById('tickage').style.color =
            age === null || age > 10
                ? '#ff7777'
                : '#7ee0a1';


        // Latest recorded price

        const t = d.database.latest_tick;

        document.getElementById('lastprice').textContent =
            t
                ? `${t.symbol}: ${t.price}`
                : 'No ticks yet';

        document.getElementById('lasttime').textContent =
            t
                ? `Received: ${t.received_at}`
                : '';


        // Recorded instruments

        const symbols = d.database.symbols || [];

        document.getElementById('symbols').innerHTML =
            symbols.length
                ? '<table><tr><th>Instrument</th>' +
                  '<th>Saved ticks</th></tr>' +
                  symbols.map(x =>
                      `<tr><td>${safe(x.symbol)}</td>` +
                      `<td>${x.count}</td></tr>`
                  ).join('') +
                  '</table>'
                : 'No recorded instruments yet.';


        // Collector logs

        document.getElementById('logs').textContent =
            d.logs;
        document.getElementById('snapshotLogs').textContent =
            d.snapshot_logs || 'No snapshot runner logs yet.';

        if (d.database.error) {
            document.getElementById('message').textContent =
                d.database.error;
        }

    } catch (e) {

        document.getElementById('message').textContent =
            'Could not reach the local server.';

    }

}


// Escape instrument names before displaying them.

function safe(s) {

    return String(s).replace(/[&<>"']/g, c => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;'
    }[c]));

}


// Collector controls

async function action(path) {

    const message =
        document.getElementById('message');

    message.textContent = 'Please wait...';

    try {

        const r = await fetch(path, {
            method: 'POST'
        });

        const d = await r.json();

        message.textContent =
            d.message || d.error || 'Request completed.';

    } catch (e) {

        message.textContent =
            'Request failed. Check the server.';

    }

    await refresh();

}


// Open Zerodha login

async function openLogin() {

    const r = await fetch('/api/login-url');
    const d = await r.json();

    if (d.url) {

        window.open(
            d.url,
            '_blank',
            'noopener'
        );

    } else {

        document.getElementById('message').textContent =
            d.error;

    }

}


// Zerodha authentication

async function authenticate() {

    const field =
        document.getElementById('requestToken');

    const token = field.value.trim();

    if (!token) {

        document.getElementById('message').textContent =
            'Please paste the request_token first.';

        return;
    }

    const r = await fetch('/api/authenticate', {

        method: 'POST',

        headers: {
            'Content-Type': 'application/json'
        },

        body: JSON.stringify({
            request_token: token
        })

    });

    const d = await r.json();

    document.getElementById('message').textContent =
        d.message || d.error ||
        'Authentication request completed.';

    if (d.success) {
        field.value = '';
    }

    await refresh();

}


// Initial dashboard refresh

refresh();

// Refresh every five seconds

setInterval(refresh, 5000);

</script>

</body>
</html>
"""
