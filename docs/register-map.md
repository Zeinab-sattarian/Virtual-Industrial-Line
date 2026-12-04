# Modbus register map

Generated from `plant_sim/registers.py` by `python -m scripts.gen_register_doc`. Do not edit by hand:
`tests/test_registers.py` fails when this file is out of date.

All addresses are 0-based (as on the wire).

## 1. Plant simulator (Modbus TCP server, port 5020, unit 1)

The PLC is the **master** here: OpenPLC polls this device every 100 ms (Settings → slave devices).

### Discrete inputs (FC2), sensors → PLC

| Modbus | OpenPLC | Name | Meaning |
| --- | --- | --- | --- |
| 0 | %IX100.0 | `di_inspect_pe` | Inspection photoeye: a part covers the beam (about 0.4 s per part) |
| 1 | %IX100.1 | `di_tall` | Height sensor: part is oversize (valid while INSPECT_PE) |
| 2 | %IX100.2 | `di_defect` | Vision sensor: part is defective (valid while INSPECT_PE) |
| 3 | %IX100.3 | `di_lsl` | Tank level switch low (< 10 %, 1 % hysteresis) |
| 4 | %IX100.4 | `di_lsh` | Tank level switch high (> 90 %) |
| 5 | %IX100.5 | `di_lshh` | Tank overfill switch (> 95 %) |
| 6 | %IX100.6 | `di_a_retracted` | Pusher A end-of-stroke: retracted |
| 7 | %IX100.7 | `di_a_extended` | Pusher A end-of-stroke: extended |
| 8 | %IX101.0 | `di_b_retracted` | Pusher B end-of-stroke: retracted |
| 9 | %IX101.1 | `di_b_extended` | Pusher B end-of-stroke: extended |
| 10 | %IX101.2 | `di_motor_ok` | Conveyor motor thermal relay (0 = tripped) |
| 11 | %IX101.3 | `di_estop_ok` | Emergency-stop loop (0 = pressed or wire broken; fail-safe wiring) |
| 12 | %IX101.4 | `di_pump_run_fb` | Discharge pump running feedback |
| 13 | %IX101.5 | `di_entry_pe` | Belt entry photoeye (not used by the program) |

### Coils (FC1/5/15), PLC → actuators

| Modbus | OpenPLC | Name | Meaning |
| --- | --- | --- | --- |
| 0 | %QX100.0 | `do_motor_run` | Conveyor motor |
| 1 | %QX100.1 | `do_pump_run` | Discharge pump |
| 2 | %QX100.2 | `do_pusher_a` | Pusher A extend (rejects) |
| 3 | %QX100.3 | `do_pusher_b` | Pusher B extend (oversize) |
| 4 | %QX100.4 | `do_lamp_green` | Signal tower green |
| 5 | %QX100.5 | `do_lamp_amber` | Signal tower amber |
| 6 | %QX100.6 | `do_lamp_red` | Signal tower red |
| 7 | %QX100.7 | `do_horn` | Horn |

### Input registers (FC4), analog / counters → PLC

| Modbus | OpenPLC | Name | Scaling |
| --- | --- | --- | --- |
| 0 | %IW100 | `ir_level_x100` | 0..10000 = 0.00..100.00 % |
| 1 | %IW101 | `ir_encoder` | 1 count = 1 mm, wraps at 65536 |
| 2 | %IW102 | `ir_valve_fb_x100` | 0..10000 = 0..100 % |
| 3 | %IW103 | `ir_belt_speed_mms` | mm/s |
| 4 | %IW104 | `ir_heartbeat` | +1 every 20 ms plant tick (stale-data detection) |

### Holding registers (FC16), PLC → actuators

| Modbus | OpenPLC | Name | Scaling |
| --- | --- | --- | --- |
| 0 | %QW100 | `hr_valve_cmd_x100` | 0..10000 = 0..100 % |

### Simulator side channel (not wired to the PLC)

Used by the SCADA gateway to act on the *physical world* (engineer role only).

| Modbus (FC3/FC6) | Name |
| --- | --- |
| 100 | `ESTOP_PRESSED` |
| 101 | `FAULT_MASK` |
| 102 | `DEMAND_PCT` |
| 103 | `FEEDER_ENABLE` |
| 104 | `FEEDER_INTERVAL_MS` |
| 105 | `RESET_STATS` |

Fault mask bits in `FAULT_MASK`: bit 0 = MOTOR_OVERLOAD, bit 1 = PUSHER_A_JAM, bit 2 = PUSHER_B_JAM, bit 3 = ENCODER_FAIL, bit 4 = LT_FROZEN, bit 5 = VALVE_STUCK_CLOSED

Ground truth (FC4, read-only, used for the dashboard animation): 100 = SPAWNED, 101 = PASSED_OK, 102 = DIVERTED_DEFECT, 103 = DIVERTED_TALL, 104 = MISROUTED, 105 = OVERFLOWS, 106 = PUMP_DRY_EVENTS, 107 = SIM_SECONDS; part positions at 110..117 (mm, 0xFFFF = none), classes at 120..127 (0 ok, 1 defect, 2 oversize).

## 2. PLC (OpenPLC's own Modbus server, port 502)

The SCADA gateway is the client here. OpenPLC maps holding registers 0..1023 to `%QW` and 1024..2047 to `%MW` (verified in OpenPLC_v3 `webserver/core/modbus.cpp`).

### Status words (FC3 read), holding registers from 0

| Modbus | OpenPLC | Name |
| --- | --- | --- |
| 0 | %QW0 | `st_state` |
| 1 | %QW1 | `st_alarms_live` |
| 2 | %QW2 | `st_faults_latched` |
| 3 | %QW3 | `st_first_out` |
| 4 | %QW4 | `st_outputs` |
| 5 | %QW5 | `st_level_pv_x100` |
| 6 | %QW6 | `st_level_sp_x100` |
| 7 | %QW7 | `st_valve_cmd_x100` |
| 8 | %QW8 | `st_inspected` |
| 9 | %QW9 | `st_sorted_a` |
| 10 | %QW10 | `st_sorted_b` |
| 11 | %QW11 | `st_queue_depth` |
| 12 | %QW12 | `st_heartbeat` |
| 13 | %QW13 | `st_kp_x100` |
| 14 | %QW14 | `st_ti_x10` |

PLC states: 0 = IDLE, 1 = RUNNING, 2 = STOPPING, 3 = FAULT.

Output bits in `OUTPUTS`: bit 0 = motor, bit 1 = pump, bit 2 = pusher_a, bit 3 = pusher_b, bit 4 = green, bit 5 = amber, bit 6 = red, bit 7 = horn.

### Alarm bits (`ALARMS_LIVE` = live conditions, `FAULTS_LATCHED` = latched until RESET)

| Bit | Alarm |
| --- | --- |
| 0 | `ESTOP` |
| 1 | `MOTOR_OVERLOAD` |
| 2 | `LEVEL_HIHI` |
| 3 | `LEVEL_HIGH` |
| 4 | `LEVEL_LOW` |
| 5 | `PUMP_DRY_RUN` |
| 6 | `PUSHER_A_TIMEOUT` |
| 7 | `PUSHER_B_TIMEOUT` |
| 8 | `ENCODER_FAIL` |
| 9 | `LT_MISMATCH` |
| 10 | `TRACK_QUEUE_FULL` |
| 11 | `PUSHER_SENSOR_BAD` |
| 12 | `COMM_LOSS` |
| 13 | `SORT_MISSED` |

### Commands (FC3/FC6/FC16, holding registers from 1024 = `%MW0`)

| Modbus | OpenPLC | Name | Notes |
| --- | --- | --- | --- |
| 1024 | %MW0 | `cmd_word` | bit0 START, bit1 STOP, bit2 RESET, bit3 ACK (silence horn). **The PLC writes 0 back once it has seen the command**: that is the handshake. |
| 1025 | %MW1 | `cmd_level_sp_x100` | 2000..8000; anything else falls back to 6000 |
| 1026 | %MW2 | `cmd_kp_x100` | 50..2000; else default 400 |
| 1027 | %MW3 | `cmd_ti_x10` | 50..1200 (0.1 s units); else default 200 |

### OpenPLC slave device settings

| Setting | Value |
| --- | --- |
| Protocol / address / port | TCP, plant host, 5020 |
| Slave ID | 1 |
| Discrete inputs | start 0, size 16 |
| Coils | start 0, size 8 |
| Input registers | start 0, size 5 |
| Holding registers - read | size 0 |
| Holding registers - write | start 0, size 1 |
| Polling period | **100 ms or faster** (see docs/design-notes.md, "Polling period limit") |
