# FlexRay schedule: chassis

37 static and 9 dynamic PDUs from 8 nodes on a 10 Mbit/s, 5 ms cycle (protocol 2.1). Static segment 2.58 ms (76 slots, 25 owned), dynamic segment 2.30 ms (383 minislots). All rate and deadline requirements hold.

## Cluster parameters

| parameter | value |
|---|---|
| protocol | 2.1 |
| gChannels | AB |
| bit_rate_mbps | 10.0 |
| gdMacrotick_us | 1.0 |
| gdCycle_us | 5000 |
| gMacroPerCycle | 5000 |
| gdTSSTransmitter | 11 |
| gdActionPointOffset | 3 |
| gPayloadLengthStatic_words | 8 |
| gdStaticSlot | 34 |
| gNumberOfStaticSlots | 76 |
| adActionPointDifference | 1 |
| gdMinislot | 6 |
| gdMinislotActionPointOffset | 2 |
| gNumberOfMinislots | 383 |
| gdDynamicSlotIdlePhase | 1 |
| gdSymbolWindow | 13 |
| gdNIT | 104 |

Key slots (sync frames): VCU 1, ESC 2, EPS 3, GW 4.

## Slot and bandwidth use

![Static segment matrix](img/schedule_matrix.png)

| channel | slots owned | cells assigned | busy incl. null frames | load | payload kbit/s | dynamic minislots, all frames at once |
|---|---|---|---:|---|---|---|
| A | 25 / 76 | 1067 / 4864 (22%) | 1600 | 14.6% | 418.6 | 85 / 383 |
| B | 14 / 76 | 679 / 4864 (14%) | 896 | 7.3% | 181.7 | 15 / 383 |

| node | slots A | slots B | triggerings | TX buffers | payload kbit/s |
|---|---:|---:|---:|---:|---|
| VCU | 2 | 2 | 8 | 10 | 41.7 |
| ESC | 7 | 6 | 10 | 17 | 294.4 |
| EPS | 2 | 2 | 5 | 8 | 39.1 |
| GW | 1 | 1 | 6 | 8 | 43.0 |
| DMP | 3 | 1 | 5 | 6 | 52.8 |
| RDR | 6 | 0 | 9 | 9 | 55.4 |
| CAM | 4 | 0 | 8 | 8 | 54.8 |
| ARS | 0 | 2 | 4 | 4 | 19.0 |

## Static PDUs

Interval: longest time between two transmissions. Response: longest age of a value at complete reception (free-running producer: one interval plus fragment train plus frame; synchronised producer: lead time plus train plus frame).

| PDU | slot(s) | base/rep | period ms | interval ms | response ms | deadline ms | ok |
|---|---|---|---|---|---|---|---|
| ESC_WheelSpeeds | 2, 39, 76 | 0/1 | 2.50 | 2.48 | 2.51 | - | yes |
| ESC_VehicleDynamics | 6 | 0/1 | 5.00 | 5.00 | 0.23 | - | yes |
| ESC_BrakeStatus | 10 | 0/2 | 10.00 | 10.00 | 10.03 | - | yes |
| ESC_BrakePressure | 10 | 1/2 | 10.00 | 10.00 | 10.03 | - | yes |
| ESC_TorqueIntervention | 8 | 0/1 | 10.00 | 5.00 | 5.03 | 6.00 | yes |
| ESC_Status | 23 | 0/4 | 20.00 | 20.00 | 20.03 | - | yes |
| VCU_TorqueRequest | 1 | 0/1 | 5.00 | 5.00 | 0.23 | - | yes |
| VCU_AxleTorqueSplit | 12 | 0/2 | 10.00 | 10.00 | 10.03 | - | yes |
| VCU_VehicleState | 12 | 1/4 | 20.00 | 20.00 | 20.03 | - | yes |
| VCU_EnergyStatus | 12 | 3/8 | 40.00 | 40.00 | 40.03 | - | yes |
| VCU_DriveMode | 12 | 7/16 | 100.00 | 80.00 | 80.03 | - | yes |
| VCU_ThermalStatus | 12 | 0/32 | 200.00 | 160.00 | 160.03 | - | yes |
| VCU_Odometer | 12 | 15/64 | 1000.00 | 320.00 | 320.03 | - | yes |
| EPS_SteeringAngle | 3 | 0/1 | 5.00 | 5.00 | 5.03 | - | yes |
| EPS_RackForce | 11 | 0/2 | 10.00 | 10.00 | 10.03 | - | yes |
| EPS_Status | 11 | 1/4 | 20.00 | 20.00 | 20.03 | - | yes |
| EPS_HandsOnDetection | 11 | 1/4 | 20.00 | 20.00 | 0.23 | 15.00 | yes |
| EPS_MotorTemperature | 11 | 3/16 | 100.00 | 80.00 | 80.03 | - | yes |
| GW_VehicleSpeed | 4 | 0/2 | 10.00 | 10.00 | 10.03 | - | yes |
| GW_DriverInputs | 4 | 0/2 | 10.00 | 10.00 | 10.03 | - | yes |
| GW_IgnitionState | 4 | 3/16 | 100.00 | 80.00 | 80.03 | - | yes |
| GW_GlobalTime | 4 | 1/16 | 100.00 | 80.00 | 80.03 | - | yes |
| GW_DoorStatus | 4 | 5/32 | 200.00 | 160.00 | 160.03 | - | yes |
| GW_ClimateLoad | 4 | 1/64 | 500.00 | 320.00 | 320.03 | - | yes |
| DMP_DamperCurrents | 7 | 0/1 | 5.00 | 5.00 | 5.03 | - | yes |
| DMP_BodyAcceleration | 5 | 0/1 | 5.00 | 5.00 | 5.03 | - | yes |
| DMP_WheelTravel | 9 | 0/2 | 10.00 | 10.00 | 10.03 | - | yes |
| DMP_Status | 9 | 1/8 | 40.00 | 40.00 | 40.03 | - | yes |
| RDR_ObjectList | 13, 14, 15, 16, 17, 18 | 0/4 | 40.00 | 20.00 | 20.20 | - | yes |
| RDR_TargetSummary | 13 | 1/4 | 20.00 | 20.00 | 20.03 | - | yes |
| RDR_Status | 13 | 2/16 | 100.00 | 80.00 | 80.03 | - | yes |
| CAM_ObjectList | 19, 20, 21, 22 | 0/4 | 40.00 | 20.00 | 20.13 | - | yes |
| CAM_LaneGeometry | 19, 20 | 1/4 | 40.00 | 20.00 | 20.06 | - | yes |
| CAM_Status | 19 | 2/16 | 100.00 | 80.00 | 80.03 | - | yes |
| ARS_ActuatorTorque | 5 | 0/1 | 5.00 | 5.00 | 5.03 | - | yes |
| ARS_RollAngle | 7 | 0/2 | 10.00 | 10.00 | 10.03 | - | yes |
| ARS_Status | 7 | 1/8 | 40.00 | 40.00 | 40.03 | - | yes |

## Dynamic segment

Frame IDs follow deadline-monotonic priority. pLatestTx is the Constraint 36 limit for the longest frame of each sender. Displaced: cycles a frame can lose to lower IDs before it is sent.

| ID | PDU | ch | minislots | start minislot (best..worst) | pLatestTx | displaced | response ms | deadline ms | ok |
|---:|---|---|---:|---|---:|---:|---|---|---|
| 77 | ESC_AbsEvent | A | 5 | 1..1 | 369 | 0 | 5.02 | 10.00 | yes |
| 78 | CAM_ObjectEvent | A | 12 | 2..6 | 372 | 0 | 5.08 | 20.00 | yes |
| 80 | EPS_FaultEvent | A | 5 | 4..19 | 379 | 0 | 5.10 | 20.00 | yes |
| 81 | VCU_ModeChange | A | 5 | 5..24 | 379 | 0 | 5.13 | 25.00 | yes |
| 82 | GW_DiagRequest | A | 9 | 6..29 | 375 | 0 | 5.18 | 50.00 | yes |
| 83 | ESC_DiagResponse | A | 15 | 7..38 | 369 | 0 | 5.26 | 50.00 | yes |
| 84 | DMP_DiagResponse | A | 9 | 8..53 | 375 | 0 | 5.31 | 50.00 | yes |
| 85 | RDR_CalibrationData | A | 25 | 9..62 | 359 | 0 | 5.46 | 100.00 | yes |
| 77 | ESC_AbsEvent | B | 5 | 1..1 | 369 | 0 | 5.02 | 10.00 | yes |
| 79 | ARS_FaultEvent | B | 5 | 3..7 | 379 | 0 | 5.04 | 20.00 | yes |
| 80 | EPS_FaultEvent | B | 5 | 4..12 | 379 | 0 | 5.06 | 20.00 | yes |

![Dynamic headroom](img/dynamic_headroom.png)

## Bus comparison

![Load comparison](img/load_comparison.png)

| bus | worst-case load | payload / wire bits | payload kbit/s | note |
|---|---|---|---|---|
| CAN 500 kbit/s | 161.9% | 46% | 368.4 | 13 PDUs split into several frames |
| CAN FD 500k/2M | 52.1% | 53% | 368.4 | 2 PDUs split into several frames |
| CAN FD 500k/5M | 34.8% | 53% | 368.4 | 2 PDUs split into several frames |
| FlexRay 10M ch A | 14.6% | 29% | 418.6 | null frames in owned slots count as busy |
| FlexRay 10M ch B | 7.3% | 25% | 181.7 | null frames in owned slots count as busy |

## Validation by simulation

48 PDU/channel pairs replayed cycle by cycle; 0 exceeded their bound, 0 lost updates, 0 torn fragment trains. Closest to its bound: ESC_VehicleDynamics on A at 100.0%.

![Bound vs simulation](img/latency_validation.png)

## Static payload length

![Payload sweep](img/payload_sweep.png)

Best five candidates (shortest static segment, then least owned-slot time):

| payload B | gdStaticSlot MT | frames | slots owned | static slots | static segment us | owned-slot time us |
|---:|---:|---:|---:|---:|---:|---:|
| 16 | 34 | 44 | 25 | 76 | 2584.0 | 850.0 |
| 20 | 38 | 41 | 23 | 68 | 2584.0 | 874.0 |
| 18 | 36 | 44 | 25 | 72 | 2592.0 | 900.0 |
| 26 | 44 | 38 | 21 | 59 | 2596.0 | 924.0 |
| 22 | 40 | 40 | 22 | 65 | 2600.0 | 880.0 |

## Warnings

- VCU_Odometer: period 1000 ms is served every 320 ms (repetition 64), 3.1x the requested rate
- GW_ClimateLoad: period 500 ms is served every 320 ms (repetition 64), 1.6x the requested rate
