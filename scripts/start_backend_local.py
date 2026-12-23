#!/usr/bin/env python
"""Start the ExamTutor backend locally WITHOUT Docker.

Pipeline (all in one supervised process):
  1. PostgreSQL 16 from the ``pgserver`` distribution (``pgserver`` pip package is
     installed; initdb/postgres binaries are used directly because pg_ctl.exe
     cannot start in the DSH sandbox). Data dir ``data/pgdata``, random localhost
     port — real PostgreSQL, not SQLite. See ``LocalPostgres`` docstring;
  2. inject the actual DSN as ``DATABASE_URL`` (postgresql+asyncpg://...) and write
     it to ``data/pg_server.json`` for other tools/tests;
  3. ``python -m alembic upgrade head`` from ``backend/``;
  4. ``python -m scripts.seed_content`` (idempotent);
  5. optionally ``python -m scripts.ingest_fipi`` (``--ingest-rag``; local Qdrant +
     hash embeddings from .env);
  6. ``uvicorn app.main:app`` on ``0.0.0.0:8000`` with logs streamed to the console
     and ``data/logs/backend.log``; waits for ``GET /readyz`` == 200;
  7. on Ctrl+C / SIGTERM stops uvicorn and PostgreSQL cleanly.

Local services used:
  * PostgreSQL — pgserver's bundled PostgreSQL 16 (data/pgdata), random port on
    127.0.0.1; actual DSN is in data/pg_server.json;
  * Redis — NOT needed: ``REDIS_URL`` empty in .env → in-memory rate limiter
    (therefore run a single uvicorn worker);
  * Qdrant — embedded local mode via ``QDRANT_PATH=.qdrant_local``
    (backend/.qdrant_local) because ``QDRANT_URL`` is empty;
  * AI — ``AI_PROVIDER=scripted`` in .env (deterministic E2E provider, no key).

Run (from the repository root, with the backend venv):
    backend\\.venv\\Scripts\\python.exe scripts\\start_backend_local.py
    backend\\.venv\\Scripts\\python.exe scripts\\start_backend_local.py --ingest-rag
    backend\\.venv\\Scripts\\python.exe scripts\\start_backend_local.py --help

Under DSH run it as a managed background job and read data/logs/backend.log.
Requires Docker NOT to be installed; works on Windows and POSIX.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import queue
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
DATA = ROOT / "data"
LOGS = DATA / "logs"
ENV_FILE = ROOT / ".env"


# --------------------------------------------------------------------------- #
# .env parsing (simple, dependency-free; does not override real env vars)
# --------------------------------------------------------------------------- #
def parse_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value.startswith("#"):
            value = ""
        elif len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        else:
            # strip trailing " # comment" for unquoted values
            m = re.search(r"\s+#.*$", value)
            if m:
                value = value[: m.start()].rstrip()
        if key:
            values[key] = value
    return values


def load_env(path: Path) -> dict[str, str]:
    """Load .env into os.environ *without* overriding existing variables."""
    values = parse_dotenv(path)
    for key, value in values.items():
        os.environ.setdefault(key, value)
    return values


# --------------------------------------------------------------------------- #
# Logging helpers
# --------------------------------------------------------------------------- #
class Tee:
    def __init__(self, log_path: Path) -> None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = log_path.open("w", encoding="utf-8", errors="replace")

    def log(self, message: str) -> None:
        line = f"[local] {message}"
        print(line, flush=True)
        self._fh.write(line + "\n")
        self._fh.flush()

    def write(self, text: str) -> None:
        print(text, end="" if text.endswith("\n") else "\n", flush=True)
        self._fh.write(text)
        if not text.endswith("\n"):
            self._fh.write("\n")
        self._fh.flush()

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:
            pass


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def http_json(url: str, timeout: float = 2.0) -> tuple[int | None, Any]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(body)
            except ValueError:
                return resp.status, body
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, body
    except Exception as exc:  # connection refused while starting, etc.
        return None, f"{type(exc).__name__}: {exc}"


# --------------------------------------------------------------------------- #
# Steps
# --------------------------------------------------------------------------- #
def run_step(tee: Tee, cmd: list[str], cwd: Path, env: dict[str, str], label: str) -> int:
    tee.log(f"{label}: {' '.join(cmd)} (cwd={cwd})")
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        tee.write(line)
    rc = proc.wait()
    tee.log(f"{label}: exit code {rc}")
    return rc


class LocalPostgres:
    """Manage the pgserver-bundled PostgreSQL 16 via ``postgres.exe`` directly.

    Why not ``pgserver.get_server()``? In the DSH Windows sandbox:
      * ``pg_ctl.exe start`` fails with "could not create restricted token:
        error code 87" (CreateRestrictedToken is denied for the sandboxed token);
      * ``pgserver`` puts its lock file under %LOCALAPPDATA%\\Temp (read-only here);
      * ``pg_ctl.exe stop`` fails with "could not send stop signal ...
        Operation not permitted".

    The bundled ``postgres.exe`` itself starts and accepts connections fine, so
    this class uses the SAME pgserver distribution (initdb/postgres binaries)
    but controls it directly: initdb (once), start on a free 127.0.0.1 port,
    readiness probe via asyncpg, CHECKPOINT + terminate on shutdown (PostgreSQL
    performs WAL recovery on the next start; data is crash-safe).

    On POSIX this class also works when run as a non-root user; as root run
    PostgreSQL as a regular user instead (e.g. use Docker or a normal user).
    """

    def __init__(self, tee: Tee, pgdata: Path) -> None:
        self.tee = tee
        self.pgdata = pgdata
        self.proc: subprocess.Popen | None = None
        self.port: int | None = None
        self.pid: int | None = None
        self.reused = False
        self.log_path = LOGS / "postgres.log"
        self._log_fh: Any = None
        try:
            import pgserver  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise SystemExit(
                "pgserver is not installed in this Python. Run with backend/.venv python: "
                "backend\\.venv\\Scripts\\python.exe scripts\\start_backend_local.py\n"
                f"({exc})"
            )
        self.bin_dir = Path(pgserver.__file__).resolve().parent / "pginstall" / "bin"
        if not self._exe("postgres").exists():
            raise SystemExit(
                f"pgserver PostgreSQL binaries not found in {self.bin_dir} (reinstall pgserver)"
            )

    def _exe(self, name: str) -> Path:
        return self.bin_dir / (name + (".exe" if os.name == "nt" else ""))

    def _tail_log(self, lines: int = 20) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return "(postgres log not available)"
        return "\n".join(text.splitlines()[-lines:])

    def _free_port(self) -> int:
        import socket

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    async def _probe(self) -> None:
        import asyncpg

        conn = await asyncpg.connect(
            host="127.0.0.1", port=self.port, user="postgres", database="postgres", timeout=2
        )
        try:
            await conn.fetchval("SELECT 1")
        finally:
            await conn.close()

    async def _checkpoint(self) -> None:
        import asyncpg

        conn = await asyncpg.connect(
            host="127.0.0.1", port=self.port, user="postgres", database="postgres", timeout=5
        )
        try:
            await conn.execute("CHECKPOINT")
        finally:
            await conn.close()

    def _existing(self) -> tuple[int, int] | None:
        """Return (pid, port) when a live postgres from a previous run owns pgdata."""
        pidfile = self.pgdata / "postmaster.pid"
        if not pidfile.exists():
            return None
        try:
            lines = pidfile.read_text(encoding="utf-8", errors="replace").splitlines()
            if len(lines) < 4:
                return None
            pid = int(lines[0].strip())
            port = int(lines[3].strip())
        except (OSError, ValueError):
            return None
        try:
            import psutil

            if psutil.pid_exists(pid):
                proc = psutil.Process(pid)
                if proc.is_running() and "postgres" in proc.name().lower():
                    return pid, port
        except Exception:  # noqa: BLE001
            pass
        return None

    def _initdb(self) -> None:
        self.tee.log(f"initializing pgdata with pgserver's initdb: {self.pgdata}")
        cmd = [
            str(self._exe("initdb")),
            "--auth=trust",
            "--auth-local=trust",
            "--encoding=utf8",
            "-U",
            "postgres",
            "-D",
            str(self.pgdata),
        ]
        proc = subprocess.run(
            cmd,
            cwd=str(self.bin_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
        )
        if proc.returncode != 0:
            self.tee.log(proc.stdout[-1500:])
            self.tee.log(proc.stderr[-1500:])
            raise SystemExit(f"initdb failed (exit {proc.returncode})")
        self.tee.log("initdb completed (trust auth on 127.0.0.1 only)")

    def start(self) -> dict[str, Any]:
        self.pgdata.mkdir(parents=True, exist_ok=True)
        if not (self.pgdata / "PG_VERSION").exists():
            self._initdb()

        t0 = time.time()
        existing = self._existing()
        if existing is not None:
            self.pid, self.port = existing
            self.reused = True
            self.tee.log(
                f"attached to already running PostgreSQL (pid={self.pid}, port={self.port}); "
                "it will be left running on exit"
            )
            ok = False
            deadline = time.time() + 30
            while time.time() < deadline:
                try:
                    asyncio.run(self._probe())
                    ok = True
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(1)
            if not ok:
                raise SystemExit(
                    f"PostgreSQL pid={self.pid} (port={self.port}) is alive but not accepting connections"
                )
        else:
            self.port = self._free_port()
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_fh = self.log_path.open("ab")
            self._log_fh.write(
                f"\n===== postgres start {now_iso()} port {self.port} =====\n".encode("utf-8")
            )
            self._log_fh.flush()
            cmd = [
                str(self._exe("postgres")),
                "-D",
                str(self.pgdata),
                "-h",
                "127.0.0.1",
                "-p",
                str(self.port),
            ]
            self.tee.log(
                f"starting PostgreSQL via postgres.exe on 127.0.0.1:{self.port} "
                "(pgserver binaries; pg_ctl is unusable in this sandbox) ..."
            )
            self.proc = subprocess.Popen(
                cmd,
                cwd=str(self.bin_dir),
                stdin=subprocess.DEVNULL,
                stdout=self._log_fh,
                stderr=subprocess.STDOUT,
            )
            self.pid = self.proc.pid
            deadline = time.time() + 90
            last_err = ""
            ok = False
            while time.time() < deadline:
                if self.proc.poll() is not None:
                    raise SystemExit(
                        f"postgres.exe exited with code {self.proc.returncode} before becoming ready.\n"
                        f"---- {self.log_path} (tail) ----\n{self._tail_log()}"
                    )
                try:
                    asyncio.run(self._probe())
                    ok = True
                    break
                except Exception as exc:  # noqa: BLE001  (still starting / WAL recovery)
                    last_err = f"{type(exc).__name__}: {exc}"
                    time.sleep(0.75)
            if not ok:
                raise SystemExit(
                    f"PostgreSQL did not become ready within 90s: {last_err}\n"
                    f"---- {self.log_path} (tail) ----\n{self._tail_log()}"
                )

        uri = f"postgresql://postgres:@127.0.0.1:{self.port}/postgres"
        database_url = f"postgresql+asyncpg://postgres:@127.0.0.1:{self.port}/postgres"
        payload: dict[str, Any] = {
            "pid": self.pid,
            "host": "127.0.0.1",
            "port": self.port,
            "user": "postgres",
            "database": "postgres",
            "uri": uri,
            "database_url": database_url,
            "pgdata": str(self.pgdata),
            "log": str(self.log_path),
            "reused_existing": self.reused,
            "started_at": now_iso(),
            "engine": "pgserver-bundled PostgreSQL 16 (postgres.exe direct; pg_ctl workaround)",
        }
        write_json_atomic(DATA / "pg_server.json", payload)
        self.tee.log(
            f"PostgreSQL ready in {time.time() - t0:.1f}s: 127.0.0.1:{self.port} "
            f"(pid={self.pid}); DSN saved to data/pg_server.json"
        )
        return payload

    def stop(self) -> None:
        if self.reused:
            self.tee.log("PostgreSQL was already running before this script; leaving it running")
            return
        proc = self.proc
        if proc is None or proc.poll() is not None:
            self._close_log()
            return
        try:
            self.tee.log("stopping PostgreSQL (CHECKPOINT + terminate; WAL recovery on next start) ...")
            try:
                asyncio.run(self._checkpoint())
            except Exception as exc:  # noqa: BLE001
                self.tee.log(f"WARN: CHECKPOINT failed before shutdown: {type(exc).__name__}: {exc}")
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.tee.log("postgres.exe did not exit in 15s; killing")
                proc.kill()
                proc.wait(timeout=5)
            self.tee.log(f"PostgreSQL stopped (postgres.exe exit code {proc.returncode})")
        except Exception as exc:  # noqa: BLE001
            self.tee.log(f"WARN: could not stop PostgreSQL cleanly: {type(exc).__name__}: {exc}")
        finally:
            self._close_log()

    def _close_log(self) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:  # noqa: BLE001
                pass
            self._log_fh = None


def wait_ready(tee: Tee, proc: subprocess.Popen, base_url: str, timeout: float) -> tuple[bool, Any]:
    deadline = time.time() + timeout
    last: Any = None
    while time.time() < deadline:
        if proc.poll() is not None:
            tee.log(f"ERROR: uvicorn exited early with code {proc.returncode}")
            return False, last
        status, payload = http_json(f"{base_url}/readyz", timeout=2.0)
        last = payload
        if status == 200:
            return True, payload
        time.sleep(1.0)
    return False, last


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Start ExamTutor locally: pgserver PostgreSQL + local Qdrant + in-memory Redis + uvicorn.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--host", default=os.environ.get("BACKEND_HOST", "0.0.0.0"), help="uvicorn bind host (default 0.0.0.0; emulator uses 10.0.2.2)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("BACKEND_PORT", "8000")), help="uvicorn port (default 8000)")
    parser.add_argument("--pgdata", default=str(DATA / "pgdata"), help="pgserver data directory (default data/pgdata)")
    parser.add_argument("--skip-migrate", action="store_true", help="do not run alembic upgrade head")
    parser.add_argument("--skip-seed", action="store_true", help="do not run scripts.seed_content")
    parser.add_argument("--ingest-rag", action="store_true", help="run scripts.ingest_fipi before starting uvicorn (required for RAG search smoke)")
    parser.add_argument("--recreate-rag", action="store_true", help="with --ingest-rag: pass --recreate to scripts.ingest_fipi")
    parser.add_argument("--timeout", type=float, default=120.0, help="seconds to wait for /readyz (default 120)")
    parser.add_argument("--no-wait-ready", action="store_true", help="do not poll /readyz after starting uvicorn")
    args = parser.parse_args(argv)

    LOGS.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    # The Windows console in this lab is cp1251; logs contain Cyrillic and "→".
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass
    tee = Tee(LOGS / "backend.log")

    if not ENV_FILE.exists():
        tee.close()
        print(
            "ERROR: .env not found in the repository root.\n"
            "Create it first: copy .env.example to .env and set for local E2E:\n"
            "  APP_ENV=development, AI_PROVIDER=scripted, EMBEDDING_PROVIDER=hash,\n"
            "  REDIS_URL=, QDRANT_URL=, SEED_ON_STARTUP=false, CORS_ORIGINS=*\n"
            "See docs/ENVIRONMENT.md.",
            file=sys.stderr,
        )
        return 2

    load_env(ENV_FILE)

    # Make sure this script's interpreter has the backend dependencies.
    if not (BACKEND / ".venv").exists() and sys.executable:
        tee.log("WARN: backend/.venv not found; using the current Python interpreter")
    for required in ("pgserver", "alembic", "uvicorn"):
        try:
            __import__(required)
        except ImportError as exc:  # pragma: no cover
            tee.log(f"ERROR: module '{required}' is not importable from {sys.executable}: {exc}")
            tee.log("Use backend/.venv/Scripts/python.exe (win) or backend/.venv/bin/python (posix).")
            tee.close()
            return 2

    # Local-mode defaults: only applied when the variable is not set in .env/env.
    os.environ.setdefault("APP_ENV", "development")
    os.environ.setdefault("AI_PROVIDER", "scripted")
    os.environ.setdefault("EMBEDDING_PROVIDER", "hash")
    os.environ.setdefault("QDRANT_URL", "")
    os.environ.setdefault("QDRANT_PATH", ".qdrant_local")
    os.environ.setdefault("REDIS_URL", "")
    os.environ.setdefault("RAG_SCORE_THRESHOLD", "0.05")
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    # The script runs seed explicitly before uvicorn; never seed twice.
    os.environ["SEED_ON_STARTUP"] = "false"

    base_url = f"http://127.0.0.1:{args.port}"
    started_at = now_iso()
    pg: LocalPostgres | None = None
    uvicorn_proc: subprocess.Popen | None = None
    state: dict[str, Any] = {
        "status": "starting",
        "started_at": started_at,
        "api_url": base_url,
        "host": args.host,
        "port": args.port,
        "healthz": f"{base_url}/healthz",
        "readyz": f"{base_url}/readyz",
        "api_base": f"{base_url}/api/v1",
        "log": str(LOGS / "backend.log"),
        "ai_provider": os.environ.get("AI_PROVIDER", ""),
        "embedding_provider": os.environ.get("EMBEDDING_PROVIDER", ""),
        "qdrant_url": os.environ.get("QDRANT_URL", ""),
        "qdrant_path": str((BACKEND / os.environ.get("QDRANT_PATH", ".qdrant_local")).resolve())
        if not Path(os.environ.get("QDRANT_PATH", ".qdrant_local")).is_absolute()
        else os.environ.get("QDRANT_PATH", ""),
        "redis": "in-memory" if not os.environ.get("REDIS_URL") else os.environ.get("REDIS_URL", "").split("@")[-1],
        "rag_ingested": False,
    }

    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: Any) -> None:
        tee.log(f"received signal {signum}; shutting down ...")
        stop_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_signal)
            except (ValueError, OSError):
                pass

    try:
        # ---- 1-2. PostgreSQL + DSN ------------------------------------------
        pg = LocalPostgres(tee, Path(args.pgdata))
        pg_info = pg.start()
        os.environ["DATABASE_URL"] = pg_info["database_url"]
        state["pg"] = {
            "host": pg_info["host"],
            "port": pg_info["port"],
            "pid": pg_info["pid"],
            "database_url": pg_info["database_url"],
            "uri": pg_info["uri"],
            "pgdata": pg_info["pgdata"],
        }
        state["status"] = "migrating"
        write_json_atomic(DATA / "backend.json", state)

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["DATABASE_URL"] = pg_info["database_url"]
        env["SEED_ON_STARTUP"] = "false"

        # ---- 3. Migrations ---------------------------------------------------
        if not args.skip_migrate:
            rc = run_step(tee, [sys.executable, "-m", "alembic", "upgrade", "head"], BACKEND, env, "migrations")
            if rc != 0:
                raise SystemExit(f"alembic upgrade head failed (exit {rc})")
        else:
            tee.log("migrations skipped (--skip-migrate)")

        # ---- 4. Seed content (idempotent) -----------------------------------
        if not args.skip_seed:
            rc = run_step(tee, [sys.executable, "-m", "scripts.seed_content"], BACKEND, env, "seed")
            if rc != 0:
                raise SystemExit(f"scripts.seed_content failed (exit {rc})")
        else:
            tee.log("content seed skipped (--skip-seed)")

        # ---- 5. Optional RAG ingest ------------------------------------------
        want_rag = args.ingest_rag or os.environ.get("INGEST_RAG_ON_STARTUP", "false").strip().lower() == "true"
        if want_rag:
            ingest_script = BACKEND / "scripts" / "ingest_fipi.py"
            if not ingest_script.exists():
                msg = f"RAG ingest requested but {ingest_script} does not exist yet"
                if args.ingest_rag:
                    raise SystemExit(msg)
                tee.log(f"WARN: {msg}; continuing without RAG")
            else:
                cmd = [sys.executable, "-m", "scripts.ingest_fipi"]
                if args.recreate_rag:
                    cmd.append("--recreate")
                rc = run_step(tee, cmd, BACKEND, env, "rag-ingest")
                if rc != 0:
                    if args.ingest_rag:
                        raise SystemExit(f"RAG ingest failed (exit {rc})")
                    tee.log(f"WARN: RAG ingest failed (exit {rc}); continuing without RAG (fail-open)")
                else:
                    state["rag_ingested"] = True

        # ---- 6. uvicorn ------------------------------------------------------
        state["status"] = "starting_api"
        write_json_atomic(DATA / "backend.json", state)
        log_level = os.environ.get("LOG_LEVEL", "INFO").lower()
        if log_level not in {"debug", "info", "warning", "error", "critical"}:
            log_level = "info"
        cmd = [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            args.host,
            "--port",
            str(args.port),
            "--log-level",
            log_level,
        ]
        tee.log(f"starting uvicorn: {' '.join(cmd)} (cwd={BACKEND})")
        uvicorn_proc = subprocess.Popen(
            cmd,
            cwd=str(BACKEND),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        state["uvicorn_pid"] = uvicorn_proc.pid
        write_json_atomic(DATA / "backend.json", state)

        lines: "queue.Queue[str | None]" = queue.Queue()

        def _pump(stream: Any) -> None:
            try:
                for line in iter(stream.readline, ""):
                    lines.put(line)
            except Exception:  # noqa: BLE001
                pass
            finally:
                lines.put(None)

        reader = threading.Thread(target=_pump, args=(uvicorn_proc.stdout,), daemon=True)
        reader.start()

        def _drain(timeout: float = 0.2) -> None:
            while True:
                try:
                    item = lines.get(timeout=timeout)
                except queue.Empty:
                    return
                if item is None:
                    return
                tee.write(item)
                timeout = 0.02

        # ---- 7. Wait for /readyz --------------------------------------------
        if not args.no_wait_ready:
            deadline = time.time() + args.timeout
            ready_payload: Any = None
            while time.time() < deadline and not stop_event.is_set():
                if uvicorn_proc.poll() is not None:
                    break
                status, payload = http_json(f"{base_url}/readyz", timeout=2.0)
                ready_payload = payload
                if status == 200:
                    break
                time.sleep(1.0)
            _drain(0.5)
            if stop_event.is_set():
                return 130
            if ready_payload is None or not isinstance(ready_payload, dict) or uvicorn_proc.poll() is not None:
                # One more attempt: maybe /readyz returned 503 with DB down.
                status, payload = http_json(f"{base_url}/readyz", timeout=2.0)
                tee.log(f"ERROR: backend did not become ready within {args.timeout:.0f}s (last /readyz: {status} {payload})")
                tail = ""
                try:
                    tail = (LOGS / "backend.log").read_text(encoding="utf-8", errors="replace")[-3000:]
                except Exception:
                    pass
                print("---- backend.log tail ----\n" + tail, file=sys.stderr)
                return 1
            state["readyz"] = ready_payload
            state["status"] = "running"
            state["ready_at"] = now_iso()
            write_json_atomic(DATA / "backend.json", state)
            tee.log(f"/readyz 200: {json.dumps(ready_payload, ensure_ascii=False)}")
            for path in ("/healthz", "/api/v1/subjects"):
                st, pl = http_json(f"{base_url}{path}", timeout=3.0)
                tee.log(f"GET {path} -> {st} {json.dumps(pl, ensure_ascii=False)[:300]}")
        else:
            state["status"] = "running"
            write_json_atomic(DATA / "backend.json", state)

        # ---- 8. Supervise until stopped --------------------------------------
        tee.log(f"ExamTutor backend is running at {base_url} (uvicorn pid={uvicorn_proc.pid}). Ctrl+C to stop.")
        rc = 0
        while True:
            if stop_event.is_set():
                break
            try:
                item = lines.get(timeout=0.5)
            except queue.Empty:
                if uvicorn_proc.poll() is not None:
                    break
                continue
            if item is None:
                break
            tee.write(item)
        _drain(0.3)

        if stop_event.is_set():
            tee.log("stopping uvicorn ...")
            try:
                uvicorn_proc.terminate()
                try:
                    uvicorn_proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    tee.log("uvicorn did not exit in 15s; killing")
                    uvicorn_proc.kill()
                    uvicorn_proc.wait(timeout=5)
            except Exception as exc:  # noqa: BLE001
                tee.log(f"WARN: error stopping uvicorn: {exc}")
            rc = 130
        else:
            rc = uvicorn_proc.returncode or 0
            if rc != 0:
                tee.log(f"ERROR: uvicorn exited with code {rc}")
        return rc
    except SystemExit as exc:
        # Convert SystemExit from the steps into a log + code (finally still runs).
        msg = exc.code
        if isinstance(msg, str):
            tee.log(f"ERROR: {msg}")
            return 1
        return int(msg or 0)
    except KeyboardInterrupt:
        tee.log("interrupted (KeyboardInterrupt)")
        return 130
    finally:
        if uvicorn_proc is not None and uvicorn_proc.poll() is None:
            try:
                uvicorn_proc.terminate()
                uvicorn_proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                try:
                    uvicorn_proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        if pg is not None:
            pg.stop()
        state["status"] = "stopped"
        state["stopped_at"] = now_iso()
        try:
            write_json_atomic(DATA / "backend.json", state)
        except Exception:  # noqa: BLE001
            pass
        tee.log("shutdown complete")
        tee.close()


if __name__ == "__main__":
    raise SystemExit(main())
