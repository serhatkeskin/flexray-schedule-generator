# Timing model

Equation and constraint numbers refer to the FlexRay Protocol Specification v2.1 Rev. A,
Appendix B. Units: gdBit (bit time), MT (macrotick), µs.

## Frames and slots

A frame with `w` two-byte payload words is, by equation [9],

    aFrameLength = gdTSSTransmitter + cdFSS + 80 + 20 w + cdFES      [gdBit]

with cdFSS = 1, cdFES = 2, 80 bits for the 5 header and 3 CRC bytes (8 bits plus the 2-bit byte
start sequence each) and 20 bits per payload word. Odd byte counts are padded to whole words.

The static slot (Constraint 15) adds the channel idle delimiter (11 bits), clock deviation
(gdBitMax = gdBit (1 + 0.0015)), propagation delay and two action point offsets:

    gdStaticSlot = 2 gdActionPointOffset
                 + ceil(((aFrameLengthStatic + 11) gdBitMax + dMinProp + dMaxProp)
                        / (gdMacrotick (1 - 0.0015)))

The tests check the Table B-12 extremes: 4 and 397 MT at 10 Mbit/s, 9 and 658 MT at 2.5 Mbit/s.

Lower bounds that `Cluster.validate()` enforces:

| parameter | constraint |
|---|---|
| gdActionPointOffset | 11: >= ceil((gAssumedPrecision - dMinProp) / (gdMacrotick (1 - 0.0015))) |
| gdMinislotActionPointOffset | 13: same expression |
| gdMinislot | 14: >= gdMinislotActionPointOffset + ceil((dMaxProp + gAssumedPrecision) / (gdMacrotick (1 - 0.0015))) |
| gdDynamicSlotIdlePhase | 20 |
| gdTSSTransmitter | 3-5, 4-8, 6-15 gdBit at 2.5, 5, 10 Mbit/s |

Ranges: gdMacrotick 1-6 µs (2-6 at 2.5 Mbit/s), gdCycle <= 16 ms, gMacroPerCycle 10-16000,
gNumberOfStaticSlots 2-1023, gdStaticSlot <= 661 MT, gdNIT 2-805 MT, gNumberOfMinislots <= 7986,
2-15 sync nodes (three recommended, section 8.8), each connected to every channel.

## Cycle layout

Constraint 18 fixes the cycle:

    gMacroPerCycle = gNumberOfStaticSlots gdStaticSlot + adActionPointDifference
                   + gNumberOfMinislots gdMinislot + gdSymbolWindow + gdNIT

adActionPointDifference = gdActionPointOffset - gdMinislotActionPointOffset when positive and a
dynamic segment exists. The generator gives the dynamic segment every whole minislot that fits
and adds the remainder to the configured minimum NIT (Constraint 21 then holds as an integer).

## Dynamic frames

Equation [13] gives the minislots one dynamic slot with a frame consumes:

    aMinislotPerDynamicFrame = 1 + ceil((aFrameLengthDynamic + 1) gdBitMax
                                        / (gdMacrotick (1 - 0.0015) gdMinislot))
                                 + gdDynamicSlotIdlePhase

and Constraint 36 the latest minislot a node may start in, from its longest dynamic frame:

    pLatestTx <= floor(gNumberOfMinislots
                       - (aFrameLengthDynamic + 1) gdBitMax / (gdMacrotick (1 - 0.0015) gdMinislot)
                       - gdDynamicSlotIdlePhase)

The generator uses the largest permitted value.

## Static requirements

A static PDU with period P, optional deadline D and a fragment train of length t (first to last
fragment, 0 when not fragmented) may go at most G between two transmissions:

    free-running producer:   G = min(P - t, D - C - t)          (C = frame duration)
    synchronised producer:   G = P, and lead + t + C <= D must hold

The free-running producer can write just after a sample and wait a whole interval, so its age at
reception is G + t + C. The train term also keeps a new write from landing between the first
and last fragment of the cycle that carries the previous value (a torn value).

If G >= gdCycle the repetition is the largest r in {1, 2, ..., 64} with r gdCycle <= G. A PDU with
G < gdCycle needs k slots per cycle. With slot length L the action points of slots p < q are
(q - p) L apart and the wrap gap is gdCycle - (p_k - p_1) L, so the slots must span
S = ceil((gdCycle - G) / L) slot positions in steps of at most s = floor(G / L), which needs
k = 1 + ceil(S / s) slots. The allocator picks the first start that admits k free slots and
spaces them evenly over the shortest span.

## Slot assignment

A triggering (r, b) occupies cycles {b, b + r, ...}. Two triggerings in one slot and channel
collide iff b1 mod min(r1, r2) = b2 mod min(r1, r2). Placing frames in order of increasing r
(most frequent first) into the fullest compatible slot never strands capacity: a slot that is
not full always holds a whole free residue class for any r at least as large as everything in
it. With no ownership restriction (v3.0, one channel) the number of slots therefore equals the
lower bound ceil(sum 1/r); under v2.1 the bound holds per node. Both are Hypothesis tests.

v2.1 section 9.3.2.1.1: in the static segment a node sends a frame or a null frame in every slot
it owns, and "slot multiplexing is not allowed in the static segment". So under v2.1 an owned
slot is busy in all 64 cycles. v3.0 allows different nodes in one slot in disjoint cycles. The tool does not model which
node, if any, sends a null frame in a cycle none of them is configured for; the load counts
every cycle of a used slot as busy, which bounds the true figure from above. Key slots carry a sync frame
every cycle and are never shared.

## Dynamic response time

Dynamic frame IDs follow the static slots in deadline-monotonic order. On one channel, for frame
k sent by node n:

    pos_min = 1 + ID_k - first dynamic ID        (minislot counter if no lower ID sends)
    w_j     = aMinislotPerDynamicFrame(j) - 1    (extra minislots a lower ID j costs)
    D       = pLatestTx(n) - pos_min             (extra minislots k tolerates)

A cycle is lost only when the lower IDs that send in it cost at least D + 1 extra minislots. ID j
sends at most once per cycle and, with minimum inter-arrival T_j and response bound R_j as
carry-in, at most n_j(m) = min(m, ceil(((m + 1) gdCycle + R_j) / T_j)) times in the cycles that
displace k m times. So m displacements need

    E(m) = sum_j w_j n_j(m) >= m (D + 1)

and the bound takes the largest such m. E grows at most linearly with slope a = sum w_j gdCycle/T_j,
so the search ends at m = floor(b / (D + 1 - a)) with b = sum w_j ((gdCycle + R_j)/T_j + 1); if
a >= D + 1 there is no bound. The exact maximum is a bin-covering problem (Pop et al., 2008);
this relaxation is safe and loosens near saturation. Then

    R_k = (m + 1) gdCycle + (pos_max - pos_min) gdMinislot + C_k,
    pos_max = min(pLatestTx(n), pos_min + sum_j w_j).

A release just after k's earliest decision point waits one cycle, then m displaced cycles, then
starts at most at pos_max.

## CAN and CAN FD

Classic CAN, worst-case stuffing, interframe space included (Davis et al., 2007):

    11-bit ID: 8n + 47 + floor((34 + 8n - 1) / 4)
    29-bit ID: 8n + 67 + floor((54 + 8n - 1) / 4)

CAN FD with an 11-bit ID: 17 arbitration bits (SOF to BRS) at the nominal rate; ESI, DLC, data
(padded to the next DLC size), stuff count (4 bits), CRC-17 or CRC-21 and 6 or 7 fixed stuff
bits at the data rate; CRC delimiter, ACK, EOF and IFS (13 bits) at the nominal rate. Dynamic
stuff bits are bounded by floor((L - 1) / 4) over the L bits from SOF to the end of the data,
of which at most floor((17 - 1) / 4) fall in the slow arbitration phase. PDUs longer than 8 or
64 bytes are split into separate frames without transport-protocol overhead.

## Replay semantics

- Static: one non-queued buffer per PDU, sampled at the action point of each configured slot;
  a sample takes the latest write strictly before it. A write overwritten before any sample is
  a lost update; a write followed by another between the first and last fragment of its
  delivering cycle is a torn value.
- Dynamic: releases queue (FIFO). At the minislot action point of its dynamic slot a pending
  frame starts if the counter is at most pLatestTx of its sender; the counter then advances by
  aMinislotPerDynamicFrame, otherwise by one.
- Modes: `adversarial` writes just after a sample (static) or releases every event source at its
  maximum rate from time zero (dynamic); `random` uses random phases and exponential gaps above
  the minimum inter-arrival time.
