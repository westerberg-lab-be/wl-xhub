# The add-on board for the booth sensors — design on paper

**Status:** DRAFT, 2026-12-25. Nothing is drawn, ordered or measured. The board is drawn after the sensors' bench tests (section 9).

Marks: **DATA SHEET**; **ARITH**, calculated (`python3 tools/addon_board.py` prints it); **[call]**, this draft's choice; **UNVERIFIED**, not read at its source; **‡**, rests on the HCNR201's sheet, which a person must read first (section 7). No figure here is a measurement.

## Summary

- **Two ADS8332 converters** give 16 inputs on J601's one SPI, each converted 6,250 times a second. A command chooses which seven go out as channels 9 to 15, each with the identity of its source.
- **Only +5V_A and +3V3 are used;** the hub's ±12 V stay off the board. No one shorted sensor cable can pull down a rail of the hub.
- **Power:** 0.69 W. At a 2 W hub, a pack's 20.0 h become 14.9 h.
- **The clip near the animal is worked out twice** (section 7): A, from the hub; B, on its own battery behind an optocoupler. A qualified person judges; the owner chooses.
- **The hub's expansion header becomes a keyed one** before the hub is ordered (section 0).
- **Parts:** $145.11 with A, $193.44 with B, without the bare board, passives, rear panel, cables or sensors.

## 0. What the header gives

From `hardware/gen/sheet_panel.py`, `hardware/spice/gen_benches.py` and the design:

- **EXP_SCLK is not free today.** The firmware uses it as core 0's "busy" test output (XH-044), and holds EXP_CONVST low. The busy output must move first.
- **Pins 2 and 4 are GND; pin 10 (and soon 12) is AGND.** They meet only at the hub's star point, so the add-on must not connect them directly.
- **No spare line**: a converter that needs a "busy" or "data ready" pin does not fit.

**The hub's header changed before the hub is ordered** (on `main` since 2026-12-25, `79cb118`): J601 is a keyed 2 × 6 box header, pin 11 unconnected, pin 12 a second AGND on a track of its own. In the old layout a plug one column off put the add-on's AGND, and with it the clip's ground lead, on −12 V. **This board must never be plugged into an unkeyed J601.**

**On this board:** a 12-wire ribbon (its plugs must have the key, UNVERIFIED for the one listed) to an equal header (BHR-12-VUA). Two low-leakage diodes in opposite directions join AGND and GND. They carry nothing in use; if both AGND pins open, AGND rises at most about 1.25 V.

**Current per rail** (mA; the hub's present load is the greatest in `LOADS`):

| Rail | Regulator, rating | Hub now | Room | Add-on, typical / greatest | Cost at the pack |
|---|---|---|---|---|---|
| +3V3 | TPS7A2033, 300 | 129.5 | 141 | 25.5 / 27.3 | 5.9 mW per mA |
| +5V_A | TPS7A4901, 150 | 25.2 | 125 | 24.8 / 30.2 | 21.9 mW per mA |
| ±12V_A | — | 62.4 and 31.4 | not used | 0 | — |

Room is the lower of the rating and the heat limit (125 °C junction, 40 °C air [call]), less the hub's load. The cost uses the bench file's converter efficiencies, 0.75 and 0.85 (UNVERIFIED). The boost converter would carry at most 128 mA (ARITH) of about 200 mA (its sheet's front page; its curves were not read closely).

**A shorted cable** (greatest current, DATA SHEET or ARITH):

| Socket | Limited by | Shorted | Room |
|---|---|---|---|
| Lever force and breath pressure | one TPS22943 switch for both, from +5V_A | 80 mA, one or both | 125 |
| Chair cells | a TPS22943 before their regulator, from +3V3 | 80 mA | 141 |
| Chair motion | 470 Ω before its regulator, from +3V3 | 7 mA | 141 |
| Clip, version A | its resistors | 7 mA | 125 |
| Probe, trial | no supply on the socket | — | — |

With that short, +5V_A carries at most 135 mA of 150 and its regulator reaches about 116 °C (ARITH). The shared switch costs no accuracy; its price is that one shorted cable makes both sensors not measured.

**Battery** (ARITH, from the design's own "about 20 h" at 2 W, so 40 Wh; with version A): 0.69 W takes a 2 W hub from 20.0 to 14.9 h, and a 1.5 W hub from 26.7 to 18.2 h.

## 1. The converter

**Two TI ADS8332** (SBAS363E): 16 bits, successive approximation, eight inputs each, 0 to 4.096 V from a REF3440. They run from +5V_A, with their logic on +3V3. The logic supply must not come up before the analog one (sheet, p. 44), but +3V3 does: so a TPS3839K50 watches +5V_A and a TPS22943 passes +3V3 to the chips only above 4.38 V. The firmware drives no line to them before that.

- **Sampling.** EXP_CONVST's falling edge starts both, so the two chips sample together. The eight inputs of a chip are taken in turn, one a frame: each input every 160 µs, **6,250 times a second**.
- **Reading.** A conversion takes at most 2.0 µs, waking included. The chips are daisy-chained on one chip select: 48 clocks at 12.5 MHz, **3.84 µs**. The read starts 14 µs into the frame and ends at 17.84 µs. Read earlier, the chips would wake sooner and draw 6.6 mA each instead of 2.9. The next input still has about 5 µs to settle.
- **The chain.** One chip select sets both chips to chain mode, and pin 10 starts as an output on each. So 1 kΩ joins the first chip's output to the second's pin 10, and 10 kΩ holds the first's pin 10 at ground. That 1 kΩ with 22 pF also delays the data by some 10 ns: the second chip needs 8 ns of hold and the first may give only 3. The data still settles before the next edge, 80 ns on. Only the first word of a read selects a channel; the next one is "read data".
- **Identity.** Each result carries its own channel number (TAG bits); its place in the chain says which chip.
- **The link.** Sixteen channels make a 41-byte frame, 16.4 of 20 µs.

**Repeat, not oversample.** The newest value is repeated at 50 kS/s until the next. Converting one input faster would take the others' time, for nothing gained below 100 Hz.

**The filter.** Each input has a two-pole low-pass near Bessel form (63.4 kΩ 1 %, 4.7 and 3.3 nF C0G 5 %). The firmware then takes a running mean of eight conversions, renewed at every conversion. Content that could fold onto 0 to 100 Hz is down by at least 39 dB before the converter.

**Rates and delays for the sync box (all ARITH until measured):**

| Signal | New values a second | Analog filter's delay at 1, 10, 50 Hz (ms) | Spread from part values | The mean adds | Hand-over adds | One number to undo it |
|---|---|---|---|---|---|---|
| Pulse | 6,250 | 0.418, 0.418, 0.419 | ±0.03 ms | 0.56 ms | 0.04 ms | **1.02 ms ± 0.03** |
| Breath, probe | 6,250 | 0.618, 0.618, 0.618, and 0.11 for its amplifier | ±0.06 ms | 0.56 ms | 0.04 ms | **1.32 ms ± 0.06** |
| Chair force | 6,250 | as pulse, and 0.03 for its amplifier | ±0.03 ms | 0.56 ms | 0.04 ms | **1.05 ms ± 0.03** |
| Breath pressure, lever force, chair motion | 6,250 | as pulse | ±0.03 ms | 0.56 ms | 0.04 ms | **1.02 ms ± 0.03** |

The amplifiers' share comes from the INA188's typical bandwidth, 1.5 kHz at a gain of 1,000; its sheet gives no limits, so ±20 % of it is in the spread [call].

**Where the hand-over ends [call]:** at the tick that begins the carrying frame's period, before that frame's first bit. A value converted at tick n is read 14 to 17.84 µs later, filtered on core 1 during the next frame, and put by core 0 in the frame that answers tick n + 2: two frames, 40 µs, held fixed by the firmware even when the value is ready sooner. **Not in 1.02 or 1.32 ms:** the time from that tick to the frame's first bit (at most 20 µs [target], the runbook's step 2.10) and the frame's 16.4 µs on the wire. This needs EXP_CONVST to fall at the tick itself; the firmware is not written.

- **For the board, one number undoes it:** its delay changes by under 0.001 ms from 1 to 50 Hz. Measuring each unit once removes the spread.
- **State them apart:** 1.02 ms (pulse) and 1.32 ms (breath probe) are the board's. The sync box adds 0.21 ms (its figure), which already holds the 0.16 ms of the straight line it draws between values. Together 1.23 and 1.53 ms.
- On the link a value is 0 to 0.14 ms old, by its place in the eight-frame repeat; the frame counter tells which, so a reader can remove it.
- **With version B of the clip** the pulse has 1.05 ms ± 0.03, 1.26 with the box ‡.
- **For the sensors themselves it does not.** The clip's own delay changes with frequency (the sensors' session). The breath probe's 0.1 s lag, taken as first order, delays 89, 22 and 5 ms at 1, 10 and 50 Hz; the pressure sensor's (under 5 ms) 5.0, 4.8 and 3.2 ms. These add to the table.

**The firmware must** pulse EXP_CONVST each frame, read by DMA or the free PIO2, filter on core 1, and give core 0 seven finished words. Core 0's extra time (seven words, 14 more CRC bytes) must be measured against XH-044's margin.

**Left out:** ADS8588S (18 to 24 mA, needs a busy pin); ADS8688 (13 mA each, dearer); ADS131M08 (needs a clock and a data-ready line); ADS124S08 (4 kS/s for all inputs together).

## 2. More inputs than seven

| Converter input | Source |
|---|---|
| 1 | Lever force |
| 2, 3, 4 | Chair motion X, Y, Z |
| 5 | Pulse |
| 6 | Breath, probe |
| 7 | Breath, pressure |
| 8 to 11 | Chair's four force cells |
| 12, 13 | Trial inputs, 0 to 5 V (radar) |
| 14 | Supply currents of force and pressure, in one |
| 15 | Version A: the clip's current. Version B: its battery flag |
| 16 | Supply current of the four chair cells |

Inputs 1 to 13 have the filter of section 1; 14 to 16 are slow monitors with one resistor and capacitor.

**Setting [call]:** the command SOURCES (the next free opcode, 5) maps sources to channels 9 to 15, one 5-bit chunk each: nine chunks in all, 180 µs. The default is lever force, pulse, breath (probe), chair X, Y, Z, and the chair cells' sum. The pressure sensor or a trial input takes another's place.

**So that a wrong setting cannot pass one sensor for another:**

1. Each channel sends a **source number** and scale in the reserved slow words 45 to 63. "None" is not 0. A decoder names the channel from this word, never from its place.
2. **At a change** the hub sends `0x8000` on that channel from the change until its new source word has gone out at least once (each word comes every 1.28 ms). The sync box holds "not measured" until it has read that word, and draws no line across the change. If the frame with the word is lost, it waits for the next one [call].
3. The firmware checks TAG and chip against the map in every frame; a mismatch is not measured, reason 4.
4. Every sensor's plug differs (section 3).

**The command (agreed with the sync box's session, except where marked [call]):**

- **Only the sync box sends it.** The experiment software gives it the choice when a session opens; it is recorded with the session, and the box refuses a change during one.
- **After a hub restart** the hub is back on its default. The box sends the session's choice again as soon as the link is up. Until the source words match that choice, the box holds the channels at not measured [call].
- **Acknowledgment**, in slow word 13, whose two result bits are all taken: an unknown source, or one source on two channels, gives result 1, "bad check", as SLOW_BUS does for its mode 0 [call]. A hub older than v1.4 gives 2, "unknown opcode". A refusal changes nothing, and the source words show the map in force. A source with no sensor plugged in is accepted and reads not measured, reason 1.

**At the 12.5 MBd fallback** channels 9 to 15 are off. The frame has no room even for their `0x8000`, so slow words 26 to 28 flag them not measured with a new reason, 9, "not carried at this line rate" [call], and the box holds their outputs at not measured.

**The longer frame** (14 bytes more, 5.6 µs) takes the joystick's delay through the box from about 76 to 82 µs, against its target of 100 (the box's figures). All this makes link format v1.4, a minor version.

**Cost:** the second converter, $23.02 and 63 mW, and no switch's noise. Crosstalk inside the converter is 119 dB down at 1 kHz (DATA SHEET); on the board it must be measured. **Left out:** jumpers and a switch chip, because the hub cannot tell how they stand.

## 3. The front ends

| Sensor | Signal | Front end | Noise at the input (ARITH) | Range |
|---|---|---|---|---|
| Lever force, FX293X | 0.5 to 4.5 V for 0 to 111 N (25 lbf) | × 0.80, buffer | 0.3 mN in 100 Hz; link step 4.2 mN | 0 to 5.1 V |
| Pulse clip | 0.3 to about 3 V, resting near 1.6 V | section 7 | 7 or 8 µV in 50 Hz | section 7 |
| Breath pressure, SDP816 | 10 to 90 % of supply | × 0.80, buffer | below the sensor's own 0.5 mV | 0 to 5.1 V |
| Breath probe, IT-18 | about 41 µV/°C | INA188, gain 1,003, mid-supply | 106 nV in 20 Hz, 2.6 m°C | ±1.9 mV, about ±44 °C |
| Chair motion, ADXL354 (figures from a public copy of its sheet, not from its maker) | 0.4 V/g around 0.9 V | buffer × 2 | below the sensor's own | about ±2 g |
| Chair force, four 50 kg cells | 10.2 µV/N each at 2.5 V | INA188 each, gain 251 | 15 mN in 20 Hz, the sum | rated 490 N each; clips near 625 N |
| Trial inputs | 0 to 5 V | × 0.80, buffer | 7 µV in 50 Hz | 0 to 5.1 V |

The noise leaves out supplies, cable pick-up and the sensor. The bridges' amplifiers must still be simulated before drawing.

- **The chair's cells** each have an amplifier. The firmware adds them and sends one channel at 4 mV/N; its step, 38 mN, is larger than the noise. If one cell is dead the sum is not measured, reason 2, and a slow word names the cell.
- **A cut signal wire can't look like a force.** Each cell's plus wire has 10 MΩ to the 2.5 V supply and its minus wire 10 MΩ to AGND, at the socket; **nothing else joins the signal wires of two cells**. Cut either wire and the input goes to its own end, at least 1 V from the other, which drives the amplifier to its upper rail. The amplifier's input current, 2.5 nA at most, moves the 10 MΩ by only 25 mV.
- **Where a cell clips:** the bridges' low common mode ends the amplifier's range near 2.1 V (UNVERIFIED, from the sheet's graphs), 1.6 V above no load. At the earlier gain of 404 that was 388 N, below the cell's rating; at 251 it is 625 N (64 kg). The link's scale ends at 1,188 N for the sum.
- **Drift:** the INA188 drifts at most 0.2 µV/°C, 0.2 N per cell for 10 °C.
- **Protection:** at least 63 kΩ (10 kΩ for the probe, 1 kΩ for the cells) in series, low-leakage clamps (BAV199) and a transient suppressor at each socket. With the limited supplies this also covers hot-plugging. Each socket's shield goes only to its own return, by the hub's rule.
- **Cable:** up to 2 m [call], shielded; the IT-18 has its own 1.0 m lead, and the cells' 0.35 m leads end in a junction box on the chair.

**Sockets, none of which accepts another's plug:** clip, Hirose HR30 6-way (the lever's is the larger 12-way); force, M12 B-coded 5; pressure, M12 D-coded 4; motion, M12 A-coded 8; cells, 15-way D-sub; trial, M12 X-coded 8; probe, miniature type T. The clip's mating plug, HR30-6P-6P(31), showed no stock.

## 4. When a sensor is missing or broken

Limits are ARITH from data sheets; the readings marked † must be measured first (section 9).

| Sensor | Caught, and what it reads | Reason | Not caught |
|---|---|---|---|
| Lever force | Signal cut, unplugged, supply cut or shorted: 0 V. Shorted to supply: about 5 V. **Ground cut:** the output may sit near 4.4 V †, inside the band, but its current on input 14 is gone | 1 or 2 | A drift inside 0.3 to 4.9 V |
| Breath pressure | As lever force; the valid band is 10 to 90 % of the supply | 1 or 2 | Blocked, wet or slipped tube: reads as no breath |
| Pulse | Section 7 | 1 or 2 | Off the ear: mid-level and noise. Only a missing rhythm shows it |
| Chair motion | Output cut: 0 V. Supply off or ground cut: outputs off band †. Total not near 1 g at rest: swapped or shorted axes | 1, 2 or 8 | A small gain error |
| Chair cells | Signal wire cut: amplifier at a rail. Excitation wire cut: input 16 falls by 31 of 124 mV, and the cell that went to zero is the one | 2 | Signal wires shorted together: reads as no load; flagged only as "too light" against the empty chair (reason 8) |
| Breath probe | Cut or unplugged: 10 MΩ on the lead's side of the series resistors pulls the amplifier to a rail | 1 or 2 | Shorted lead: reads the short's temperature, a flat line |

**Input 14** reads the voltage across two small resistors in the return wires, 22 Ω for force and 4.7 Ω for pressure, added: about 66 mV and 18 to 26 mV before adding. The sizes differ so that the step tells which current is gone. The 66 mV shifts the force reading by a constant.

**The accelerometer proposal:** the total of 1 g at every start. The header has no spare line to switch the chip's self-test, so that is a bench tool only.

**The lever stays as decided by the owner.** Position keeps the hub's own input and "pressed"; force takes a place here. A swap is not better: a good force cell may rest at 0.30 V and reach 4.9 V, outside that input's window of 7 to 93 %, and would read as not measured.

## 5. The breath probe's amplifier

**INA188IDR** ($5.01, 8,673 in stock), the same part as for the chair's cells. **No cold junction:** a relative temperature is enough (settled), and the channel's scale word says so. **The socket's slow drift stays in range:** the range is ±44 °C between tip and socket, and with breath and socket both between 15 and 40 °C they differ by at most 25 °C. A socket that warms by 10 °C over hours moves the reading by 10 °C, far slower than a breath; the amplifier adds 0.05 °C.

**Left out:** AD8495, AD8497 and INA333 (no stock); INA826 ($6.65, 268 in stock): it saves 0.13 W, but drifts ten times more, is noisier here and costs more.

## 6. Bridges and radar

**Bridges:** 2.5 V from their own low-noise LP5907 on **+3V3**: 24.9 mA, 146 mW. At 5 V from +5V_A they would take 49.8 mA and 1,089 mW, and the hub's hours at 2 W would fall to 11.0. The noise, 15 mN, allows it.

**Radar:** its trial runs from a battery and regulator of its own (settled), with its amplifier at the radar; the board gives it two inputs.

## 7. The clip near the animal: two versions

Numbers only, no preference on safety: a qualified person judges it, and the owner chooses. A body is taken as 1 kΩ [call]. Both versions feed the clip 3.1 to 3.3 V, near its stated minimum of 3 V, to keep the voltage on its leads low. **The design forbids mains and any USB cable during a session;** the tables still show what one would do.

### Version A: from the hub, without isolation

- **Supply:** +5V_A, 2 × 150 Ω, a node held at 4.096 V by a shunt reference (LM4040) with two 5.1 V zeners in parallel as a second clamp, 2 × 100 Ω, the clip's supply lead. The clip's ground lead returns through 2 × 100 Ω.
- **Signal:** 2 × 39.2 kΩ at the socket, divided × 0.80, buffered.
- **Why no single bridge gets past the limits:** each limit is two resistors in line; no other net comes within 3 mm of the leads [call]; the socket's pins are supply, empty, signal, empty, ground, empty. The board's only capacitor here (1 µF) sits before the lead resistors, so its peak is no higher than the steady current.
- **What the hub sees:** input 15 reads the return resistors, 0.4 V at 2 mA. Supply or ground cut, or unplugged: 0 V. Supply shorted: 1.4 V. Signal cut: the level is 0 V. Signal at a rail †.
- **Shield:** to AGND at the socket, by the hub's rule.
- **Proposed, not in the parts list: a watch on the supply lead.** +5V_A lying on this lead shows nowhere for certain. A comparator with its own reference (TLV3012, on +3V3), fed from the lead through 2 × 130 kΩ over 100 kΩ, trips at 4.3 to 4.7 V; a healthy lead stays at or below 4.1 V, the faulty one is at 5.1 V. Through a diode it lifts input 15 to about 2.7 V, and the hub says "unplug the clip"; it cannot cut that lead itself. **About $3.40** with the diode, before its resistors. With the clip unplugged it also finds an open reference. A dead comparator is itself hidden: bench check.

### Version B: its own battery and a linear optocoupler

- **Animal's side:** three AA alkaline cells; at the holder a 100 mA fuse, a 6.2 V zener across the cells and a reverse-polarity FET; a regulator set to 3.3 V that stands 36 V (TPS7A4901); 2 × 24.9 Ω in each of the supply and ground leads. The signal goes through 2 × 39.2 kΩ to a buffer, then to a servo amplifier (one MCP6002 for both).
- **Wrong cells:** three lithium-ion cells of AA size give 12.6 V. The zener is meant to hold the side at 6.5 V or less until the fuse blows. **That is unproven:** the zener's voltage at the fuse's blowing current, and the time this takes, are not known, so up to 12.6 V must be assumed until the fuse is open. The regulator, which stands 36 V, still gives 3.3 V. The clip then reads not measured until the fuse is changed. Other common sizes have such twins too (UNVERIFIED), so the clamp does this, not the holder.
- **The optocoupler:** the servo drives the HCNR201's LED until the first photodiode carries 3 µA plus 12 µA for 3.3 V.
- **Hub's side:** the second photodiode, an MCP6002 with 240 kΩ and 100 pF: 0.72 V for a clip at 0 V, 3.60 V for 3.3 V. Then the same filter as version A. Nothing on the animal's side switches.
- **Accuracy ‡:** gain ±5 % from unit to unit, −65 ppm/°C, nonlinearity at most 0.07 % over temperature (UNVERIFIED). The servo corrects for the LED's aging; aging of the photodiodes' match is UNVERIFIED. None of this moves a pulse in time.
- **Delay ‡:** 0.036 ± 0.003 ms more, from resistors and capacitors, so one number still undoes it.
- **Battery ‡:** about 4.3 mA, 350 h from 1,500 mAh (both UNVERIFIED). Plugging the clip in closes the battery's circuit, so an unplugged clip uses none. Below 3.75 V a second small coupler raises a flag on input 15 ("change the cells"). Below 3.45 V a comparator switches the side off and **latches**, since cells recover without load; only pulling the clip's plug resets it. So a weak battery gives no reading, never a wrong one.
- **Changing cells:** a panel holder in the rear, open to the outside. The cells are not rechargeable and there is **no charging contact**, so nothing can be charged while worn. Unplug the clip before opening the holder.
- **What the hub sees:**

| At the converter | Means |
|---|---|
| 0.9 to 3.5 V | in use |
| About 0.72 V | the optocoupler works, but the clip's signal is 0: a lead cut, or its supply shorted |
| 0 V | battery empty, clip unplugged, or a dead optocoupler |
| Above 3.5 V | signal or ground lead at the supply †, or a worn LED at its limit |

- **Distance ‡:** the HCNR201 keeps 9.6 mm in air and 10 mm along its surface (UNVERIFIED). The board keeps 8 mm [call] with a slot under both couplers; so do the socket, the holder and their wires from the case and from every other socket. **No +5V_A copper comes within 10 mm of the barrier [call]:** only AGND and the second photodiode's node do. The hub-side amplifier's supply and the flag's 100 kΩ pull-up sit beyond that. The clip's socket is plastic, rated 100 V AC. What the use demands is for the qualified person.
- **Shield:** to the animal side's ground only, never to AGND or the case.

### Single faults

Steady mA through 1 kΩ; "hub ground" means a second path from the animal to the hub's ground: the strap, or the electrodes' ground if it is tied to that. **Without such a path the last column is 0.**

| Version A | Volts on the lead | Between the leads | To hub ground |
|---|---|---|---|
| No fault | 4.1 | 2.9 | 3.4 |
| Shunt reference open | 5.1 | 3.0 | 3.4 |
| One feed, lead or return resistor shorted | 4.1 | 3.2 | 3.6 |
| Whole feed bridged | 5.1 | 3.6 | 4.2 |
| Both lead or both return resistors bridged | 4.1 | 3.4 | 3.9 |
| Any other part of the chain open or shorted | ≤ 4.1 | ≤ 2.9 | ≤ 3.4 |
| +5V_A at 13.95 or 12.05 V (its regulator fails, or +12 V touches it) | 4.1; 5.6 if the reference burns open | 2.9; 4.0 | 3.4; 4.7 |
| **+5V_A onto a lead at the socket**, past everything | **5.1** | **4.2** | **5.1** |
| +3V3 onto a lead at the socket | 3.3 | 2.7 | 3.3 |
| Signal amplifier's input at +5V_A, or at 13.95 V | 5.1; 14.0 | 0.06; 0.18 | 0.06; 0.18 |
| AGND lost at J601 (the diodes carry it) | ground lead ≤ 1.25 | 2.9 | 3.4; ground lead 1.0 |
| ±12 V on a lead; wrong seat; wrong plug | not on the board; keyed out; does not fit | — | — |
| Healthy USB supply or charger connected | — | as no fault | its whole leakage, not limited here |
| **That supply's insulation fails:** 230 V on the hub's ground | 230 | — | **230 mA** (325 peak) through a touched shield, which has no resistor; 190 mA (271 peak) through the clip's ground lead |

| Version B | Volts on the lead | Between the leads | To hub ground |
|---|---|---|---|
| No fault | 3.3 | 3.0 | 0 |
| One or both lead resistors shorted | 3.3 | 3.1 | 0 |
| Regulator fails through, new cells | 5.0 | 4.5 | 0 |
| **Battery onto a lead at the socket** | **5.0** | **4.7** | 0 |
| Any resistor, LED or photodiode open | ≤ 3.3 | ≤ 3.0 | 0 |
| Wrong cells (12.6 V) | 3.3 | 3.0 | 0 |
| **Barrier shorted, to +5V_A** | **8.4** to hub ground | 3.0 | **8.0** |
| Barrier shorted, to AGND | 3.3 | 3.0 | 3.1 |
| Barrier shorted, to the hub's amplifier | 3.3 | 3.0 | 0.02 |
| Any fault of the hub's rails, seat or ground | 3.3 | 3.0 | 0 |
| Healthy USB supply or charger connected | 3.3 | 3.0 | under 0.001 ‡ |
| That supply's insulation fails: 230 V, 50 Hz | 230 across the barrier | 3.0 | 0.0015 (1.5 µA) ‡ |

**The 1.5 µA** is 0.09 µA through the two couplers (1.2 pF ‡) and 1.4 µA through 20 pF of stray capacitance [call]: about 5 pF from the battery, holder and copper, 10 pF from the clip's lead beside the other leads, 5 pF from the animal and chair to the hub's other leads. It must be measured in place.

**Peaks:** the clip's own 2.2 µF, on its little board, can give its full supply voltage across 1 kΩ for about 2 ms: 4.1 mA in version A without a fault and 5.6 mA at worst; 3.3 and 5.0 mA in version B. No circuit in the hub can limit that. Other peaks equal the steady values.

**The converter version (MEJ2S0505SC and AMC1311, $20.09) is left out:** it switches at 45 kHz through 4 pF, 5.7 µA for each 5 V of its swing, near electrodes. Its sheet asks for a 10 % load: 53 mA, 1.17 W, leaving 10.4 h. Its barrier passes 0.40 µA at 230 V, 50 Hz, before stray. Its figures are UNVERIFIED. It would need no battery of its own.

### Hidden first faults, and what a second one then gives

"Hidden" means that nothing shows it in use. Steady mA; the clip's own capacitor gives the peak of the voltage between the leads as before.

| Hidden first | Then | Volts | Between the leads | To hub ground | How to find the first |
|---|---|---|---|---|---|
| **A: +5V_A onto the clip's supply lead** | +5V_A's regulator fails | **14.0** | **11.6** | **14.0** | Nothing today; the watch proposed under version A. Staff: above 4.2 V on the socket's supply pin, clip unplugged |
| A: reference open | +5V_A's regulator fails | 5.6 | 4.0 | 4.7 | Hub: input 15 rises, if the bench finds the step clear †. Staff: node above 4.2 V on a meter |
| A: one zener open | the same, and the reference burns open | 5.6 | 4.0 | 4.7 | Bench check: 30 mA into a test point, reference lifted by a jumper |
| A: both zeners open | the same | 14.0 | 8.2 | 9.3 | The same check; this is why there are two |
| A: a lead or return resistor shorted | +5V_A onto a lead, or its regulator fails | 5.6 | 4.6 | 5.1 | Ohmmeter from socket pin to test point |
| A: ground diodes open, or J601's pin 10 or 12 open | the other AGND pin opens | 1.25; to 5.1 on the ground lead if the diodes were open too (a third fault) | 2.9 | 1.0; 4.2 | Ohmmeter on each pin and diode, plug pulled. With both pins gone the supply watcher stops the board |
| **B: barrier shorted to +5V_A** | +5V_A's regulator fails | **17.2** | 3.0 | **16.4** | Below |
| B: barrier shorted to +5V_A | battery onto a lead | 10.0 | 4.7 | 10.0 | Below |
| B: barrier shorted to AGND | battery onto a lead | 5.0 | 4.7 | 5.0 | Below |
| **B: barrier shorted to AGND** | **230 V on the hub's ground** | 230 | 3.0 | **230** by a touched shield; 219 by the ground lead | Below |
| B: regulator failed through | wrong cells | 6.5; up to 12.6 until the fuse is open | 5.9; 11.5 | 0 | Meter at the socket: 3.3 V |
| B: battery onto the clip's supply lead | wrong cells | 6.5; up to 12.6 until the fuse is open | 6.2; 12.0 | 0 | The same |
| B: zener open or fuse bridged | wrong cells | 3.3 | 3.0 | 0 | Bench check of both |

**B's barrier:** at each change of cells, with the clip and hub off, an ohmmeter from the clip socket's ground pin to AGND, and to +5V_A. It finds **hard shorts only**. A weakened barrier needs an insulation tester at a voltage the qualified person sets.

### To choose from

**What these figures are:** calculated, not measured, for a body of 1,000 Ω. First the worst single fault, then a fault that nobody notices plus a second one.

**Rows marked ‡ rest wholly or partly on the HCNR201's data sheet, to be read by a person first:** version B's insulation, its spacing, its servo (accuracy), its battery hours and its delay. The maker's public page: <https://docs.broadcom.com/doc/HCNR200-HCNR201-High-Linearity-Analog-Optocouplers-DS>. Until then those figures are UNVERIFIED.

| | A: from the hub | B: own battery, optocoupler |
|---|---|---|
| **"To hub ground"** in the rows below | 0 unless the animal also touches a second path: the grounding strap, the electrodes' ground if tied to the hub, another sensor's shield, or the breath probe's bare tip | The same, and the barrier must also have failed |
| Worst single fault, on battery ‡ | 5.1 V (5.6 V if a failed regulator also burns the reference open); 4.2 mA between leads, 5.1 mA to hub ground; peak 5.6 mA | Barrier intact: 5.0 V, 4.7 mA between leads, peak 5.0 mA, none to hub ground. Barrier shorted to +5V_A: 8.4 V, 8.0 mA to hub ground |
| Hidden first fault, then a second, on battery ‡ | 14.0 V; 11.6 mA between leads, 14.0 mA to hub ground. With the proposed watch ($3.40) that first fault shows, and the next worst is 5.6 V, 4.6 and 5.1 mA (14.0 V, 8.2 and 9.3 mA only if both zeners and the reference have failed too) | 17.2 V; 16.4 mA to hub ground; 6.2 mA between leads, up to 12.0 until the fuse is open |
| Mains on the hub's ground, to hub ground ‡ | 230,000 µA through a touched shield, the larger; 190,000 µA through the clip's ground lead | 1.5 µA; 230,000 µA through a touched shield if the barrier was already shorted |
| Noise at the clip's output, 50 Hz | 6.8 µV | 8.1 µV |
| Delay at the board; with the box (B ‡) | 1.02 ± 0.03 ms; 1.23 | 1.05 ± 0.03 ms; 1.26 |
| Parts for the clip's circuit | $1.12 | $49.45, of which $28.07 the holder |
| Hub's hours at 2 W | 14.9 | 15.3 |
| Clip's own battery (B ‡) | none | about 350 h, 40 days of 8 h |
| Each day | Check that no USB cable or charger is on the hub | The same check, for the other sensors; look at the battery flag; unplug the clip after use. About once a month: new alkaline cells and the ohmmeter check |
| **Cannot cover** | Mains or any other voltage that reaches the hub's ground, by a path listed here or not | A barrier that shorts or weakens between checks. Faults on the animal's side |

**Neither covers** the current between the clip's own leads if both touch the animal, the clip's peak, its heat, or **the other sensors**: the breath probe near the nostril, the lever and the chair stay joined to the hub. If the probe's bare tip touches the animal, it is itself the second path (through 10 kΩ or more to a supply, 0.5 mA at 5 V, but its shield and ground are to be checked), also in version B.

## 8. Place, heat and cables

- **Place [call]:** a board of about 200 × 40 mm stands behind the hub's board, in the 38 mm between it and the rear panel. The fit, with sockets reaching inward and the status light and USB cover there, must be checked in a drawing.
- **Cables:** seven sockets through the **rear** panel, as the front is full. The rear is stock 2 mm aluminum; it becomes a circuit-board panel like the front, with copper-free rings, so no shield touches the case. The one bond stays at H301.
- **Order:** clip and probe at one end, away from the USB cover and J601's clocks. Version B adds the battery holder.
- **Heat:** 0.69 W in a closed case. The hub's +3V3 regulator reaches about 89 °C at full load (ARITH), under its 125 °C.

## 9. What the bench tests must answer first

The sensors' plan (tests A to H) covers signals and noise, but no broken wires. **To add**, items 1 and 2 first:

1. **Clip, at 3.1 V and 3.3 V**, not only at 5 V: is its light and signal enough? Its current worn, idle and in the dark; current and output with each wire cut, each pair shorted, and unplugged; its highest and lowest healthy output; how long a knock holds it at a limit; how its output falls after power goes.
2. **Accelerometer:** all three outputs with each wire cut, each pair shorted, supply off, and ground cut; the total at rest over a day.
3. **Force and pressure:** zero and full scale of the force cell, unit by unit, against 0.3 and 4.9 V; for both, the output and current with the **ground wire cut**, and whether input 14's step stays clear over units.
4. **Chair cells:** each cell's load from the empty chair, which sets "too light"; the weight of chair and animal; the noise at **2.5 V**, not only at 5 V.
5. **Probe and pressure:** the probe's plug, resistance and swing in front of a nostril; the pressure with a blocked and a wet tube.
6. **Hub:** core 0's time with 16 channels (XH-044); rail noise with 25 mA on +3V3 and 25 mA on +5V_A; the real pack hours.

## 10. Parts (DigiKey, one piece, read 2026-12-25)

The two after `MPJ-T-F` are version A's; the last ten are version B's.

| Part | Qty | Each, $ | In stock |
|---|---|---|---|
| `ADS8332IPW` | 2 | 23.02 | 321 |
| `INA188IDR` | 5 | 5.01 | 8,673 |
| `MCP6004-I/ST` | 4 | 0.53 | 2,131 |
| `REF3440TIDBVR` | 1 | 4.32 | 3,862 |
| `TPS22943DCKR` | 3 | 1.41 | 18,255 |
| `TPS3839K50DBZR` | 1 | 0.53 | 1,829 |
| `LP5907MFX-2.5/NOPB` | 1 | 0.89 | 13,955 |
| `LP5907MFX-3.0/NOPB` | 1 | 0.74 | 13,899 |
| `BAV199LT1G` | 18 | 0.16 | 422,504 |
| `PESD2CANFD24V-TR` | 10 | 0.44 | 43,227 |
| `BHR-12-VUA` | 1 | 0.61 | 4,442 |
| `FCS-12-SG` | 2 | 0.43 | 10,266 |
| `HR30-6R-6S(71)` | 1 | 11.76 | 1,508 |
| `54-00348` | 1 | 5.51 | 439 |
| `54-00374` | 1 | 5.30 | 460 |
| `MSAS-08PFFR-SF7003` | 1 | 9.49 | 930 |
| `171-015-203L001` | 1 | 2.29 | 3,011 |
| `54-00396` | 1 | 11.26 | 1,801 |
| `MPJ-T-F` | 1 | 5.71 | 2,970 |
| `LM4040B41IDBZR` | 1 | 0.84 | 29,583 |
| `BZT52C5V1-TP` | 2 | 0.14 | 48,611 |
| `HCNR201-500E` | 1 | 6.59 | 2,439 |
| `MCP6002-I/SN` | 2 | 0.42 | 32,742 |
| `TPS7A4901DGNR` | 1 | 3.68 | 9,458 |
| `1SMA5920BT3G` | 1 | 0.56 | 35,858 |
| `F0603G0R10FNTR` | 1 | 1.08 | 76,594 |
| `TLV3012AIDBVR` | 2 | 3.24 | 15,602 |
| `VO617A-3X007T` | 1 | 0.42 | 8,002 |
| `BSS84-7-F` | 1 | 0.26 | 258,849 |
| `BX0013/1` | 1 | 28.07 | 120 |
| `LR6XWA/BXU` | 3 | 0.49 | 895,891 |

**Common $143.99; A adds $1.12, total $145.11; B adds $49.45, total $193.44.** UNVERIFIED: every figure of the HCNR201, MEJ2S0505SC, suppressor, BAV199, zeners, fuse, VO617A, BSS84, holder and connectors. Not priced: bare board, passives, rear panel, mating plugs, cables, assembly.

## 11. Open questions

**For the owner**

1. **The clip:** A or B, after a qualified person has read section 7.
2. **Hours:** is about 14.9 h on a pack, instead of 20, enough?
3. **The rear panel:** may it become a circuit board with seven sockets?

**For the sensors' session:** does the clip give enough signal at 3.1 V? Settled: relative breath temperature, one summed chair force with a dead cell flagged, nothing above 100 Hz, the radar on its own battery.

**Not checked:** the ADXL354's figures were read from an older public copy of its data sheet, not from its maker; the type T slope and the IT-18's plug are UNVERIFIED; no circuit was simulated; the battery's capacity and the clip's current at 3 V are assumed.
