"""
Modbus TCP front end of the plant simulator.

Each tick (20 ms of simulated time):
    1. read what the PLC wrote (coils, valve command) and the side-channel controls
    2. advance the physics
    3. publish sensors, counters and part positions

All of it runs on one asyncio event loop, so there is never a half-updated
register table and no locking is needed.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from pymodbus.datastore import ModbusSequentialDataBlock, ModbusServerContext, ModbusSlaveContext
from pymodbus.server import ModbusTcpServer

from . import physics, registers as R

log = logging.getLogger("plant_sim")

FC_COILS, FC_DI, FC_HR, FC_IR = 1, 2, 3, 4      # function codes the datastore uses internally


class SimServer:
    def __init__(self, plant: Optional[physics.Plant] = None, host: str = "127.0.0.1",
                 port: int = R.SIM_PORT, speed: float = 1.0) -> None:
        if speed <= 0:
            raise ValueError("speed must be positive")
        self.plant = plant or physics.Plant()
        self.host, self.port, self.speed = host, port, speed
        self.store = ModbusSlaveContext(
            di=ModbusSequentialDataBlock(0, [0] * R.SIM_DI_BLOCK),
            co=ModbusSequentialDataBlock(0, [0] * R.SIM_CO_BLOCK),
            ir=ModbusSequentialDataBlock(0, [0] * R.SIM_IR_BLOCK),
            hr=ModbusSequentialDataBlock(0, [0] * R.SIM_HR_BLOCK),
            zero_mode=True,
        )
        self._context = ModbusServerContext(slaves={R.SIM_UNIT_ID: self.store}, single=False)
        self._server: Optional[ModbusTcpServer] = None
        self._server_task: Optional[asyncio.Task] = None
        self._loop_task: Optional[asyncio.Task] = None
        self.ticks = 0
        self.overruns = 0
        self._init_simctl_defaults()
        self.publish()

    # ------------------------------------------------------------- datastore io
    def _init_simctl_defaults(self) -> None:
        s = R.SIMCTL
        self.store.setValues(FC_HR, s["ESTOP_PRESSED"], [0])
        self.store.setValues(FC_HR, s["FAULT_MASK"], [0])
        self.store.setValues(FC_HR, s["DEMAND_PCT"], [100])
        self.store.setValues(FC_HR, s["FEEDER_ENABLE"], [1])
        self.store.setValues(FC_HR, s["FEEDER_INTERVAL_MS"], [self.plant.feeder_interval_ms])
        self.store.setValues(FC_HR, s["RESET_STATS"], [0])

    def _hr(self, address: int) -> int:
        return int(self.store.getValues(FC_HR, address, 1)[0])

    def collect(self) -> None:
        """Datastore -> plant."""
        coils = [bool(v) for v in self.store.getValues(FC_COILS, 0, R.CO_COUNT)]
        valve = self._hr(R.HR["VALVE_CMD_X100"])
        self.plant.apply_plc_outputs(coils, valve)
        s = R.SIMCTL
        self.plant.apply_simctl(
            estop=self._hr(s["ESTOP_PRESSED"]) != 0,
            fault_mask=self._hr(s["FAULT_MASK"]),
            demand_pct=self._hr(s["DEMAND_PCT"]),
            feeder_enable=self._hr(s["FEEDER_ENABLE"]) != 0,
            feeder_interval_ms=self._hr(s["FEEDER_INTERVAL_MS"]),
        )
        if self._hr(s["RESET_STATS"]) != 0:
            self.plant.reset_stats()
            self.store.setValues(FC_HR, s["RESET_STATS"], [0])

    def publish(self) -> None:
        """Plant -> datastore."""
        di, ir = self.plant.io_snapshot()
        self.store.setValues(FC_DI, 0, [int(b) for b in di])
        self.store.setValues(FC_IR, 0, ir)
        st = self.plant.stats
        self.store.setValues(FC_IR, R.SIMSTAT["SPAWNED"], [
            st.spawned & 0xFFFF, st.passed_ok & 0xFFFF, st.diverted_defect & 0xFFFF,
            st.diverted_tall & 0xFFFF, st.misrouted & 0xFFFF, st.overflows & 0xFFFF,
            st.pump_dry_events & 0xFFFF, int(self.plant.t) & 0xFFFF,
        ])
        xs = [0xFFFF] * R.MAX_PARTS_REPORTED
        cl = [0] * R.MAX_PARTS_REPORTED
        for i, (x, c) in enumerate(self.plant.parts_report()):
            xs[i], cl[i] = x, c
        self.store.setValues(FC_IR, R.PARTS_X_BASE, xs)
        self.store.setValues(FC_IR, R.PARTS_CLS_BASE, cl)

    def tick(self) -> None:
        self.collect()
        self.plant.step(physics.DT)
        self.publish()
        self.ticks += 1

    # ---------------------------------------------------------------- lifecycle
    async def _run_loop(self) -> None:
        loop = asyncio.get_running_loop()
        period = physics.DT / self.speed
        next_t = loop.time() + period
        while True:
            try:
                self.tick()
            except Exception:                       # never let one bad tick kill the plant
                log.exception("plant tick failed")
            next_t += period
            delay = next_t - loop.time()
            if delay < -1.0:                        # we fell far behind: resync instead of bursting
                self.overruns += 1
                next_t = loop.time() + period
                delay = period
            await asyncio.sleep(max(0.0, delay))

    async def start(self) -> None:
        self._server = ModbusTcpServer(self._context, address=(self.host, self.port))
        self._server_task = asyncio.create_task(self._server.serve_forever())
        # wait until the socket is really listening (or the task died, e.g. port already in use)
        for _ in range(150):
            if self._server_task.done():
                self._server_task.result()                 # re-raises the real error
                raise RuntimeError("Modbus server stopped during start-up")
            if self._server.transport is not None:
                break
            await asyncio.sleep(0.02)
        else:
            raise RuntimeError(f"Modbus server did not start on {self.host}:{self.port}")
        self._loop_task = asyncio.create_task(self._run_loop())
        log.info("plant simulator listening on %s:%d (x%.1f)", self.host, self.port, self.speed)

    async def stop(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()
            await asyncio.gather(self._loop_task, return_exceptions=True)
            self._loop_task = None
        if self._server:
            await self._server.shutdown()
            if self._server_task:
                await asyncio.gather(self._server_task, return_exceptions=True)
            self._server = None
