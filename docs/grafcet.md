# Grafcet (control sequence)

The PLC program in `plc/line_control.st` implements this sequence. The numbers are the values of the
`st_state` status word.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> IDLE
    IDLE: 0 IDLE\nall outputs off, amber lamp
    RUNNING: 1 RUNNING\nmotor + pump on, level PI active\ngreen lamp
    STOPPING: 2 STOPPING\nvalve closed, pump off\nbelt keeps running (run-out)
    FAULT: 3 FAULT\nall outputs off, red lamp, horn\nfirst-out stored

    IDLE --> RUNNING: START and inputs valid\nand no latched fault and E-stop OK
    RUNNING --> STOPPING: STOP
    STOPPING --> IDLE: queue empty, pushers idle,\nbelt stopped (run-out max 10 s)
    IDLE --> FAULT: any fault condition
    RUNNING --> FAULT: any fault condition
    STOPPING --> FAULT: any fault condition
    FAULT --> IDLE: RESET and causes gone
```

## Transition conditions in detail

| Transition | Condition (as coded) |
| --- | --- |
| IDLE → RUNNING | `cmd_start` and not `cmd_stop` and `inputs_valid` and no latched fault and `di_estop_ok`. The PI integrator is preloaded to 37.5 % (the valve opening that balances the pump), so there is no start-up kick. |
| RUNNING → STOPPING | `cmd_stop`. STOP wins when START and STOP arrive together. |
| STOPPING → IDLE | The tracking queue is empty and both pushers are idle (controlled run-out, so no part that was already inspected is left unsorted), then the belt speed is below 20 mm/s. A 10 s timer forces the run-out to end. |
| any → FAULT | Any bit of `FAULT_MASK` in the live alarm word, once `inputs_valid`. The lowest-numbered bit among simultaneous faults becomes the *first-out*. |
| FAULT → IDLE | `cmd_rst` and none of the bits in `BLOCK_MASK` still present. Pusher timeout faults are latches inside the pusher blocks and are cleared by the reset itself. Everything else must really be gone (E-stop released, motor relay reset, level below the overfill switch, link back). |

## Pusher sequence (function block `FB_Pusher`)

```mermaid
stateDiagram-v2
    direction LR
    [*] --> Idle
    Idle --> Extending: trigger and retracted
    Extending --> Holding: extended sensor
    Holding --> Retracting: 0.3 s
    Retracting --> Idle: retracted sensor
    Extending --> Faulted: 1.5 s timeout
    Retracting --> Faulted: 1.5 s timeout
    Faulted --> Idle: reset
```

A trigger that arrives while the pusher is busy cannot be served (the part has moved on). It raises the
`SORT_MISSED` warning instead of failing silently.

## Part tracking

Each part that the inspection sensors classify as defective or oversize is queued with
`trigger = encoder + distance` (encoder counts are millimetres, arithmetic in `DINT`, wrapping at 65536).
Each scan, an entry whose distance has been travelled fires its pusher and is removed. Because it is
distance based (not time based) it stays correct when the belt stops, starts, or ramps.

The distances (1125 mm and 2025 mm) are the geometric distance from the inspection beam to each pusher,
minus the travel of the belt during the pusher's 0.2 s approach, minus 25 mm for the average age of a
polled sensor value.
