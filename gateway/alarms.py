"""
Alarm management for the SCADA layer (pure logic, no I/O, easy to test).

Lifecycle (simplified ISA-18.2):

    NORMAL --condition--> ACTIVE_UNACK --ack--> ACTIVE_ACK --condition gone--> NORMAL
                              |                                   
                              +--condition gone--> RTN_UNACK --ack--> NORMAL

The PLC only reports raw conditions (bit fields).  Deciding what an operator
sees, in which order, and what has been acknowledged is the SCADA's job.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Optional

from plant_sim import registers as R


class AlarmState(str, Enum):
    ACTIVE_UNACK = "ACTIVE_UNACK"
    ACTIVE_ACK = "ACTIVE_ACK"
    RTN_UNACK = "RTN_UNACK"          # returned to normal, operator has not seen it yet


@dataclass(frozen=True)
class AlarmDef:
    name: str
    priority: int                    # 1 = critical, 2 = major, 3 = minor / warning
    text: str                        # what happened
    action: str                      # what the operator should do
    latching: bool = True            # latched in the PLC until RESET


# Operator-facing definitions for every PLC alarm bit.
PLC_ALARMS: dict[str, AlarmDef] = {
    "ESTOP": AlarmDef("ESTOP", 1, "Emergency stop pressed or loop open",
                      "Make the area safe, release the E-stop, then RESET."),
    "MOTOR_OVERLOAD": AlarmDef("MOTOR_OVERLOAD", 1, "Conveyor motor overload (thermal relay tripped)",
                               "Check the belt for a jam, let the motor cool, then RESET."),
    "LEVEL_HIHI": AlarmDef("LEVEL_HIHI", 1, "Tank overfill switch active (above 95 %)",
                           "Inlet is shut. Find out why the level rose, then RESET."),
    "LEVEL_HIGH": AlarmDef("LEVEL_HIGH", 3, "Tank level above 90 %",
                           "Check the downstream demand and the level setpoint.", latching=False),
    "LEVEL_LOW": AlarmDef("LEVEL_LOW", 3, "Tank level below 10 %",
                          "Check the inlet valve and supply.", latching=False),
    "PUMP_DRY_RUN": AlarmDef("PUMP_DRY_RUN", 1, "Discharge pump protection: level too low while pumping",
                             "Check the inlet valve and supply, refill, then RESET."),
    "PUSHER_A_TIMEOUT": AlarmDef("PUSHER_A_TIMEOUT", 2, "Pusher A did not reach its end position in time",
                                 "Check air supply, blade and end-of-stroke sensors, then RESET."),
    "PUSHER_B_TIMEOUT": AlarmDef("PUSHER_B_TIMEOUT", 2, "Pusher B did not reach its end position in time",
                                 "Check air supply, blade and end-of-stroke sensors, then RESET."),
    "ENCODER_FAIL": AlarmDef("ENCODER_FAIL", 2, "Belt encoder not counting while the motor runs",
                             "Check the encoder and the belt drive. Clear the belt before RESET."),
    "LT_MISMATCH": AlarmDef("LT_MISMATCH", 2, "Level transmitter disagrees with the level switches",
                            "Level reading is not trustworthy. Check the transmitter, then RESET."),
    "TRACK_QUEUE_FULL": AlarmDef("TRACK_QUEUE_FULL", 3, "Part tracking queue is full",
                                 "Too many parts in transit. Reduce the feed rate.", latching=False),
    "PUSHER_SENSOR_BAD": AlarmDef("PUSHER_SENSOR_BAD", 2, "Pusher reports extended and retracted at once",
                                  "Wiring or sensor fault on a pusher. Check both end sensors."),
    "COMM_LOSS": AlarmDef("COMM_LOSS", 1, "PLC lost contact with the plant I/O",
                          "Check the field network and the plant simulator, then RESET."),
    "SORT_MISSED": AlarmDef("SORT_MISSED", 3, "A part reached a busy pusher and was not ejected",
                            "Parts are too close together. Reduce the feed rate.", latching=False),
}

# Alarms raised by the gateway itself (not from the PLC).
GATEWAY_ALARMS: dict[str, AlarmDef] = {
    "PLC_LINK": AlarmDef("PLC_LINK", 1, "No communication with the PLC",
                         "Check that the PLC runtime is running and reachable.", latching=False),
    "PLC_STALLED": AlarmDef("PLC_STALLED", 1, "PLC is reachable but not executing (heartbeat frozen)",
                            "Restart the PLC program.", latching=False),
    "SCAN_RATE": AlarmDef("SCAN_RATE", 3, "PLC scan rate is off nominal; PI tuning assumes 50 scans/s",
                          "Check the PLC load and the task interval (20 ms).", latching=False),
    "PLANT_LINK": AlarmDef("PLANT_LINK", 2, "No communication with the plant simulator",
                           "Check that the plant simulator is running.", latching=False),
}

ALL_DEFS = {**PLC_ALARMS, **GATEWAY_ALARMS}


@dataclass
class Alarm:
    definition: AlarmDef
    state: AlarmState
    raised_at: float
    acked_at: Optional[float] = None
    acked_by: Optional[str] = None
    cleared_at: Optional[float] = None
    count: int = 1                   # how many times it has been raised since it was last NORMAL


@dataclass
class AlarmEvent:
    """Something that happened to an alarm: written to the event log."""
    ts: float
    name: str
    kind: str                        # RAISED | ACKED | CLEARED | RETURNED | REPEAT
    priority: int
    text: str
    user: Optional[str] = None


def plc_bits_to_names(word: int) -> set[str]:
    return {n for n, b in R.ALARMS.items() if (word >> b) & 1}


class AlarmManager:
    def __init__(self) -> None:
        self._active: dict[str, Alarm] = {}
        self.history: list[dict] = []            # closed alarms, newest last
        self.max_history = 500

    # ------------------------------------------------------------------ input
    def update(self, now: float, conditions: Iterable[str]) -> list[AlarmEvent]:
        """Feed the set of alarm names that are true right now."""
        present = set(conditions)
        unknown = present - set(ALL_DEFS)
        if unknown:
            raise ValueError(f"unknown alarm(s): {sorted(unknown)}")
        events: list[AlarmEvent] = []

        for name in sorted(present, key=lambda n: (ALL_DEFS[n].priority, n)):
            d = ALL_DEFS[name]
            a = self._active.get(name)
            if a is None:
                self._active[name] = Alarm(d, AlarmState.ACTIVE_UNACK, now)
                events.append(AlarmEvent(now, name, "RAISED", d.priority, d.text))
            elif a.state is AlarmState.RTN_UNACK:
                # it came back before the operator acknowledged the return: raise it again
                a.state = AlarmState.ACTIVE_UNACK
                a.raised_at = now
                a.cleared_at = None
                a.count += 1
                events.append(AlarmEvent(now, name, "REPEAT", d.priority, d.text))

        for name in list(self._active):
            if name in present:
                continue
            a = self._active[name]
            if a.state is AlarmState.ACTIVE_UNACK:
                a.state = AlarmState.RTN_UNACK
                a.cleared_at = now
                events.append(AlarmEvent(now, name, "RETURNED", a.definition.priority,
                                         f"{a.definition.text} (back to normal, not acknowledged)"))
            elif a.state is AlarmState.ACTIVE_ACK:
                a.cleared_at = now
                self._close(name)
                events.append(AlarmEvent(now, name, "CLEARED", a.definition.priority,
                                         f"{a.definition.text} (cleared)"))
        return events

    # ----------------------------------------------------------------- operator
    def ack(self, now: float, name: str, user: str) -> list[AlarmEvent]:
        a = self._active.get(name)
        if a is None:
            raise KeyError(name)
        if a.state is AlarmState.ACTIVE_ACK:
            return []
        events = [AlarmEvent(now, name, "ACKED", a.definition.priority, a.definition.text, user)]
        a.acked_at, a.acked_by = now, user
        if a.state is AlarmState.RTN_UNACK:
            self._close(name)                    # was already gone: acknowledging closes it
        else:
            a.state = AlarmState.ACTIVE_ACK
        return events

    def ack_all(self, now: float, user: str) -> list[AlarmEvent]:
        events: list[AlarmEvent] = []
        for name in list(self._active):
            events += self.ack(now, name, user)
        return events

    # ------------------------------------------------------------------- output
    def active(self) -> list[Alarm]:
        """Most urgent first: unacknowledged before acknowledged, then priority, then age."""
        def key(a: Alarm):
            unacked = a.state in (AlarmState.ACTIVE_UNACK, AlarmState.RTN_UNACK)
            return (0 if unacked else 1, a.definition.priority, a.raised_at)
        return sorted(self._active.values(), key=key)

    def has_unacked(self) -> bool:
        return any(a.state in (AlarmState.ACTIVE_UNACK, AlarmState.RTN_UNACK) for a in self._active.values())

    def to_json(self) -> dict:
        items = [{
            "name": a.definition.name, "priority": a.definition.priority, "text": a.definition.text,
            "action": a.definition.action, "state": a.state.value, "raised_at": a.raised_at,
            "acked_at": a.acked_at, "acked_by": a.acked_by, "cleared_at": a.cleared_at, "count": a.count,
        } for a in self.active()]
        return {
            "active": items,
            "unacked": sum(1 for i in items if i["state"] in ("ACTIVE_UNACK", "RTN_UNACK")),
            "highest_priority": min((i["priority"] for i in items), default=None),
        }

    # ----------------------------------------------------------------- internal
    def _close(self, name: str) -> None:
        a = self._active.pop(name)
        self.history.append({
            "name": name, "priority": a.definition.priority, "text": a.definition.text,
            "raised_at": a.raised_at, "acked_at": a.acked_at, "acked_by": a.acked_by,
            "cleared_at": a.cleared_at, "count": a.count,
        })
        if len(self.history) > self.max_history:
            del self.history[: len(self.history) - self.max_history]
