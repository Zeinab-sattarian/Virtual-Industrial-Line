"""Generates docs/register-map.md from plant_sim/registers.py:  python -m scripts.gen_register_doc"""
from __future__ import annotations

from pathlib import Path

from plant_sim import registers as R

OUT = Path(__file__).resolve().parent.parent / "docs" / "register-map.md"


DI_MEANING = {
    "INSPECT_PE": "Inspection photoeye: a part covers the beam (about 0.4 s per part)",
    "TALL": "Height sensor: part is oversize (valid while INSPECT_PE)",
    "DEFECT": "Vision sensor: part is defective (valid while INSPECT_PE)",
    "LSL": "Tank level switch low (< 10 %, 1 % hysteresis)",
    "LSH": "Tank level switch high (> 90 %)",
    "LSHH": "Tank overfill switch (> 95 %)",
    "A_RETRACTED": "Pusher A end-of-stroke: retracted", "A_EXTENDED": "Pusher A end-of-stroke: extended",
    "B_RETRACTED": "Pusher B end-of-stroke: retracted", "B_EXTENDED": "Pusher B end-of-stroke: extended",
    "MOTOR_OK": "Conveyor motor thermal relay (0 = tripped)",
    "ESTOP_OK": "Emergency-stop loop (0 = pressed or wire broken; fail-safe wiring)",
    "PUMP_RUN_FB": "Discharge pump running feedback",
    "ENTRY_PE": "Belt entry photoeye (not used by the program)",
}
CO_MEANING = {
    "MOTOR_RUN": "Conveyor motor", "PUMP_RUN": "Discharge pump", "PUSHER_A": "Pusher A extend (rejects)",
    "PUSHER_B": "Pusher B extend (oversize)", "LAMP_GREEN": "Signal tower green",
    "LAMP_AMBER": "Signal tower amber", "LAMP_RED": "Signal tower red", "HORN": "Horn",
}


def table(headers: list[str], rows: list[list[str]]) -> str:
    line = lambda cells: "| " + " | ".join(cells) + " |"
    return "\n".join([line(headers), line(["---"] * len(headers))] + [line(r) for r in rows])


def build() -> str:
    parts = ["# Modbus register map", "",
             "Generated from `plant_sim/registers.py` by `python -m scripts.gen_register_doc`. Do not edit by hand:",
             "`tests/test_registers.py` fails when this file is out of date.", "",
             "All addresses are 0-based (as on the wire).", "",
             "## 1. Plant simulator (Modbus TCP server, port %d, unit %d)" % (R.SIM_PORT, R.SIM_UNIT_ID), "",
             "The PLC is the **master** here: OpenPLC polls this device every 100 ms (Settings → slave devices).", "",
             "### Discrete inputs (FC2), sensors → PLC", "",
             table(["Modbus", "OpenPLC", "Name", "Meaning"],
                   [[str(i), f"%IX{100 + i // 8}.{i % 8}", f"`di_{k.lower()}`", DI_MEANING[k]]
                    for k, i in R.DI.items()]), "",
             "### Coils (FC1/5/15), PLC → actuators", "",
             table(["Modbus", "OpenPLC", "Name", "Meaning"],
                   [[str(i), f"%QX{100 + i // 8}.{i % 8}", f"`do_{k.lower()}`", CO_MEANING[k]] for k, i in R.CO.items()]), "",
             "### Input registers (FC4), analog / counters → PLC", "",
             table(["Modbus", "OpenPLC", "Name", "Scaling"],
                   [[str(i), f"%IW{100 + i}", f"`ir_{k.lower()}`",
                     {"LEVEL_X100": "0..10000 = 0.00..100.00 %", "ENCODER": "1 count = 1 mm, wraps at 65536",
                      "VALVE_FB_X100": "0..10000 = 0..100 %", "BELT_SPEED_MMS": "mm/s",
                      "HEARTBEAT": "+1 every 20 ms plant tick (stale-data detection)"}[k]] for k, i in R.IR.items()]), "",
             "### Holding registers (FC16), PLC → actuators", "",
             table(["Modbus", "OpenPLC", "Name", "Scaling"],
                   [[str(i), f"%QW{100 + i}", f"`hr_{k.lower()}`", "0..10000 = 0..100 %"] for k, i in R.HR.items()]), "",
             "### Simulator side channel (not wired to the PLC)", "",
             "Used by the SCADA gateway to act on the *physical world* (engineer role only).", "",
             table(["Modbus (FC3/FC6)", "Name"], [[str(i), f"`{k}`"] for k, i in R.SIMCTL.items()]), "",
             "Fault mask bits in `FAULT_MASK`: " + ", ".join(f"bit {b} = {k}" for k, b in R.FAULTS.items()), "",
             "Ground truth (FC4, read-only, used for the dashboard animation): " +
             ", ".join(f"{i} = {k}" for k, i in R.SIMSTAT.items()) +
             f"; part positions at {R.PARTS_X_BASE}..{R.PARTS_X_BASE + 7} (mm, 0xFFFF = none), classes at "
             f"{R.PARTS_CLS_BASE}..{R.PARTS_CLS_BASE + 7} (0 ok, 1 defect, 2 oversize).", "",
             "## 2. PLC (OpenPLC's own Modbus server, port %d)" % R.PLC_PORT, "",
             "The SCADA gateway is the client here. OpenPLC maps holding registers 0..1023 to `%QW` and "
             "1024..2047 to `%MW` (verified in OpenPLC_v3 `webserver/core/modbus.cpp`).", "",
             "### Status words (FC3 read), holding registers from 0", "",
             table(["Modbus", "OpenPLC", "Name"], [[str(i), f"%QW{i}", f"`st_{k.lower()}`"] for k, i in R.ST.items()]), "",
             "PLC states: " + ", ".join(f"{k} = {v}" for k, v in R.STATES.items()) + ".", "",
             "Output bits in `OUTPUTS`: " + ", ".join(f"bit {b} = {k.lower()}" for k, b in R.OUT_BITS.items()) + ".", "",
             "### Alarm bits (`ALARMS_LIVE` = live conditions, `FAULTS_LATCHED` = latched until RESET)", "",
             table(["Bit", "Alarm"], [[str(b), f"`{k}`"] for k, b in R.ALARMS.items()]), "",
             "### Commands (FC3/FC6/FC16, holding registers from 1024 = `%MW0`)", "",
             table(["Modbus", "OpenPLC", "Name", "Notes"],
                   [[str(a), f"%MW{a - R.MW_BASE}", f"`cmd_{k.lower()}`",
                     {"WORD": "bit0 START, bit1 STOP, bit2 RESET, bit3 ACK (silence horn). **The PLC writes 0 back once it has seen the command**: that is the handshake.",
                      "LEVEL_SP_X100": f"{R.SP_MIN_X100}..{R.SP_MAX_X100}; anything else falls back to {R.SP_DEFAULT_X100}",
                      "KP_X100": "50..2000; else default 400", "TI_X10": "50..1200 (0.1 s units); else default 200"}[k]]
                    for k, a in R.CMD.items()]), "",
             "### OpenPLC slave device settings", "",
             "| Setting | Value |", "| --- | --- |", "| Protocol / address / port | TCP, plant host, %d |" % R.SIM_PORT,
             "| Slave ID | %d |" % R.SIM_UNIT_ID,
             "| Discrete inputs | start 0, size %d |" % R.DI_COUNT, "| Coils | start 0, size %d |" % R.CO_COUNT,
             "| Input registers | start 0, size %d |" % R.IR_COUNT,
             "| Holding registers - read | size 0 |", "| Holding registers - write | start 0, size %d |" % R.HR_COUNT,
             "| Polling period | **100 ms or faster** (see docs/design-notes.md, \"Polling period limit\") |", ""]
    return "\n".join(parts)


if __name__ == "__main__":
    OUT.write_text(build())
    print(f"wrote {OUT}")
