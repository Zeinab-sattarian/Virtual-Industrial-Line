"""
Physics of the virtual line.  Pure Python, no I/O, no threads, no sleeping.

The model is deliberately small but honest about the things that make PLC
programming hard in real life:
  * sensors are noisy, have hysteresis, and can freeze
  * the belt accelerates, so "motor on" does not mean "moving"
  * pushers take time to travel and can jam
  * the E-stop is hardwired: it cuts power regardless of what the PLC says
  * the PLC only sees the world every 100 ms (that is done by the caller)

Everything is advanced by Plant.step(dt) with a fixed dt, so a test can
simulate ten minutes of production in well under a second.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from . import registers as R

DT = 0.02                      # s, plant integration step (50 Hz)

# ---- geometry, metres from the start of the belt -----------------------------
BELT_LENGTH = 4.0
PART_LENGTH = 0.20             # a cathode sheet is 20 cm long along the belt
X_ENTRY = 0.30                 # entry photoeye
X_INSPECT = 1.00               # inspection photoeye + height + vision sensors
X_PUSH_A = 2.20                # pusher A (defective parts)
X_PUSH_B = 3.10                # pusher B (oversize parts)
PUSH_ZONE = 0.12               # half width of the area a blade can sweep
MIN_SPAWN_GAP = 1.00           # feeder spacing: 2 s at full speed, longer than one pusher cycle (~1.1 s + latency)

BELT_SPEED = 0.50              # m/s at full speed
BELT_ACCEL = 1.00              # m/s^2

PUSHER_STROKE_S = 0.40         # time for a full stroke
EJECT_AT = 0.50                # the blade touches the part when travel passes 50 %

# ---- tank -------------------------------------------------------------------
TANK_CAPACITY_M3 = 10.0
Q_IN_MAX = 0.40                # m^3/s through a fully open inlet valve
Q_PUMP = 0.15                  # m^3/s discharge pump at 100 % demand
VALVE_TAU = 2.0                # s, first order lag of the valve actuator
VALVE_ESTOP_TAU = 0.3          # s, spring return after an E-stop is much faster
LT_NOISE_X100 = 8.0            # sigma of level transmitter noise, in 0.01 % units
PUMP_DRY_FRACTION = 0.02       # pump runs dry below 2 % level

FEEDER_MIN_INTERVAL_MS = 2000
FEEDER_MAX_INTERVAL_MS = 10000
P_DEFECT = 0.15
P_TALL = 0.15


@dataclass
class Part:
    uid: int
    x: float                   # centre position, m
    cls: int                   # R.PART_OK / PART_DEFECT / PART_TALL


@dataclass
class Stats:
    spawned: int = 0
    passed_ok: int = 0
    diverted_defect: int = 0
    diverted_tall: int = 0
    misrouted: int = 0         # anything that ended up in the wrong bin
    overflows: int = 0
    pump_dry_events: int = 0


class Belt:
    """Conveyor with a speed ramp and an incremental encoder (1 count = 1 mm)."""

    def __init__(self) -> None:
        self.speed = 0.0       # m/s
        self.travel_mm = 0.0   # total belt travel since start, float

    def step(self, motor_on: bool, dt: float) -> None:
        target = BELT_SPEED if motor_on else 0.0
        max_dv = BELT_ACCEL * dt
        dv = target - self.speed
        self.speed += max(-max_dv, min(max_dv, dv))
        self.travel_mm += self.speed * dt * 1000.0


class Pusher:
    """Pneumatic pusher: 0.0 = fully retracted, 1.0 = fully extended."""

    def __init__(self, x: float) -> None:
        self.x = x
        self.pos = 0.0
        self.jammed = False

    @property
    def retracted(self) -> bool:
        return self.pos <= 0.02

    @property
    def extended(self) -> bool:
        return self.pos >= 0.98

    def step(self, extend_cmd: bool, dt: float) -> bool:
        """Advance the stroke. Returns True on the tick the blade reaches the belt."""
        if self.jammed:
            return False
        prev = self.pos
        step = dt / PUSHER_STROKE_S
        self.pos = min(1.0, self.pos + step) if extend_cmd else max(0.0, self.pos - step)
        return extend_cmd and prev < EJECT_AT <= self.pos


class Tank:
    """Process tank with an analog inlet valve and a fixed-speed discharge pump."""

    def __init__(self, level_pct: float = 30.0) -> None:
        self.volume = TANK_CAPACITY_M3 * level_pct / 100.0
        self.valve_pos = 0.0           # 0..1, lags the command
        self.lsl = self.lsh = self.lshh = False
        self._update_switches()

    @property
    def level_pct(self) -> float:
        return 100.0 * self.volume / TANK_CAPACITY_M3

    def _update_switches(self) -> None:
        """Level switches with 1 % hysteresis, like real float switches."""
        lvl = self.level_pct
        self.lsl = lvl < 10.0 if not self.lsl else lvl < 11.0
        self.lsh = lvl > 90.0 if not self.lsh else lvl > 89.0
        self.lshh = lvl > 95.0 if not self.lshh else lvl > 94.0

    def step(self, valve_cmd: float, valve_stuck_closed: bool, pump_on: bool,
             demand_pct: float, dt: float, spring_return: bool = False) -> tuple[bool, bool]:
        """Advance the tank. Returns (overflowing, pump_running_dry)."""
        target = 0.0 if valve_stuck_closed else max(0.0, min(1.0, valve_cmd))
        # exact solution of a first-order lag over dt, stable for any dt
        tau = VALVE_ESTOP_TAU if spring_return else VALVE_TAU
        self.valve_pos += (target - self.valve_pos) * (1.0 - math.exp(-dt / tau))
        if valve_stuck_closed:
            self.valve_pos = 0.0

        q_in = Q_IN_MAX * self.valve_pos
        dry = pump_on and self.volume <= PUMP_DRY_FRACTION * TANK_CAPACITY_M3
        q_out = Q_PUMP * demand_pct / 100.0 if pump_on else 0.0
        if dry:
            q_out = min(q_out, q_in)           # a dry pump moves only what arrives
        self.volume += (q_in - q_out) * dt

        overflow = self.volume > TANK_CAPACITY_M3
        self.volume = max(0.0, min(TANK_CAPACITY_M3, self.volume))
        self._update_switches()
        return overflow, dry


class Plant:
    """The whole line. Call step() at DT, read sensors with io_snapshot()."""

    def __init__(self, seed: int = 1, initial_level_pct: float = 30.0) -> None:
        self._rng = random.Random(seed)            # decides spawn timing and classes
        self._noise = random.Random(seed + 1000)   # sensor noise, separate so reads never change the line
        self.t = 0.0
        self.ticks = 0
        self.belt = Belt()
        self.tank = Tank(initial_level_pct)
        self.push_a = Pusher(X_PUSH_A)
        self.push_b = Pusher(X_PUSH_B)
        self.parts: list[Part] = []
        self.stats = Stats()
        self._uid = 0

        # actuator commands coming from the PLC
        self.motor_cmd = False
        self.pump_cmd = False
        self.push_a_cmd = False
        self.push_b_cmd = False
        self.valve_cmd = 0.0                       # 0..1
        self.lamps = {"green": False, "amber": False, "red": False, "horn": False}

        # "physical world" controls (not wired to the PLC)
        self.estop_pressed = False
        self.fault_mask = 0
        self.demand_pct = 100
        self.feeder_enable = True
        self.feeder_interval_ms = 4000
        self._spawn_timer = 1.0

        self._lt_x100 = int(self.tank.level_pct * 100)
        self._lt_frozen_at: int | None = None
        self._overflow_active = False
        self._dry_active = False
        self._encoder_frozen_at: int | None = None
        self._motor_on = False
        self._pump_on = False

    # ------------------------------------------------------------------ helpers
    def _fault(self, name: str) -> bool:
        return bool((self.fault_mask >> R.FAULTS[name]) & 1)

    def _beam_part(self, x_beam: float) -> Part | None:
        for p in self.parts:
            if abs(p.x - x_beam) <= PART_LENGTH / 2:
                return p
        return None

    # ----------------------------------------------------------- inputs to plant
    def apply_plc_outputs(self, coils: list[bool] | tuple[bool, ...], valve_cmd_x100: int) -> None:
        """What the PLC wrote last: 8 coils and the valve command."""
        c = list(coils) + [False] * (R.CO_COUNT - len(coils))
        self.motor_cmd = bool(c[R.CO["MOTOR_RUN"]])
        self.pump_cmd = bool(c[R.CO["PUMP_RUN"]])
        self.push_a_cmd = bool(c[R.CO["PUSHER_A"]])
        self.push_b_cmd = bool(c[R.CO["PUSHER_B"]])
        self.lamps = {"green": bool(c[R.CO["LAMP_GREEN"]]), "amber": bool(c[R.CO["LAMP_AMBER"]]),
                      "red": bool(c[R.CO["LAMP_RED"]]), "horn": bool(c[R.CO["HORN"]])}
        self.valve_cmd = max(0, min(10000, int(valve_cmd_x100))) / 10000.0

    def apply_simctl(self, estop: bool, fault_mask: int, demand_pct: int,
                     feeder_enable: bool, feeder_interval_ms: int) -> None:
        """Side channel used by the gateway. Everything is clamped to a safe range."""
        self.estop_pressed = bool(estop)
        self.fault_mask = int(fault_mask) & 0xFFFF
        self.demand_pct = max(50, min(150, int(demand_pct)))
        self.feeder_enable = bool(feeder_enable)
        self.feeder_interval_ms = max(FEEDER_MIN_INTERVAL_MS,
                                      min(FEEDER_MAX_INTERVAL_MS, int(feeder_interval_ms)))

    def reset_stats(self) -> None:
        self.stats = Stats()

    # ---------------------------------------------------------------------- step
    def step(self, dt: float = DT) -> None:
        self.t += dt
        self.ticks += 1
        estop = self.estop_pressed

        # The E-stop loop is hardwired: it removes power from motor, pump and
        # pusher solenoids and the valve spring-returns shut, whatever the PLC says.
        motor_tripped = self._fault("MOTOR_OVERLOAD")
        self._motor_on = self.motor_cmd and not motor_tripped and not estop
        self._pump_on = self.pump_cmd and not estop
        valve_cmd = 0.0 if estop else self.valve_cmd
        cmd_a = self.push_a_cmd and not estop
        cmd_b = self.push_b_cmd and not estop
        self.push_a.jammed = self._fault("PUSHER_A_JAM")
        self.push_b.jammed = self._fault("PUSHER_B_JAM")

        # belt and parts
        self.belt.step(self._motor_on, dt)
        for p in self.parts:
            p.x += self.belt.speed * dt

        # pushers eject a part when the blade reaches the belt
        for pusher, cmd, expected, label in ((self.push_a, cmd_a, R.PART_DEFECT, "defect"),
                                             (self.push_b, cmd_b, R.PART_TALL, "tall")):
            if pusher.step(cmd, dt):
                self._eject(pusher, expected, label)

        # parts leaving the end of the belt
        for p in [p for p in self.parts if p.x > BELT_LENGTH]:
            self.parts.remove(p)
            if p.cls == R.PART_OK:
                self.stats.passed_ok += 1
            else:
                self.stats.misrouted += 1

        self._feeder(dt)

        # tank
        overflow, dry = self.tank.step(valve_cmd, self._fault("VALVE_STUCK_CLOSED"),
                                       self._pump_on, self.demand_pct, dt, spring_return=estop)
        if overflow and not self._overflow_active:
            self.stats.overflows += 1
        self._overflow_active = overflow
        if dry and not self._dry_active:
            self.stats.pump_dry_events += 1
        self._dry_active = dry

        self._update_level_transmitter()

    def _eject(self, pusher: Pusher, expected: int, label: str) -> None:
        in_reach = [p for p in self.parts if abs(p.x - pusher.x) <= PUSH_ZONE]
        if not in_reach:
            return                                   # blade swept an empty belt
        part = min(in_reach, key=lambda p: abs(p.x - pusher.x))
        self.parts.remove(part)
        if part.cls == expected:
            if label == "defect":
                self.stats.diverted_defect += 1
            else:
                self.stats.diverted_tall += 1
        else:
            self.stats.misrouted += 1

    def _feeder(self, dt: float) -> None:
        self._spawn_timer -= dt
        if self._spawn_timer > 0:
            return
        entry_clear = all(p.x >= MIN_SPAWN_GAP for p in self.parts)
        if not (self.feeder_enable and entry_clear):
            self._spawn_timer = 0.2                  # try again shortly
            return
        r = self._rng.random()
        cls = R.PART_DEFECT if r < P_DEFECT else (R.PART_TALL if r < P_DEFECT + P_TALL else R.PART_OK)
        self._uid += 1
        self.parts.append(Part(self._uid, 0.0, cls))
        self.stats.spawned += 1
        mean = self.feeder_interval_ms / 1000.0
        self._spawn_timer = mean * self._rng.uniform(0.75, 1.25)

    def _update_level_transmitter(self) -> None:
        true_x100 = self.tank.level_pct * 100.0
        if self._fault("LT_FROZEN"):
            if self._lt_frozen_at is None:
                self._lt_frozen_at = self._lt_x100
            self._lt_x100 = self._lt_frozen_at
            return
        self._lt_frozen_at = None
        noisy = true_x100 + self._noise.gauss(0.0, LT_NOISE_X100)
        self._lt_x100 = max(0, min(10000, int(round(noisy))))

    # ------------------------------------------------------------------- outputs
    def io_snapshot(self) -> tuple[list[bool], list[int]]:
        """Sensor values exactly as the PLC would read them: (16 discrete inputs, 5 input registers)."""
        di = [False] * R.DI_COUNT
        inspect = self._beam_part(X_INSPECT)
        di[R.DI["INSPECT_PE"]] = inspect is not None
        di[R.DI["TALL"]] = inspect is not None and inspect.cls == R.PART_TALL
        di[R.DI["DEFECT"]] = inspect is not None and inspect.cls == R.PART_DEFECT
        di[R.DI["LSL"]] = self.tank.lsl
        di[R.DI["LSH"]] = self.tank.lsh
        di[R.DI["LSHH"]] = self.tank.lshh
        di[R.DI["A_RETRACTED"]] = self.push_a.retracted
        di[R.DI["A_EXTENDED"]] = self.push_a.extended
        di[R.DI["B_RETRACTED"]] = self.push_b.retracted
        di[R.DI["B_EXTENDED"]] = self.push_b.extended
        di[R.DI["MOTOR_OK"]] = not self._fault("MOTOR_OVERLOAD")
        di[R.DI["ESTOP_OK"]] = not self.estop_pressed
        di[R.DI["PUMP_RUN_FB"]] = self._pump_on
        di[R.DI["ENTRY_PE"]] = self._beam_part(X_ENTRY) is not None

        enc = int(self.belt.travel_mm) & 0xFFFF
        if self._fault("ENCODER_FAIL"):
            if self._encoder_frozen_at is None:
                self._encoder_frozen_at = enc
            enc = self._encoder_frozen_at
        else:
            self._encoder_frozen_at = None

        ir = [0] * R.IR_COUNT
        ir[R.IR["LEVEL_X100"]] = self._lt_x100
        ir[R.IR["ENCODER"]] = enc
        ir[R.IR["VALVE_FB_X100"]] = int(round(self.tank.valve_pos * 10000))
        ir[R.IR["BELT_SPEED_MMS"]] = int(round(self.belt.speed * 1000))
        ir[R.IR["HEARTBEAT"]] = self.ticks & 0xFFFF
        return di, ir

    def parts_report(self) -> list[tuple[int, int]]:
        """(x in mm, class) for up to 8 parts, furthest along the belt first."""
        ordered = sorted(self.parts, key=lambda p: -p.x)[: R.MAX_PARTS_REPORTED]
        return [(max(0, min(0xFFFE, int(round(p.x * 1000)))), p.cls) for p in ordered]

    def truth(self) -> dict:
        """Ground truth for tests and debugging (not visible to the PLC)."""
        return {
            "t": round(self.t, 3), "level_pct": self.tank.level_pct, "valve_pos": self.tank.valve_pos,
            "belt_speed": self.belt.speed, "parts": len(self.parts),
            "pusher_a": self.push_a.pos, "pusher_b": self.push_b.pos,
            "stats": self.stats.__dict__.copy(),
        }
