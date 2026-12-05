"""Run the plant simulator:  python -m plant_sim --port 5020"""
from __future__ import annotations

import argparse
import asyncio
import logging
import signal

from . import physics, registers as R
from .server import SimServer


async def amain(args: argparse.Namespace) -> None:
    plant = physics.Plant(seed=args.seed, initial_level_pct=args.level)
    srv = SimServer(plant, host=args.host, port=args.port, speed=args.speed)
    await srv.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:      # Windows
            pass
    try:
        await stop.wait()
    finally:
        await srv.stop()


def main() -> None:
    ap = argparse.ArgumentParser(description="Virtual copper-cathode line (plant simulator)")
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 when OpenPLC runs in Docker")
    ap.add_argument("--port", type=int, default=R.SIM_PORT)
    ap.add_argument("--seed", type=int, default=1, help="same seed = same sequence of parts")
    ap.add_argument("--speed", type=float, default=1.0, help="simulation speed factor")
    ap.add_argument("--level", type=float, default=30.0, help="initial tank level in percent")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    asyncio.run(amain(args))


if __name__ == "__main__":
    main()
