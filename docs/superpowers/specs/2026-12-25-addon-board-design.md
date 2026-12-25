# The add-on board for the booth sensors — design on paper

**Status:** DRAFT, 2026-12-25. Nothing is drawn, ordered or measured. The board is drawn after the sensors' bench tests (section 10).

Marks: **DATA SHEET**; **ARITH**, calculated (`python3 tools/addon_board.py` prints it); **[call]**, this draft's choice; **UNVERIFIED**, not read at its source. No figure here is a measurement.

## Summary

- **Two ADS8332 converters** give 16 inputs on J601's one SPI and one chip select. Every input is converted 6,250 times a second; no signal gives up its place for that.
- **All 16 are always converted.** A hub command chooses which seven go out as channels 9 to 15, and each channel carries the identity of its source. There is no switch and no jumper.
- **Power:** 0.58 W typical. At a 2 W hub, a pack's 20.0 h become 15.5 h. The chair's bridges run at 2.5 V and 25 mA, not 5 V and 50 mA.
- **The radar is not fed from the hub**: its trial uses a battery of its own.
- **The clip** has its own current-limited supply. Section 7 gives the fault currents with and without isolation, for a qualified person to judge and the owner to decide.
- **Parts:** $154.65 for one board's active parts and connectors, without the bare board, small passives, rear panel, cables or sensors.

## 0. What the header gives

Read in `hardware/gen/sheet_panel.py`, `hardware/spice/gen_benches.py` and the design. Four points shape the board:

- **EXP_SCLK is not free today.** The firmware uses it as core 0's "busy" test output (XH-044), and holds EXP_CONVST low. The busy output must move first; GPIO16 is spare but not on the header.
- **Pins 2 and 4 are GND; pin 10 is AGND.** They meet only at the hub's star point, so the add-on must not join them. SPI returns by GND, sensors by AGND.
- **+5V0 is not on the header**, and all analog rails come from the same boost converter.
- **No spare line**: a converter that needs a "busy" or "data ready" pin does not fit.

**Current per rail** (mA; the hub's present load is the greatest in `LOADS`):

| Rail | Regulator, rating | Hub now | Room | Add-on, typical / greatest | Cost at the pack |
|---|---|---|---|---|---|
| +3V3 | TPS7A2033, 300 | 129.5 | 141 | 25.5 / 27.3 | 5.9 mW per mA |
| +5V_A | TPS7A4901, 150 | 25.2 | 125 | 8.8 / 11.3 | 21.9 mW per mA |
| +12V_A | TPS7A4901, 150 | 62.4, lever cable shorted | 88 | 11.0 / 13.7 | 21.9 mW per mA |
| −12V_A | TPS7A3001, 200 | 31.4 | 169 by rating | 0 | as +12V_A |

Room is the lower of the rating and the heat limit (125 °C junction, 40 °C air [call], data-sheet thermal resistance), less the hub's load. On +3V3 heat decides. The cost uses the bench file's converter efficiencies, 0.75 and 0.85 (UNVERIFIED). The boost converter behind them would carry about 123 mA at the greatest (ARITH); its data sheet's front page speaks of about 200 mA, and its curves were not read closely.

**Battery** (ARITH, from the design's own "about 20 h" at 2 W, so 40 Wh):

| | Added | At 1.5 W | At 2.0 W |
|---|---|---|---|
| Hub alone | — | 26.7 h | 20.0 h |
| With the add-on | 0.58 W | 19.2 h | 15.5 h |
| With the radar on the hub too (not chosen) | 1.02 W | 15.9 h | 13.2 h |

The greatest load is 0.71 W.

## 1. The converter

**Two TI ADS8332** (SBAS363E): 16 bits, successive approximation, eight inputs each, 0 to 4.096 V from a REF3440. They run from +5V_A, with their logic on +3V3.

- **Sampling.** EXP_CONVST's falling edge starts both, so the two chips sample together. The eight inputs of a chip are taken in turn, one a frame: each input every 160 µs, **6,250 times a second**.
- **Reading.** A conversion takes at most 2.0 µs, waking included. The chips are daisy-chained on one chip select: 48 clocks at 12.5 MHz, **3.84 µs**. The read starts 14 µs into the frame and ends at 17.84 µs. It is late because the read's channel command wakes the chips: read early, they would draw 6.6 mA each instead of about 2.9 mA. The next input still has about 5 µs to settle.
- **Identity.** Each result carries its own channel number (TAG bits), and its place in the chain says which chip.
- **The link.** Sixteen channels make a 41-byte frame, 16.4 of 20 µs. At the fallback of 12.5 MBd this does not fit, so channels 9 to 15 are then off.

**Repeat, not oversample.** Each input is filtered, digitally averaged, and the newest value repeated at 50 kS/s until the next. Converting one input at 50 kS/s would take the other seven's time, for nothing gained below 100 Hz.

**The filter.** Each input has a two-pole low-pass near Bessel form (63.4 kΩ 1 %, 4.7 and 3.3 nF C0G 5 %). The firmware then takes a running mean of eight conversions, renewed at every conversion. Content that could fold onto 0 to 100 Hz is down by at least 39 dB before the converter.

**Rates and delays for the sync box (all ARITH until measured):**

| Signal | New values a second | Analog filter's delay at 1, 10, 50 Hz (ms) | Spread from part values | The mean adds | Hand-over adds | One number to undo it |
|---|---|---|---|---|---|---|
| Pulse | 6,250 | 0.418, 0.418, 0.419 | ±0.03 ms | 0.56 ms | 0.04 ms | **1.02 ms ± 0.03** |
| Breath, probe | 6,250 | 0.618, 0.618, 0.618 | ±0.04 ms | 0.56 ms | 0.04 ms | **1.22 ms ± 0.04** |
| Breath, pressure | 6,250 | as pulse | ±0.03 ms | 0.56 ms | 0.04 ms | **1.02 ms ± 0.03** |
| Force, chair | 6,250 | as pulse | ±0.03 ms | 0.56 ms | 0.04 ms | **1.02 ms ± 0.03** |

- **Yes, for the board:** its delay changes by under 0.001 ms from 1 to 50 Hz, so one number undoes it. Measuring each unit once removes the spread.
- **Repeating adds 0 to 0.14 ms**, by how old the value is. The order of inputs is locked to the frame counter, so a reader can remove it too.
- **No, for two sensors.** The clip's own delay changes with frequency (the sensors' session). The breath probe's own 0.1 s lag, taken as first order, delays 89 ms at 1 Hz, 22 ms at 10 Hz and 5 ms at 50 Hz. The pressure sensor's lag (under 5 ms) gives 5.0, 4.8 and 3.2 ms. These add to the table and are far larger.
- The board passes 99 % at 50 Hz and 96 % at 100 Hz.

**The firmware must** pulse EXP_CONVST each frame, read by DMA or the free PIO2, filter on core 1, and give core 0 seven finished words. Core 0's extra time (seven words, 14 more CRC bytes) must be measured against XH-044's margin.

**Left out:** ADS8588S again (eight inputs, 18 to 24 mA, needs a busy pin); ADS8688 (13 mA each, dearer); ADS131M08 (needs a clock and a data-ready line); ADS124S08 (4 kS/s for all inputs together); AD7689 (nothing gained for its price).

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
| 14 | Force and pressure sensors' supply |
| 15 | Clip's supply current |
| 16 | Bridges' common-mode level |

Inputs 1 to 13 have the filter of section 1; 14 to 16 are slow monitors with one resistor and capacitor.

**Setting [call]:** a hub command (the next free opcode, 5) maps sources to channels 9 to 15. The default is lever force, pulse, breath (probe), chair X, Y, Z, and the chair cells' sum. The pressure sensor or a trial input takes another's place.

**A wrong setting cannot pass one sensor for another:**

1. Each of channels 9 to 15 sends a **source number** and scale in the reserved slow words 45 to 63. "None" has a value other than 0, as the design's rule asks. A decoder names the channel from this word, never from its place.
2. After a change, the channel reads not measured until its new source number has gone out.
3. The firmware checks TAG and chip against the map in every frame; a mismatch is not measured, reason 4.
4. Every sensor's plug differs (section 3), so a sensor cannot arrive at another's input.

This makes link format v1.4, a minor version.

**Cost:** the second converter, $23.02 and about 2.9 mA (63 mW). No analog switch, so none of its noise. Crosstalk inside the converter is 119 dB down at 1 kHz (DATA SHEET), and on the board must be measured. **Left out:** solder jumpers and a switch chip, because the hub cannot tell how they stand.

## 3. The front ends

| Sensor | Signal | Front end | Noise at the input (ARITH) | Range |
|---|---|---|---|---|
| Lever force, FX293X | 0.5 to 4.5 V for 0 to 111 N (25 lbf) | × 0.80, buffer | 0.3 mN in 100 Hz; link step 4.2 mN | 0 to 5.1 V |
| Pulse clip | 0.3 to 5 V, resting near 2.5 V | × 0.80, buffer | 7 µV in 50 Hz | 0 to 5.1 V |
| Breath pressure, SDP816 | 10 to 90 % of supply | × 0.80, buffer | below the sensor's own 0.5 mV | 0 to 5.1 V |
| Breath probe, IT-18 | about 41 µV/°C | INA826, gain 991, mid-supply | 139 nV in 20 Hz, 3.4 m°C | ±1.9 mV, about ±46 °C |
| Chair motion, ADXL354 | 0.4 V/g around 0.9 V | buffer × 2 | below the sensor's own | about ±2 g |
| Chair force, four 50 kg cells | 10.2 µV/N each at 2.5 V | INA826 each, gain 399 | 22 mN in 20 Hz, the sum | 490 N each: 2.0 V of about 3 V |
| Trial inputs | 0 to 5 V | × 0.80, buffer | as pulse | 0 to 5.1 V |

The noise leaves out supplies, cable pick-up and the sensor. The 2.5 V bridges sit near the low edge of the amplifier's common-mode range: simulate before drawing.

- **The chair's cells** each have an amplifier. The firmware adds them and sends one channel at 4 mV/N. The link's step is then 38 mN, larger than the noise. Four paralleled into one amplifier would hide a lost cell.
- **Protection:** at least 63 kΩ (10 kΩ for the probe) in series, low-leakage clamps (BAV199) and a transient suppressor at each socket. Supplies are current-limited; each socket's shield goes only to its own return, by the hub's rule.
- **Hot-plugging** meets a limited supply and a series resistor on every wire.
- **Cable:** up to 2 m [call], shielded; the IT-18 has its own 1.0 m lead, and the cells' 0.35 m leads end in a junction box on the chair.

**Sockets, none of which accepts another's plug:** clip, Hirose HR30 6-way (the lever's is the larger 12-way); force, M12 B-coded 5; pressure, M12 D-coded 4; motion, M12 A-coded 8; cells, 15-way D-sub; trial, M12 X-coded 8; probe, miniature type T. The mating plug for the clip, HR30-6P-6P(31), showed no stock on 2026-12-25.

## 4. When a sensor is missing or broken

Limits are ARITH from data sheets; the readings marked † must be measured first (section 10).

| Sensor | Caught, and what it reads | Reason | Not caught |
|---|---|---|---|
| Lever force | Signal cut, unplugged, supply cut: 0 V. Shorted to supply: about 5 V. Supply shorted: input 14 low | 1 or 2 | A drift inside 0.3 to 4.9 V |
| Breath pressure | As lever force; the valid band is 10 to 90 % of input 14 | 1 or 2 | Blocked, wet or slipped tube: reads as no breath |
| Pulse | Unplugged or supply cut: current near 0. Supply shorted: about 10 mA. Signal cut: 0 V. Signal shorted: at a rail † | 1 or 2 | Off the ear: mid-supply and noise. Only a missing rhythm shows it |
| Chair motion | Output cut: 0 V. Supply off or ground cut: outputs off band †. Total not near 1 g at rest: swapped or shorted axes | 1, 2 or 8 | A small gain error |
| Chair cells | Signal wire cut: amplifier at a rail. Excitation wire cut: input 16 moves by 83, 167, 333 or 667 mV, which names the cell | 2 | Signal wires shorted together: reads as no load; flagged only as "too light" against the empty chair (reason 8) |
| Breath probe | Cut or unplugged: 10 MΩ pulls the amplifier to a rail (they sit on the lead's side of the 10 kΩ, or their own current would fill the range) | 1 or 2 | Shorted lead: reads the short's temperature, a flat line |

**The clip proposal:** its supply current (input 15) and its level together. The current decides first, because the level may drift through plausible values for tenths of a second when power goes †. **The accelerometer proposal:** its rest vector of 1 g on every start, plus the chip's self-test if the bench finds its step large enough. Never in a recording.

Force and pressure share one regulator: a short in one cable makes both not measured. A second regulator costs $3.68.

**The lever stays as decided.** Position keeps the hub's own input and "pressed"; force takes a place here. A swap is not better: a good force cell may rest at 0.30 V and reach 4.9 V, outside that input's window of 7 to 93 %, and would read as not measured.

## 5. The breath probe's amplifier

**INA826AIDR** ($6.65, 268 in stock), the same part as for the chair's cells. **No cold junction:** the signal is the change within a breath, and the junction in the socket drifts far more slowly. So the channel is a relative temperature, and its scale word must say so. The range is wide because the socket may be tens of degrees from the breath.

**Left out:** AD8495, AD8497 and INA333 (no stock); INA188 (in stock at $5.01, half the noise, more current): the second choice.

## 6. Bridges and radar

**Bridges:** 2.5 V from their own low-noise LP5907 on **+3V3**: 24.9 mA, 146 mW. At 5 V from +5V_A they would take 49.8 mA and 1,089 mW, and the hub's hours at 2 W would fall to 11.3. Half the voltage halves the signal; the noise is still 22 mN, small against a chair and animal.

**Radar:** 75 mA from +3V3 is possible: 232 mA of 300 mA. The hub's small regulator would then reach about 113 °C of its 125 °C (ARITH), at 40 °C air. **So its trial runs from a battery and regulator of its own [call]**, with its amplifier at the radar, and the board gives it two inputs. If it is kept, it needs a regulator from a rail the header does not carry.

## 7. The clip near the animal

Numbers only. Whether they are acceptable is for a qualified person to judge, and the choice is the owner's.

The clip has a regulator of its own (TPS7A4901, 5 V), fed from +12V_A through 1.2 kΩ. Its signal comes back through 79 kΩ. A body is taken as 1 kΩ [call].

| Without isolation (ARITH) | Volts on the lead | Largest steady current |
|---|---|---|
| No fault: supply lead across 1 kΩ | 5.0 | 5 mA |
| **Worst single fault:** the clip's regulator fails through | **12.05** | **5.5 mA** through 1 kΩ; 10 mA into a short |
| Two faults: the hub's +12 V regulator too | 13.95 | 6.3 mA; 11.6 mA into a short |
| Signal lead, the amplifier's input failed to +5V_A | 5.06 | 0.06 mA |

- **Peaks are higher than the steady currents:** the regulator's 10 µF output capacitor first gives 5 mA through 1 kΩ, or 12 mA in the single fault, falling over about 10 ms (125 or 726 µJ). The 1.2 kΩ does not limit this.
- These currents flow **between the clip's own leads**. To flow through the animal to something else they need a second path to the hub's ground. On batteries and fiber there is none by design; the strap of test B2, a USB cable, or any other hub wire or shield that touches the animal makes one. A mains-fed USB supply's leakage would then reach the clip's ground lead, and no resistor here limits it.

| With isolation | Parts, one piece | Across the barrier at 230 V, 50 Hz | Noise and power |
|---|---|---|---|
| Isolated supply (MEJ2S0505SC) and isolated amplifier (AMC1311) | $10.42 + $9.67 | 0.4 µA through 5.5 pF | Switches at 45 kHz through 4 pF: 5.7 µA for each 5 V of its swing, near electrodes. Its sheet asks for 10 % load: 53 mA, 1.17 W, and 10.7 h at 2 W |
| Own battery for the clip and linear optocoupler (HCNR201) | $6.59, amplifiers and a holder | 0.04 µA through 0.6 pF | No switching. A second battery to charge |

Isolation removes the path through the hub. It does not remove the fault between the clip's own leads: with a 4.5 V battery that is up to 4.5 mA through 1 kΩ, less with a series resistor.

**For the drawing [call]:** draw without isolation, but place the clip's circuit apart with a gap wide enough for either barrier, so that the decision can still change.

## 8. The lever

Settled by the owner on 2026-12-25: position and force. See the end of section 4.

## 9. Place, heat and cables

- **Place [call]:** a board of about 200 × 40 mm stands behind the hub's board, in the 38 mm between it and the rear panel. It joins J601 by a short 12-wire ribbon. The fit, with sockets reaching inward and the status light and USB cover there, must be checked in a drawing.
- **Cables:** seven sockets through the **rear** panel, as the front is full. The rear is stock 2 mm aluminum; it becomes a circuit-board panel like the front, with copper-free rings, so no shield touches the case. The one bond stays at H301.
- **Order:** clip and probe at one end, away from the USB cover and J601's clocks.
- **Heat:** 0.58 W in a closed case. A little of it is spent in the sensors outside. The hub's +3V3 regulator reaches about 89 °C at full load (ARITH), under its 125 °C.

## 10. What the bench tests must answer first

The sensors' plan (tests A to H) covers signals and noise, but no broken wires. **To add**, items 1 and 2 first:

1. **Clip:** supply current worn, idle and in the dark; then current and output with each wire cut, each pair shorted, and unplugged. Highest and lowest output it reaches when healthy. How long a knock holds it at a limit, and how its output falls after power goes.
2. **Accelerometer:** all three outputs with each wire cut, each pair shorted, supply off, and ground cut; the total at rest over a day; the self-test's step on the chair.
3. **Force cell:** its zero and full scale, unit by unit, against 0.3 and 4.9 V.
4. **Chair cells:** each cell's load from the empty chair, which sets "too light"; the weight of chair and animal; the noise at **2.5 V**, not only at 5 V.
5. **Probe:** its plug, its resistance, the swing in front of a nostril, and the slowest drift of the socket.
6. **Pressure:** the reading with a blocked and a wet tube.
7. **Hub:** core 0's time with 16 channels (XH-044); rail noise with 25 mA on +3V3 and 11 mA on +12V_A (test B1 repeated); the real pack hours.
8. **Radar:** its amplifier's output range and its tuning voltage, before its cable is fixed.

## 11. Parts (DigiKey, one piece, read 2026-12-25)

| Part | Qty | Each, $ | In stock | For |
|---|---|---|---|---|
| `ADS8332IPW` | 2 | 23.02 | 321 | Converters |
| `INA826AIDR` | 5 | 6.65 | 268 | Four cells, probe |
| `MCP6004-I/ST` | 4 | 0.53 | 2,131 | Filters and buffers |
| `REF3440TIDBVR` | 1 | 4.32 | 3,862 | 4.096 V reference |
| `TPS7A4901DGNR` | 2 | 3.68 | 9,458 | Clip; force and pressure |
| `LP5907MFX-2.5/NOPB` | 1 | 0.89 | 13,955 | Bridges |
| `LP5907MFX-3.0/NOPB` | 1 | 0.74 | 13,899 | Accelerometer |
| `BAV199LT1G` | 16 | 0.16 | 422,504 | Input clamps |
| `PESD2CANFD24V-TR` | 10 | 0.44 | 43,227 | Transients at sockets |
| `61301221121` | 1 | 0.79 | 2,043 | Header |
| `FCS-12-SG` | 2 | 0.43 | 10,266 | Ribbon sockets |
| `HR30-6R-6S(71)` | 1 | 11.76 | 1,508 | Clip |
| `54-00348` | 1 | 5.51 | 439 | Lever force |
| `54-00374` | 1 | 5.30 | 460 | Breath pressure |
| `MSAS-08PFFR-SF7003` | 1 | 9.49 | 930 | Chair motion |
| `171-015-203L001` | 1 | 2.29 | 3,011 | Chair cells |
| `54-00396` | 1 | 11.26 | 1,801 | Trial inputs |
| `MPJ-T-F` | 1 | 5.71 | 2,970 | Breath probe |

**Total $154.65.** The hub's own ESD2CAN24 showed no stock figure, so another suppressor is listed; its data sheet was not read (UNVERIFIED), nor were the connectors' and BAV199's. Not priced: bare board, passives, rear panel, mating plugs, cables, assembly.

## 12. Open questions

**For the owner**

1. **The clip:** isolated or not, after a qualified person has read section 7. If isolated, this draft would take the clip's own battery and the optocoupler: no switching near the electrodes, one more battery to charge.
2. **Hours:** is about 15.5 h on a pack, instead of 20, enough?
3. **The rear panel:** may it become a circuit board with seven sockets?

**For the sensors' session**

1. Is a relative breath temperature enough, with no cold junction?
2. Is one summed chair force enough on the link, or must the four cells be sent apart?
3. Does any sensor need content above 100 Hz? The filter is set for less.
4. Can the radar's trial use a battery of its own?

**Not checked:** the ADXL354's figures come from an older copy of its data sheet; the type T slope and the IT-18's plug are UNVERIFIED; no circuit was simulated.
