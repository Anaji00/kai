"""
Process & Server Lifecycle Manager for KAI Sanctuary CRM Desktop.

Manages:
1. Finding collision-free loopback ports on 127.0.0.1.
2. Attaching a Windows Job Object (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE) to the
   bundled Node.js standalone process so zero orphaned child processes survive,
   even if the desktop app is force-terminated.
3. Running the embedded FastAPI + Gateway uvicorn server on a background thread.
4. Running the Next.js standalone server silently (CREATE_NO_WINDOW) and routing
   its logs to the rotating desktop log file.
5. Polling health endpoints and shutting both servers down cleanly on exit.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
from typing import Optional
import urllib.error
import urllib.request

import uvicorn

from desktop.gateway import DesktopGatewayApp

logger = logging.getLogger("kai_desktop.process_manager")


def find_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return int(s.getsockname()[1])


class _WindowsJobObject:
    """Binds child processes to the parent process lifetime via Win32 Job Objects."""

    def __init__(self) -> None:
        self._handle = None
        if os.name != "nt":
            return
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.CreateJobObjectW.restype = wintypes.HANDLE
            kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
            handle = kernel32.CreateJobObjectW(None, None)
            if not handle:
                return

            class IO_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("ReadOperationCount", ctypes.c_uint64),
                    ("WriteOperationCount", ctypes.c_uint64),
                    ("OtherOperationCount", ctypes.c_uint64),
                    ("ReadTransferCount", ctypes.c_uint64),
                    ("WriteTransferCount", ctypes.c_uint64),
                    ("OtherTransferCount", ctypes.c_uint64),
                ]

            class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD),
                ]

            class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
            JobObjectExtendedLimitInformation = 9

            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE

            ok = kernel32.SetInformationJobObject(
                handle,
                JobObjectExtendedLimitInformation,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if ok:
                self._handle = handle
            else:
                kernel32.CloseHandle(handle)
        except Exception as exc:
            logger.debug("Could not create Windows Job Object: %s", exc)

    def assign(self, pid: int) -> None:
        if os.name != "nt" or not self._handle:
            return
        try:
            kernel32 = ctypes.windll.kernel32
            PROCESS_ALL_ACCESS = 0x1F0FFF
            proc_handle = kernel32.OpenProcess(PROCESS_ALL_ACCESS, False, pid)
            if proc_handle:
                try:
                    kernel32.AssignProcessToJobObject(self._handle, proc_handle)
                finally:
                    kernel32.CloseHandle(proc_handle)
        except Exception as exc:
            logger.debug("Could not assign PID %s to Job Object: %s", pid, exc)

    def close(self) -> None:
        if os.name != "nt" or not self._handle:
            return
        try:
            ctypes.windll.kernel32.CloseHandle(self._handle)
        except Exception:
            pass
        self._handle = None


class DesktopStackManager:
    """Starts, health-monitors, and cleanly stops the embedded CRM stack."""

    def __init__(self, env_info: dict) -> None:
        self.env_info = env_info
        self.host = "127.0.0.1"
        self.app_port = find_free_port(self.host)
        self.next_port = find_free_port(self.host)
        while self.next_port == self.app_port:
            self.next_port = find_free_port(self.host)

        self.app_origin = f"http://{self.host}:{self.app_port}"
        self.next_origin = f"http://{self.host}:{self.next_port}"

        self._job = _WindowsJobObject()
        self._next_proc: Optional[subprocess.Popen] = None
        self._uvicorn_server: Optional[uvicorn.Server] = None
        self._uvicorn_thread: Optional[threading.Thread] = None
        self._next_ready = threading.Event()
        self._backend_ready = threading.Event()
        self._startup_error: Optional[str] = None
        self._stopped = threading.Event()

    @property
    def startup_error(self) -> Optional[str]:
        return self._startup_error

    def _pipe_reader(self, stream, prefix: str) -> None:
        try:
            for line in iter(stream.readline, ""):
                text = line.rstrip()
                if text:
                    logger.info("[%s] %s", prefix, text)
        except Exception:
            pass

    def start(self) -> None:
        """Boots FastAPI + Gateway on app_port and Next.js standalone on next_port."""
        logger.info("Booting KAI Sanctuary CRM desktop stack (app=%s, next=%s)", self.app_origin, self.next_origin)

        # Ensure CORS & PUBLIC_SITE_URL include our dynamic local desktop origin before backend import
        os.environ.setdefault("NEXT_PUBLIC_SITE_URL", self.app_origin)
        os.environ["FASTAPI_BACKEND_URL"] = self.app_origin

        # 1. Import FastAPI app & add our dynamic origin to CORS origins
        from backend.config import settings
        from backend.main import app as fastapi_app

        if self.app_origin not in settings.CORS_ORIGINS:
            settings.CORS_ORIGINS.append(self.app_origin)

        gateway_app = DesktopGatewayApp(
            backend_app=fastapi_app,
            next_host=self.host,
            next_port=self.next_port,
            app_host=self.host,
            app_port=self.app_port,
            is_next_ready=self._next_ready.is_set,
        )

        # 2. Launch embedded uvicorn server in daemon thread
        config = uvicorn.Config(
            app=gateway_app,
            host=self.host,
            port=self.app_port,
            log_config=None,
            access_log=False,
            lifespan="on",
            timeout_keep_alive=65,
        )
        self._uvicorn_server = uvicorn.Server(config)
        # Disable uvicorn's signal handler installation since it runs on a worker thread
        self._uvicorn_server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

        def _run_uvicorn() -> None:
            try:
                self._uvicorn_server.run()  # type: ignore[union-attr]
            except Exception as exc:
                logger.exception("Embedded FastAPI/Gateway server crashed: %s", exc)
                self._startup_error = f"CRM Backend failed to start: {exc}"

        self._uvicorn_thread = threading.Thread(target=_run_uvicorn, name="kai-uvicorn", daemon=True)
        self._uvicorn_thread.start()

        # 3. Launch bundled Next.js standalone server (node.exe server.js)
        next_dir: Path = self.env_info["next_runtime_dir"]
        server_js = next_dir / "server.js"
        if not server_js.is_file():
            raise FileNotFoundError(
                f"Bundled Next.js standalone server not found at {server_js}. "
                "Please rebuild the executable using `python desktop/build_exe.py`."
            )

        node_bin: str = self.env_info["node_binary"]
        child_env = os.environ.copy()
        child_env.update({
            "NODE_ENV": "production",
            "PORT": str(self.next_port),
            "HOSTNAME": self.host,
            "FASTAPI_BACKEND_URL": self.app_origin,
            "NEXT_PUBLIC_SITE_URL": self.app_origin,
            "NEXT_TELEMETRY_DISABLED": "1",
        })

        creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        logger.info("Starting Next.js standalone server: %s %s", node_bin, server_js)
        self._next_proc = subprocess.Popen(
            [node_bin, str(server_js)],
            cwd=str(next_dir),
            env=child_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creation_flags,
        )
        self._job.assign(self._next_proc.pid)

        if self._next_proc.stdout:
            threading.Thread(
                target=self._pipe_reader,
                args=(self._next_proc.stdout, "next-stdout"),
                daemon=True,
            ).start()
        if self._next_proc.stderr:
            threading.Thread(
                target=self._pipe_reader,
                args=(self._next_proc.stderr, "next-stderr"),
                daemon=True,
            ).start()

    def _http_probe(self, url: str, timeout: float = 2.0) -> Optional[int]:
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status
        except urllib.error.HTTPError as e:
            # 307/302/401 still prove the HTTP server is live
            return e.code
        except Exception:
            return None

    def wait_until_ready(self, timeout_seconds: float = 45.0) -> bool:
        """Waits until both FastAPI (/api/v1/health) and Next.js (/portal/login) respond."""
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline and not self._stopped.is_set():
            if self._startup_error:
                return False

            if self._next_proc is not None and self._next_proc.poll() is not None:
                self._startup_error = (
                    f"Next.js UI process exited prematurely with code {self._next_proc.returncode}. "
                    f"Check log: {self.env_info['log_path']}"
                )
                return False

            if not self._backend_ready.is_set():
                code = self._http_probe(f"{self.app_origin}/api/v1/health", timeout=1.5)
                if code == 200:
                    self._backend_ready.set()
                    logger.info("FastAPI backend is healthy on %s", self.app_origin)

            if not self._next_ready.is_set():
                code = self._http_probe(f"{self.next_origin}/portal/login", timeout=1.5)
                if code in (200, 302, 307):
                    self._next_ready.set()
                    logger.info("Next.js standalone server is healthy on %s (HTTP %s)", self.next_origin, code)

            if self._backend_ready.is_set() and self._next_ready.is_set():
                return True

            time.sleep(0.2)

        if not self._startup_error:
            self._startup_error = (
                f"Timed out waiting for local CRM servers "
                f"(backend_ready={self._backend_ready.is_set()}, next_ready={self._next_ready.is_set()})."
            )
        return False

    def stop(self) -> None:
        """Gracefully stops Next.js child process and embedded uvicorn server."""
        if self._stopped.is_set():
            return
        self._stopped.set()
        logger.info("Shutting down KAI Sanctuary CRM desktop stack...")

        if self._next_proc is not None and self._next_proc.poll() is None:
            try:
                self._next_proc.terminate()
                self._next_proc.wait(timeout=4.0)
            except subprocess.TimeoutExpired:
                logger.warning("Force-killing Next.js child process...")
                self._next_proc.kill()
                try:
                    self._next_proc.wait(timeout=2.0)
                except Exception:
                    pass
            except Exception as exc:
                logger.debug("Error terminating Next.js process: %s", exc)

        if self._uvicorn_server is not None:
            self._uvicorn_server.should_exit = True
        if self._uvicorn_thread is not None and self._uvicorn_thread.is_alive():
            self._uvicorn_thread.join(timeout=4.0)

        self._job.close()
        logger.info("KAI Sanctuary CRM shutdown complete.")
