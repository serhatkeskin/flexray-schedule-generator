# FlexRay schedule generator and load analysis

`frsched` turns a communication matrix (K-Matrix) into a FlexRay schedule: it sizes the static
slot and the cycle, packs PDUs into frames, assigns static slots with cycle multiplexing over the
64-cycle matrix, numbers the dynamic frames and computes worst-case response times for both
segments. A cycle-level replay checks every bound, and the same message set is costed on
CAN and CAN FD for comparison.

Independent engineering project. The chassis cluster in `examples/` is fictional, no FlexRay
controller, vehicle K-Matrix or commercial network design tool was involved, and the timing
model is the configuration-level one described in [docs/model.md](docs/model.md).

## What it does

- **Cluster timing from the specification.** gdStaticSlot, aMinislotPerDynamicFrame, pLatestTx
  and the cycle composition follow FlexRay 2.1A Appendix B (Constraints 11-21 and 36,
  equations 9 and 13). Out-of-range or inconsistent parameters are rejected with the
  constraint they break; the tests reproduce the spec's Table B-12 extremes (4, 9, 397 and
  658 MT).
- **Repetition and packing.** Each static PDU gets the largest cycle repetition (1 to 64) that
  keeps its rate and, for a free-running producer, its deadline. PDUs of one sender with equal
  timing share a frame (first-fit decreasing). PDUs faster than the cycle get several evenly
  spaced slots, and PDUs larger than the static payload become fragment trains in consecutive
  slots of one base cycle.
- **Slot assignment.** A 64-bit cycle mask per slot and channel; frames are placed most
  frequent first, which never fragments the grid with power-of-two repetitions. v2.1 keeps one
  owner per slot and channel (null frames in its idle cycles); v3.0 allows slot multiplexing
  between nodes. Key slots for the sync nodes come first.
- **Design space.** Without a fixed gPayloadLengthStatic every even length is tried; the
  shortest static segment wins, then the least owned-slot time. Spare slots (default 20 %)
  are counted on owned slots.
- **Dynamic segment.** Deadline-monotonic frame IDs, minislot demand per frame and a response
  bound that accounts for displacement past pLatestTx by lower IDs.
- **Comparison.** Worst-case load and payload efficiency on CAN 2.0 (Davis et al. stuffing
  bound) and CAN FD (separate arbitration/data bit rates, DLC padding, CRC-17/21 fixed stuff
  bits), against the FlexRay channels.
- **Exports.** JSON, a CSV of frame triggerings, a C99 configuration header and a Markdown
  report with charts.

## Example: fictional chassis domain

8 ECUs (4 sync nodes), 37 static and 9 event-triggered PDUs, 10 Mbit/s, 5 ms cycle, v2.1.
`make schedule` produces [docs/example-report.md](docs/example-report.md); the main results:

| | |
|---|---|
| gPayloadLengthStatic | 16 bytes, gdStaticSlot 34 MT |
| static segment | 76 slots = 2.58 ms; 25 owned on channel A, 14 on B |
| dynamic segment | 383 minislots = 2.30 ms |
| requirements | all 46 PDUs meet rate and deadline |
| worst-case load | CAN 500 kbit/s 162 %, CAN FD 500k/2M 52 %, FlexRay channel A 15 % |
| validation | 48 PDU/channel pairs replayed, none above its bound |

![Static segment over 64 cycles](docs/img/schedule_matrix.png)

Rows are static slots, columns the 64 cycles. `ESC_WheelSpeeds` has a 2.5 ms period on a 5 ms
cycle, so it gets slots 2, 39 and 76: the wrap-around gap from slot 76 to slot 2 of the next
cycle is 2.48 ms. That spacing, not the slot count, sets the static segment length here, so
slots 24 to 38 and 40 to 75 are free for later PDUs. The radar object list (96 B) travels as a train of six
16 B fragments in slots 13 to 18.

![CAN, CAN FD and FlexRay load](docs/img/load_comparison.png)

The message set does not fit one 500 kbit/s CAN bus (13 PDUs need splitting into 8-byte frames).
FlexRay carries it at 15 % on channel A, but its payload efficiency is lower: under v2.1 an owned
slot sends a null frame in every cycle it has no data for.

![Payload length sweep](docs/img/payload_sweep.png)

Below 16 bytes the 16-byte wheel speed PDU would have to be fragmented inside the cycle, which
is not allowed. From 16 to about 50 bytes the static segment stays near 2.6 ms because the wheel
speed spacing dominates; the owned-slot time (what is on the wire every cycle) breaks the tie.

![Dynamic headroom](docs/img/dynamic_headroom.png)

Every static slot added takes minislots from the dynamic segment. Up to 128 static slots no
dynamic frame can be displaced; from 129 slots `RDR_CalibrationData` may lose cycles to lower
IDs, and at 135 slots (49 minislots) the lower IDs at their maximum event rates could displace
it in every cycle, so the analysis gives no bound. The bound is safe but grows
pessimistic close to saturation (75 ms bound, 10 ms seen), where the exact count of displaced
cycles is a bin-covering problem.

![Bound vs simulation](docs/img/latency_validation.png)

## Validation

- **Cycle replay** (`simulate.py`) uses only the layout and the frame triggerings. Static PDUs
  have non-queued buffers sampled at the action point; adversarial writes land just after a
  sample. Dynamic frames queue their releases and the replay walks the minislot counter.
  The replay counts lost updates and torn fragment trains as well as latency.
- **Wire check**: every frame of 64 cycles (data, null, sync and the densest dynamic segment)
  must stay inside its slot or segment and never overlap another.
- **125 tests, 97.6 % coverage**: spec table values, hand-computed CAN/CAN FD frames,
  Hypothesis property tests (collision rule, slot-count lower bound under v2.1 and v3.0, no
  cycle used twice), a 500 us cluster in which a dynamic frame really loses a cycle, and the
  generated C header compiled with `-Werror` and checked by `tests/c/check_schedule.c`, which
  must also reject an injected conflict.

Two defects were found this way. The replay showed that a fragmented PDU whose period equals
its repetition interval is torn in every cycle when the producer writes mid-train, so the train
length now shortens the allowed interval (the radar list runs every 20 ms instead of 40 ms). A
property test found the allocator opening a new slot for a frame that fit an unused base cycle
of a slot the node already owned.

## Usage

Python 3.11+ and [uv](https://docs.astral.sh/uv/); `make check` also needs a C compiler.

```sh
make setup                      # uv sync
make schedule                   # example cluster into out/chassis
make schedule CLUSTER=my.toml KMATRIX=my.csv OUT=out/my
make check                      # ruff, mypy --strict, pytest (coverage >= 95 %), C checker under ASan/UBSan
uv run frsched compare examples/chassis/cluster.toml examples/chassis/kmatrix.csv
```

`frsched schedule` exits with 1 when a requirement is missed or the replay exceeds a bound, and
with 2 on invalid input.

### Inputs

`cluster.toml` holds the global parameters (bit rate, macrotick, cycle, TSS length, action
point offsets, minislot, idle phase, symbol window, NIT, precision and propagation delay),
generator policy (`static_payload_bytes` and `static_slots` as a number or `"auto"`, spare
percentage, sync producer lead time) and one `[[node]]` per ECU with its channels and sync role.

`kmatrix.csv`, one PDU per row:

| column | meaning |
|---|---|
| `name`, `sender` | PDU and transmitting node |
| `bytes` | payload length |
| `period_ms` | period (static) or minimum inter-arrival time (dynamic) |
| `deadline_ms` | optional bound on the age of a value at reception |
| `segment` | `static` or `dynamic` |
| `channels` | `A`, `B` or `AB` |
| `producer` | `async` (free-running task) or `sync` (task synchronised to FlexRay time) |

## Layout

```
src/frsched/
  cluster.py     parameters, Appendix B constraints, cycle layout
  kmatrix.py     K-Matrix model and CSV loader       config.py   cluster TOML loader
  packing.py     repetition choice, PDU packing, fragment trains
  allocation.py  slot x cycle grid, key slots, sub-cycle spacing
  dynamic.py     frame IDs, minislots, pLatestTx, displacement bound
  schedule.py    payload sweep and the complete schedule
  simulate.py    cycle replay and wire check           explore.py  static-growth sweep
  canbus.py      CAN / CAN FD frame times               compare.py  cross-bus load
  metrics.py, report.py, plots.py, export.py, cli.py
tests/           pytest + Hypothesis, tests/c/check_schedule.c
```

## Limits

- One static frame length per cluster and one producer model per PDU; no signal-level packing,
  PDU update bits or end-to-end protection headers.
- Dynamic frames use one frame ID each and every cycle; dynamic slot multiplexing is not modelled.
- Propagation delay and precision enter only the slot and minislot sizing; the replay is
  nominal time without clock drift.
- The v3.0 null-frame rule for cycles of a shared slot that no node is configured for is not
  modelled: the load counts every cycle of a used slot as busy, an upper bound under any rule.
- The CAN figures are analytical worst cases; no SocketCAN measurement.

## References

- FlexRay Communications System Protocol Specification, Version 2.1 Revision A (2005),
  Appendix B; ISO 17458-2:2013 for the standardised version.
- T. Pop, P. Pop, P. Eles, Z. Peng, A. Andrei, "Timing analysis of the FlexRay communication
  protocol", Real-Time Systems 39 (2008).
- R. Davis, A. Burns, R. Bril, J. Lukkien, "Controller Area Network (CAN) schedulability
  analysis: refuted, revisited and revised", Real-Time Systems 35 (2007).
- ISO 11898-1:2015, CAN FD frame format.
