"""Run the SCADA gateway:  python -m gateway --plc-host 127.0.0.1 --static scada/dist"""
from __future__ import annotations

import argparse
import logging

from aiohttp import web

from .app import Config, make_app


def main() -> None:
    cfg = Config.from_env()
    ap = argparse.ArgumentParser(description="SCADA gateway for the virtual industrial line")
    ap.add_argument("--plc-host", default=cfg.plc_host)
    ap.add_argument("--plc-port", type=int, default=cfg.plc_port)
    ap.add_argument("--sim-host", default=cfg.sim_host)
    ap.add_argument("--sim-port", type=int, default=cfg.sim_port)
    ap.add_argument("--host", default=cfg.http_host, help="HTTP bind address (0.0.0.0 to expose on the LAN)")
    ap.add_argument("--port", type=int, default=cfg.http_port)
    ap.add_argument("--db", default=cfg.db_path)
    ap.add_argument("--static", default=cfg.static_dir, help="folder with the built dashboard")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg.plc_host, cfg.plc_port, cfg.sim_host, cfg.sim_port = a.plc_host, a.plc_port, a.sim_host, a.sim_port
    cfg.http_host, cfg.http_port, cfg.db_path, cfg.static_dir = a.host, a.port, a.db, a.static
    logging.getLogger("gateway").warning(
        "demo accounts viewer/viewer, operator/operator, engineer/engineer are active: local use only")
    web.run_app(make_app(cfg), host=cfg.http_host, port=cfg.http_port, print=None)


if __name__ == "__main__":
    main()
