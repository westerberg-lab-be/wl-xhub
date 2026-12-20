"""The ADS8588S's serial interface as `tests/pio_block.py`'s pads see it, for the hub's tests only.

Every figure is from TI's SBAS642A (December 2016, revised April 2017), read 2026-12-20 from the
copy Task 12 fetched from ti.com; page numbers as printed. The model is the data sheet's timing
diagrams turned into pad levels, worst case where the sheet gives a range, so a readout that passes
on it meets the sheet's minimums; whether silicon agrees is the bench's (L2, L4).

- **Conversion** (§7.15, p. 13): BUSY rises `tD_CNBSY` after CONVST rises (at most 15 ns, "Delay
  between trailing rising edges of CONVSTA or CONVSTB and BUSY rising") and stays high `tCONV`
  (3.7-3.9 us, no oversampling). The two are parameters, so a test runs both corners. A CONVST that
  rises while BUSY is high is recorded as a violation: the hub never does it, and the sheet does not
  say what the ADC does with one.
- **Results** (§8.4.2.3, p. 41): "The ADS8588S updates the internal data registers with the
  conversion data for all analog channels at the end of every conversion phase (when BUSY goes
  low)". A read during a conversion gives the previous one's results.
- **Serial read** (§8.4.2.3.3, pp. 42-43; Figure 5, p. 16): "On the falling edge of the CS signal,
  the output lines become active and the MSB of the conversion result comes out on DOUTA, DOUTB";
  each SCLK rising edge puts the next bit out. "the conversion results from the first set of
  channels (channels 1-4 ...) appear on DOUTA and the conversion results from the second set of
  channels (channels 5-8 ...) appear first on DOUTB". A bit is valid `tD_CSDO` (12 ns, the first)
  or `tD_CKDO` (15 ns) after the edge that puts it out (§7.18, p. 14), and stays valid until
  `tHT_CKDO` (7 ns, §7.10, p. 12) after the next rising edge; between, the line is invalid. With
  CS high the lines are tri-stated (read here as 0, never checked).
- **A read must end before BUSY falls** (§7.7, p. 11, "tDZ_CSBSY ... Delay between CS rising edge to
  BUSY falling edge, end of data read operation during conversion", 40 ns minimum; §8.4.2.3.4,
  p. 44: "the output data registers are updated with the current conversion results just before
  the falling edge of the BUSY signal and any read operation during this time can corrupt the
  register update").

Time is in system cycles of 150 MHz (a float), as `pio_block` keeps it. When an output written in
cycle n reaches the pad is a modelling choice the interpreter does not fix: at the start of cycle
n + `edge_at` (0 or 1), so a test runs both.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field

NS_PER_CYCLE = 1e9 / 150e6

# SBAS642A, minimums and maximums, ns.
T_PH_CN = 25.0      # CONVSTA, CONVSTB pulse high time, min (§7.6, p. 11)
T_PL_CN = 25.0      # CONVSTA, CONVSTB pulse low time, min (§7.6, p. 11)
T_ACQ = 1000.0      # acquisition time, BUSY falling to the next CONVST rising, min (§7.6, p. 11)
T_DZ_CNCS = 10.0    # CONVST rising to CS falling, read during conversion, min (§7.7, p. 11)
T_DZ_CSBSY = 40.0   # CS rising to BUSY falling, read during conversion, min (§7.7, p. 11)
T_SCLK = 50.0       # SCLK period, min (§7.10, p. 12)
T_PH_SCLK = (0.45, 0.55)  # SCLK high time, in tSCLK (§7.10, p. 12)
T_PL_SCLK = (0.45, 0.55)  # SCLK low time, in tSCLK (§7.10, p. 12)
T_HT_CKDO = 7.0     # SCLK rising to DOUTA, DOUTB invalid, min (§7.10, p. 12)
T_SU_CSCK = 8.0     # CS falling to the first SCLK edge, min (§7.10, p. 12)
T_HT_CKCS = 10.0    # last SCLK active edge to CS high, min (§7.10, p. 12)
T_D_CSDO = 12.0     # CS falling to DOUTA, DOUTB enabled, max (§7.18, p. 14)
T_D_CKDO = 15.0     # SCLK rising to valid data on DOUTA, DOUTB, max (§7.18, p. 14)
T_D_CNBSY = 15.0    # CONVST rising to BUSY rising, max (§7.15, p. 13)
T_CONV = (3700.0, 3900.0)  # BUSY high time, no oversampling, min and max (§7.15, p. 13)
T_CYC = 5000.0      # ADC cycle time, read during conversion with both lines, min (§7.15, p. 13)


def ns(cycles: float) -> float:
    return cycles * NS_PER_CYCLE


@dataclass
class Edges:
    """A traced output pin's edges as pad times (cycles), from `Block.trace` (written at the end of
    cycle n, at the pad from n + edge_at)."""

    rises: list[float] = field(default_factory=list)
    falls: list[float] = field(default_factory=list)


def edges(trace, edge_at: int) -> Edges:
    e = Edges()
    for n, level in trace:
        (e.rises if level else e.falls).append(n + edge_at)
    return e


class Ads8588s:
    """One ADS8588S. `results[k]` are conversion k's eight codes (inputs 1-8, two's complement);
    a conversion with no entry gives zeros. Attach the block with `bind` before it runs: the
    lines it drives read the block's own CONVST, CS and SCLK traces as the run goes."""

    def __init__(self, convst: int, cs: int, sclk: int, results, *, t_conv_ns: float,
                 t_cnbsy_ns: float, edge_at: int = 1) -> None:
        self.pins = (convst, cs, sclk)
        self.results = list(results)
        self.t_conv = t_conv_ns / NS_PER_CYCLE
        self.t_cnbsy = t_cnbsy_ns / NS_PER_CYCLE
        self.edge_at = edge_at
        self.block = None
        self.violations: list[str] = []
        self.samples: list[tuple[float, str, int]] = []  # (pad time, line, bit index) of valid reads
        self._seen = {pin: 0 for pin in self.pins}
        self._edges = {pin: Edges() for pin in self.pins}
        self._changes = {pin: ([], []) for pin in self.pins}  # (times, levels) at the pad
        self._starts: list[float] = []

    def bind(self, block) -> None:
        self.block = block

    # --- the traces, as pad times, taken in as the run goes ------------------------------------

    def _update(self) -> None:
        for pin in self.pins:
            trace = self.block.trace.get(pin, [])
            for n, level in trace[self._seen[pin]:]:
                t = n + self.edge_at
                (self._edges[pin].rises if level else self._edges[pin].falls).append(t)
                self._changes[pin][0].append(t)
                self._changes[pin][1].append(level)
                if pin == self.pins[0] and level:
                    self._convst_rose(t)
            self._seen[pin] = len(trace)

    def _convst_rose(self, c: float) -> None:
        if self._starts and c < self._starts[-1] + self.t_cnbsy + self.t_conv:
            self.violations.append(f"CONVST rose at {ns(c):.1f} ns while converting")
            return
        self._starts.append(c)

    def _level(self, pin: int, t: float, initial: int) -> int:
        times, levels = self._changes[pin]
        i = bisect.bisect_right(times, t)
        return levels[i - 1] if i else initial

    def conversions(self) -> list[float]:
        """CONVST's rising edges that started a conversion (one while BUSY is high is a violation)."""
        self._update()
        return list(self._starts)

    def busy_windows(self) -> list[tuple[float, float]]:
        return [(c + self.t_cnbsy, c + self.t_cnbsy + self.t_conv) for c in self.conversions()]

    def pad_edges(self, pin: int) -> Edges:
        self._update()
        return self._edges[pin]

    # --- the lines it drives ------------------------------------------------------------------

    def busy(self):
        model = self

        class Busy:
            def at(self, t: float) -> int:
                model._update()
                for c in reversed(model._starts):
                    a = c + model.t_cnbsy
                    if a <= t:
                        return int(t < a + model.t_conv)
                return 0

        return Busy()

    def dout(self, line: str):
        model = self

        class Dout:
            def at(self, t: float) -> int:
                model._update()
                return model._dout(line, t)

        return Dout()

    def _register(self, t: float) -> list[int]:
        """The results the output registers hold at pad time t: the last conversion whose BUSY has
        fallen by then."""
        k = -1
        for i, c in enumerate(self._starts):
            if c + self.t_cnbsy + self.t_conv <= t:
                k = i
        if k < 0 or k >= len(self.results):
            return [0] * 8
        return self.results[k]

    def _dout(self, line: str, t: float) -> int:
        _, cs, sclk = self.pins
        if self._level(cs, t, 1):
            return 0  # tri-stated: what a floating input reads is not checked
        cs_falls = self._edges[cs].falls
        fall = cs_falls[bisect.bisect_right(cs_falls, t) - 1]
        all_rises = self._edges[sclk].rises
        lo, hi = bisect.bisect_right(all_rises, fall), bisect.bisect_right(all_rises, t)
        count = hi - lo
        if count:
            last = all_rises[hi - 1]
            if ns(t - last) < T_HT_CKDO:
                index = count - 1  # the previous bit, still held
            elif ns(t - last) < T_D_CKDO:
                self.violations.append(f"{line} read {ns(t - last):.2f} ns after SCLK rose")
                return 0
            else:
                index = count
        else:
            if ns(t - fall) < T_D_CSDO:
                self.violations.append(f"{line} read {ns(t - fall):.2f} ns after CS fell")
                return 0
            index = 0
        if index >= 64:
            self.violations.append(f"{line} read past the 64th bit")
            return 0
        for c in self._starts:
            b = c + self.t_cnbsy + self.t_conv
            if fall < b <= t:
                self.violations.append(f"BUSY fell during a read, at {ns(b):.1f} ns")
        channel = index // 16 + (0 if line == "A" else 4)
        code = self._register(fall)[channel] & 0xFFFF
        self.samples.append((t, line, index))
        return (code >> (15 - index % 16)) & 1
