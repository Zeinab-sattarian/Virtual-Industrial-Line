"""
Starts the whole virtual line:  plant simulator -> OpenPLC runtime -> SCADA gateway (+ dashboard)

    python -m scripts.run_stack                 # then open http://127.0.0.1:8000
    python -m scripts.run_stack --no-plc        # you run OpenPLC yourself (web UI / Docker)

Used by the demo and by tests/test_e2e_openplc.py.  Every child process is waited for
(port ready) on the way up and hard-killed on the way down, so a crashed run can never
leave a PLC with stale state behind.
"""
from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
OPENPLC_DIR = ROOT / ".openplc-core" / "core"
INTERACTIVE_PORT = 43628            # OpenPLC's private control port (localhost only)


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_port(port: int, timeout: float, what: str) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if port_open(port):
            return
        time.sleep(0.1)
    raise RuntimeError(f"{what} did not open port {port} within {timeout:.0f}s")


class Stack:
    def __init__(self, *, sim_port: int = 5020, plc_port: int = 5502, http_port: int = 8000,
                 seed: int = 1, with_plc: bool = True, with_gateway: bool = True,
                 db: Optional[str] = None, log_dir: Optional[Path] = None, sim_speed: float = 1.0) -> None:
        self.sim_port, self.plc_port, self.http_port = sim_port, plc_port, http_port
        self.seed, self.with_plc, self.with_gateway = seed, with_plc, with_gateway
        self.db = db or str(ROOT / "scada.db")
        self.log_dir = Path(log_dir or ROOT / "logs")
        self.sim_speed = sim_speed
        self.procs: list[subprocess.Popen] = []

    def _spawn(self, name: str, cmd: list[str], cwd: Path) -> subprocess.Popen:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        log = open(self.log_dir / f"{name}.log", "w")
        p = subprocess.Popen(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.procs.append(p)
        return p

    def start(self) -> "Stack":
        try:
            self._spawn("plant", [sys.executable, "-m", "plant_sim", "--port", str(self.sim_port),
                                  "--seed", str(self.seed), "--speed", str(self.sim_speed)], ROOT)
            wait_for_port(self.sim_port, 15, "plant simulator")
            if self.with_plc:
                binary = OPENPLC_DIR / "openplc"
                if not binary.is_file():
                    raise RuntimeError("OpenPLC runtime not built: run scripts/setup_toolchain.sh")
                if port_open(INTERACTIVE_PORT):
                    raise RuntimeError(f"port {INTERACTIVE_PORT} is busy: another OpenPLC is already running")
                self._write_mbconfig()
                self._spawn("openplc", [str(binary)], OPENPLC_DIR)
                wait_for_port(INTERACTIVE_PORT, 15, "OpenPLC")
                self._start_modbus_server()
            if self.with_gateway:
                static = ROOT / "scada" / "dist"
                cmd = [sys.executable, "-m", "gateway", "--plc-port", str(self.plc_port),
                       "--sim-port", str(self.sim_port), "--port", str(self.http_port), "--db", self.db]
                if static.is_dir():
                    cmd += ["--static", str(static)]
                self._spawn("gateway", cmd, ROOT)
                wait_for_port(self.http_port, 15, "gateway")
        except BaseException:
            self.stop()
            raise
        return self

    def _start_modbus_server(self) -> None:
        """
        OpenPLC opens its control port a moment before it can act on commands, so the first
        start_modbus() can be lost.  Repeat it until the Modbus port really is open.
        """
        for attempt in range(5):
            time.sleep(1.0)
            with socket.create_connection(("127.0.0.1", INTERACTIVE_PORT), timeout=3) as s:
                s.sendall(f"start_modbus({self.plc_port})\n".encode())
                s.settimeout(3)
                s.recv(64)
            end = time.monotonic() + 3
            while time.monotonic() < end:
                if port_open(self.plc_port):
                    return
                time.sleep(0.1)
        raise RuntimeError(f"OpenPLC Modbus server did not open port {self.plc_port}")

    def _write_mbconfig(self) -> None:
        """Point OpenPLC's slave device at our simulator port."""
        src = (ROOT / "plc" / "openplc" / "mbconfig.cfg").read_text()
        (OPENPLC_DIR / "mbconfig.cfg").write_text(src.replace('IP_Port = "5020"', f'IP_Port = "{self.sim_port}"'))

    def stop(self) -> None:
        for p in reversed(self.procs):
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError:
                    continue
        deadline = time.monotonic() + 3
        for p in self.procs:
            try:
                p.wait(max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)       # OpenPLC ignores SIGTERM sometimes
                except ProcessLookupError:
                    pass
                p.wait()
        self.procs.clear()

    def __enter__(self) -> "Stack":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the virtual industrial line")
    ap.add_argument("--no-plc", action="store_true", help="do not start OpenPLC (run it yourself on --plc-port)")
    ap.add_argument("--plc-port", type=int, default=5502, help="port of the PLC's Modbus server (OpenPLC default: 502)")
    ap.add_argument("--sim-port", type=int, default=5020)
    ap.add_argument("--http-port", type=int, default=8000)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    stack = Stack(sim_port=a.sim_port, plc_port=a.plc_port, http_port=a.http_port, seed=a.seed, with_plc=not a.no_plc)
    stack.start()
    print(f"Dashboard: http://127.0.0.1:{a.http_port}   (login: operator/operator or engineer/engineer)")
    print("Ctrl+C to stop.")
    try:
        while all(p.poll() is None for p in stack.procs):
            time.sleep(0.5)
        print("a component exited, see logs/")
    except KeyboardInterrupt:
        pass
    finally:
        stack.stop()


if __name__ == "__main__":
    main()
