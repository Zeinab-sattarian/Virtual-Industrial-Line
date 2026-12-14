"""
Modbus register map: the single source of truth for the whole project.

Three places use these numbers and must never disagree:
  * the plant simulator (this package)
  * the PLC program (plc/line_control.st, located variables %IX100.x ...)
  * the SCADA gateway (gateway/)

tests/test_registers.py checks that the ST file and docs/register-map.md
still match this file, so a change here that is not mirrored will fail CI.

Addresses are 0-based Modbus addresses (what goes on the wire).
"""
from __future__ import annotations

# --------------------------------------------------------------------------
# Plant simulator Modbus TCP server (the PLC is the MASTER and polls this)
# --------------------------------------------------------------------------
SIM_PORT = 5020
SIM_UNIT_ID = 1

# Discrete inputs (FC2): field sensors -> PLC.  OpenPLC maps them to %IX100.0 ...
DI = {
    "INSPECT_PE": 0,       # photoeye at the inspection station (beam covered by a part)
    "TALL": 1,             # height sensor: part is oversize (valid while INSPECT_PE)
    "DEFECT": 2,           # vision sensor: part is defective (valid while INSPECT_PE)
    "LSL": 3,              # tank level switch low   (< 10 %)
    "LSH": 4,              # tank level switch high  (> 90 %)
    "LSHH": 5,             # tank level switch high-high / overfill (> 95 %)
    "A_RETRACTED": 6,      # pusher A end-of-stroke sensors
    "A_EXTENDED": 7,
    "B_RETRACTED": 8,      # pusher B end-of-stroke sensors
    "B_EXTENDED": 9,
    "MOTOR_OK": 10,        # conveyor motor thermal relay (False = tripped)
    "ESTOP_OK": 11,        # emergency-stop loop (False = pressed or wire broken)
    "PUMP_RUN_FB": 12,     # pump running feedback
    "ENTRY_PE": 13,        # photoeye at the belt entry
}
DI_COUNT = 16

# Coils (FC1/5/15): PLC -> field.  OpenPLC maps them to %QX100.0 ...
CO = {
    "MOTOR_RUN": 0,
    "PUMP_RUN": 1,
    "PUSHER_A": 2,         # True = extend
    "PUSHER_B": 3,
    "LAMP_GREEN": 4,
    "LAMP_AMBER": 5,
    "LAMP_RED": 6,
    "HORN": 7,
}
CO_COUNT = 8

# Input registers (FC4): analog / counter values -> PLC.  OpenPLC: %IW100 ...
IR = {
    "LEVEL_X100": 0,       # tank level transmitter, 0..10000 = 0.00..100.00 %
    "ENCODER": 1,          # conveyor encoder, 1 count = 1 mm of belt, wraps at 65536
    "VALVE_FB_X100": 2,    # inlet valve position feedback, 0..10000
    "BELT_SPEED_MMS": 3,   # belt speed in mm/s
    "HEARTBEAT": 4,        # increments every plant tick; the PLC uses it to detect stale data
}
IR_COUNT = 5

# Holding registers (FC16): PLC -> field.  OpenPLC: %QW100 ...
HR = {
    "VALVE_CMD_X100": 0,   # inlet valve command, 0..10000
}
HR_COUNT = 1

# --------------------------------------------------------------------------
# Simulator-only side channel (NOT polled by the PLC).
# Used by the gateway to act on the "physical world": press the E-stop,
# inject faults, change the feeder.  Lives on the same server, far away
# from the PLC-facing blocks so the two can never be confused.
# --------------------------------------------------------------------------
SIMCTL = {                 # holding registers, FC3 read / FC6 write
    "ESTOP_PRESSED": 100,  # 1 = physical E-stop pressed
    "FAULT_MASK": 101,     # see FAULTS below
    "DEMAND_PCT": 102,     # pump flow scale in %, 50..150 (default 100)
    "FEEDER_ENABLE": 103,  # 1 = parts are fed onto the belt
    "FEEDER_INTERVAL_MS": 104,  # mean spawn interval, 2000..10000
    "RESET_STATS": 105,    # write 1 to zero the counters (self clearing)
}
FAULTS = {                 # bit numbers in SIMCTL["FAULT_MASK"]
    "MOTOR_OVERLOAD": 0,
    "PUSHER_A_JAM": 1,
    "PUSHER_B_JAM": 2,
    "ENCODER_FAIL": 3,
    "LT_FROZEN": 4,
    "VALVE_STUCK_CLOSED": 5,
}
SIMSTAT = {                # input registers, FC4 read-only (ground truth for the HMI animation)
    "SPAWNED": 100,
    "PASSED_OK": 101,
    "DIVERTED_DEFECT": 102,
    "DIVERTED_TALL": 103,
    "MISROUTED": 104,
    "OVERFLOWS": 105,
    "PUMP_DRY_EVENTS": 106,
    "SIM_SECONDS": 107,    # simulated seconds since start (wraps at 65536)
}
PARTS_X_BASE = 110         # IR 110..117: x position in mm of up to 8 parts, 0xFFFF = empty
PARTS_CLS_BASE = 120       # IR 120..127: class of each part (0 OK, 1 DEFECT, 2 TALL)
MAX_PARTS_REPORTED = 8
SIM_IR_BLOCK = 200         # sizes of the datastore blocks
SIM_HR_BLOCK = 200
SIM_DI_BLOCK = 32
SIM_CO_BLOCK = 32

PART_OK, PART_DEFECT, PART_TALL = 0, 1, 2

# --------------------------------------------------------------------------
# PLC Modbus server (OpenPLC listens on 502).  The gateway talks to THIS one.
# Verified against OpenPLC_v3 webserver/core/modbus.cpp:
#   holding regs  0..1023    -> %QW0..%QW1023   (readable, status words)
#   holding regs  1024..2047 -> %MW0..%MW1023   (read/write, commands)
# --------------------------------------------------------------------------
PLC_PORT = 502
PLC_UNIT_ID = 1
MW_BASE = 1024             # Modbus address of %MW0

# Command words (gateway -> PLC): holding registers 1024.. (= %MW0..)
CMD = {
    "WORD": MW_BASE + 0,        # %MW0: bit0 START, bit1 STOP, bit2 RESET, bit3 ACK horn.  PLC clears it after use.
    "LEVEL_SP_X100": MW_BASE + 1,   # %MW1: level setpoint 2000..8000, 0 = use default
    "KP_X100": MW_BASE + 2,         # %MW2: controller gain x100,  0 = use default
    "TI_X10": MW_BASE + 3,          # %MW3: integral time in 0.1 s, 0 = use default
}
CMD_START, CMD_STOP, CMD_RESET, CMD_ACK = 1, 2, 4, 8
SP_MIN_X100, SP_MAX_X100, SP_DEFAULT_X100 = 2000, 8000, 6000
KP_DEFAULT_X100, TI_DEFAULT_X10 = 400, 200

# Status words (PLC -> gateway): holding registers 0.. (= %QW0..)
ST = {
    "STATE": 0,            # PLC state, see STATES
    "ALARMS_LIVE": 1,      # bit field of live alarm conditions, see ALARMS
    "FAULTS_LATCHED": 2,   # bit field of latched faults, see ALARMS
    "FIRST_OUT": 3,        # bit number + 1 of the first fault that tripped, 0 = none
    "OUTPUTS": 4,          # bit0 motor, 1 pump, 2 pusher A, 3 pusher B, 4 green, 5 amber, 6 red, 7 horn
    "LEVEL_PV_X100": 5,
    "LEVEL_SP_X100": 6,
    "VALVE_CMD_X100": 7,
    "INSPECTED": 8,        # parts seen at the inspection photoeye
    "SORTED_A": 9,         # parts ejected by pusher A
    "SORTED_B": 10,        # parts ejected by pusher B
    "QUEUE_DEPTH": 11,     # parts waiting in the tracking queue
    "HEARTBEAT": 12,       # increments every scan, the gateway uses it to detect a stalled PLC
    "KP_X100": 13,
    "TI_X10": 14,
}
ST_COUNT = 15
STATES = {0: "IDLE", 1: "RUNNING", 2: "STOPPING", 3: "FAULT"}
ALARMS = {                 # bit numbers in ALARMS_LIVE and FAULTS_LATCHED
    "ESTOP": 0,
    "MOTOR_OVERLOAD": 1,
    "LEVEL_HIHI": 2,
    "LEVEL_HIGH": 3,       # warning only, never latches
    "LEVEL_LOW": 4,        # warning only, never latches
    "PUMP_DRY_RUN": 5,
    "PUSHER_A_TIMEOUT": 6,
    "PUSHER_B_TIMEOUT": 7,
    "ENCODER_FAIL": 8,
    "LT_MISMATCH": 9,
    "TRACK_QUEUE_FULL": 10,
    "PUSHER_SENSOR_BAD": 11,
    "COMM_LOSS": 12,       # field data stopped changing: the plant (or the link) is gone
    "SORT_MISSED": 13,     # warning: a part reached a busy pusher and was not ejected (spacing too tight)
}
OUT_BITS = {"MOTOR": 0, "PUMP": 1, "PUSHER_A": 2, "PUSHER_B": 3,
            "GREEN": 4, "AMBER": 5, "RED": 6, "HORN": 7}
