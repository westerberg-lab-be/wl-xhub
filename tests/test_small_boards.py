"""The ambient sensor's board and the air sensor's (hardware/amb/, hardware/air/): booth light, temperature,
humidity, the door and a spare switch (design section 5.5).

The netlists are KiCad's own exports; the boards are the committed files. The switch bands and the climate's
arithmetic are `tools/booth_inputs.py`'s, computed from the values the generator draws, so a changed resistor
moves both or fails here. Nothing here was measured."""

from __future__ import annotations

import math
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "hardware" / "gen"), str(ROOT / "tests")]

import booth_inputs as bi  # noqa: E402
from test_layout import _via_near, board, courtyard_box  # noqa: E402, F401
from test_schematic import _is_led, _on, _resistors, _two, netlists, ohms  # noqa: E402, F401

PARTS_MD = ROOT / "docs" / "hardware" / "parts.md"
pytestmark = pytest.mark.kicad


def _by_function(net, function: str) -> str:
    found = [r for r, d in net.parts.items() if d["fields"].get("Function") == function]
    assert len(found) == 1, (function, found)
    return found[0]


def _converters(net) -> dict[str, str]:
    """address -> reference of each converter, from its ADDR pin (SBAS846 Table 2: GND 0x48, VDD 0x49)."""
    return {{"GND": "0x48", "+3V3": "0x49"}[net.net_of(r, "1")]: r for r in net.refs_of("TLA2024")}


def _filter(net, ref: str, pin: str, series: float) -> str:
    """The net before a converter input's filter: `series` ohm in, 100 nF to ground, nothing else on the pin."""
    name = net.net_of(ref, pin)
    (_, r, far), = _resistors(net, name)
    caps = [(net.parts[c]["value"], _two(net, c, p)) for c, p, _, _ in _on(net, name, "C")]
    assert r == series and caps == [("100n", "GND")] and len(net.nets[name]) == 3, (name, r, caps)
    return far


# -- the netlist -----------------------------------------------------------------------------------

def test_the_bus_and_its_addresses(netlists):
    """The light sensor at 0x44 and the two converters at 0x48 and 0x49 on one bus, 3.3 kOhm to +3V3 on each
    line, and on that bus nothing else but the cable's buffer and the two unfitted links."""
    net = netlists["amb"]
    assert sorted(_converters(net)) == ["0x48", "0x49"]
    opt, = net.refs_of("OPT4001")
    assert net.net_of(opt, "2") == "GND"
    for line, tla_pin, opt_pin, pca_pin in (("SENS_SCL", "10", "5", "4"), ("SENS_SDA", "9", "8", "2")):
        assert [(v, far) for _, v, far in _resistors(net, line) if far == "+3V3"] == [(3300.0, "+3V3")]
        want = {(r, tla_pin) for r in net.refs_of("TLA2024")} | {(opt, opt_pin), (net.refs_of("PCA9615DP")[0], pca_pin)}
        rest = {(r, p) for r, p, _, _ in net.nets[line]} - want
        assert want <= {(r, p) for r, p, _, _ in net.nets[line]}
        assert sorted(net.parts[r]["value"] for r, _ in rest) == ["3.3k", "DNP"], (line, rest)


def test_the_door_and_the_spare_switch(netlists):
    """Each: 1 kOhm to +3V3 and an ESD diode at the connector, 10 kOhm and 100 nF to its converter's input. The
    door has its converter to itself, its other inputs grounded, so nothing else can hold it up."""
    net = netlists["amb"]
    conv = _converters(net)
    for function, ref, pin, name in (("door switch", conv["0x48"], "4", "DOOR"), ("spare switch", conv["0x49"], "7", "SPARE")):
        j = _by_function(net, function)
        assert net.net_of(j, "1") == name and net.net_of(j, "2") == "GND"
        assert _filter(net, ref, pin, bi.SWITCH_FILTER) == name
        assert [v for _, v, far in _resistors(net, name) if far == "+3V3"] == [bi.PULLUP]
        assert _on(net, name, "ESD2CAN24")
    assert {net.net_of(conv["0x48"], p) for p in ("5", "6", "7")} == {"GND"}


def test_the_air_sensor(netlists):
    """The two boards' connectors carry the same nets pin for pin; the sensor's supply comes through 220 ohm and
    is measured after it; at the board's connector the humidity has 1 MOhm to ground and the temperature 330 kOhm to that
    supply, so a cut wire reads as one end of the range, and
    every pair of neighboring pins, joined, gives a share no air gives."""
    net, air = netlists["amb"], netlists["air"]
    j, ja = _by_function(net, "air sensor"), _by_function(air, "air sensor")
    hdc, = air.refs_of("HDC3120")
    role = {"5": "supply", "8": "ground", "1": "humidity", "4": "temperature"}
    at_air = {air.net_of(hdc, p): r for p, r in role.items()}
    conv = _converters(net)["0x49"]
    at_amb = {_filter(net, conv, p, bi.AIR_FILTER): r
              for p, r in (("4", "temperature"), ("5", "humidity"), ("6", "supply"))} | {"GND": "ground"}
    order = [at_amb[net.net_of(j, str(i))] for i in range(1, 5)]
    assert order == [at_air[air.net_of(ja, str(i))] for i in range(1, 5)]
    for a, b in zip(order, order[1:]):
        assert {a, b} & {"supply", "ground"}, f"{a} beside {b}: joined, they would read as air"
    supply = next(n for n, r in at_amb.items() if r == "supply")
    assert [(v, far) for _, v, far in _resistors(net, supply) if far == "+3V3"] == [(bi.AIR_SUPPLY, "+3V3")]
    for n, r in at_amb.items():
        pulls = [(v, far) for _, v, far in _resistors(net, n) if not far.endswith("_F")]
        if r in ("humidity", "temperature"):
            assert pulls == [{"humidity": (1e6, "GND"), "temperature": (3.3e5, supply)}[r]], r
        if r != "ground":
            assert _on(net, n, "ESD2CAN24"), r
    # HEAT_EN to ground: the heater would warm the air it reads (SNAS758A p.5)
    assert {air.net_of(hdc, p) for p in ("2", "3", "7", "8", "9")} == {"GND"}
    assert air.net_of(hdc, "6") == air.net_of(hdc, "5")
    # "the only component": the sensor's 100 nF, and its connector (SNAS758A section 8.4.1)
    assert sorted(d["part"] for d in air.parts.values()) == ["C", "Conn_01x04_MountingPin", "HDC3120"]


def test_the_spare_bus_connector_is_off_the_bus(netlists):
    """Its two links are drawn and not fitted, each the only way from the connector to the bus; its supply has
    120 ohm in it; its lines are clamped on the connector's side of the links."""
    net = netlists["amb"]
    j = _by_function(net, "spare bus")
    assert net.parts[j]["value"] == "spare bus" and net.net_of(j, "1") == "GND"
    supply = net.net_of(j, "2")
    assert [(v, far) for _, v, far in _resistors(net, supply)] == [(bi.BUS_SUPPLY, "+3V3")]
    for pin, line in (("3", "SENS_SDA"), ("4", "SENS_SCL")):
        name = net.net_of(j, pin)
        parts = {r for r, _, _, _ in net.nets[name]} - {j}
        links = [r for r in parts if net.parts[r]["part"] == "R"]
        assert len(links) == 1 and net.parts[links[0]]["value"] == "DNP", name
        assert {net.net_of(links[0], p) for p in ("1", "2")} == {name, line}
        assert [net.parts[r]["part"] for r in parts - set(links)] == ["USBLC6-2SC6"], name


def test_no_light_source_on_either_board(netlists):
    for name in ("amb", "air"):
        lit = [r for r, d in netlists[name].parts.items() if _is_led(d) or "LED" in d["part"].upper()]
        assert not lit, (name, lit)


def test_no_two_leads_fit_one_another(netlists):
    """The air sensor, the door, the spare switch and the spare bus each have their own connector: no lead can
    go into another's place."""
    net = netlists["amb"]
    mpns = [d["fields"]["MPN"] for r, d in net.parts.items() if r.startswith("J")]
    assert len(mpns) == 5 and len(set(mpns)) == 5, mpns


# -- the arithmetic --------------------------------------------------------------------------------

def test_the_switch_states_never_overlap():
    """At every corner of the drawn parts, the supply and the converter, each state lies in its own band, and
    between the bands is ground no state reaches."""
    bands = bi.BANDS
    edges = [e for s in ("shorted", "closed", "open", "cut") for e in bands[s]]
    assert edges == sorted(edges) and len(set(edges)) == 8
    for state, (lo, hi) in bi.corners().items():
        a, b = bands[state]
        assert a + 0.02 < lo or state == "shorted", (state, lo)
        assert hi < b - 0.02 or state == "cut", (state, hi)
        assert a <= lo <= hi <= b


def test_a_wet_or_worn_contact_is_not_a_wrong_door():
    """A closed contact gone resistive, or an open one with a film across it, leaves its band into the gap before
    it can reach the other's."""
    for film in [10 ** (k / 20) for k in range(0, 141)]:
        assert bi.state(bi.share(contact=film)) in ("closed", "open", None)
    assert bi.state(bi.share(contact=100)) == "closed" and bi.state(bi.share(contact=30_000)) == "open"
    assert bi.state(bi.share(contact=1500)) is None


def test_shorts_and_faults_stay_within_the_parts():
    assert 3.3 * 1.015 / bi.PULLUP < 4e-3                              # a shorted switch lead
    assert 3.3 * 1.015 / bi.AIR_SUPPLY < 16e-3                         # a shorted sensor supply
    assert 3.3 * 1.015 / bi.BUS_SUPPLY < 30e-3                         # a shorted spare-bus supply
    assert (24 - 3.3) / bi.SWITCH_FILTER < 10e-3                       # 24 V on a switch lead: SBAS846's 10 mA


# What each drawn resistor may dissipate for as long as it likes, by its part number (YAGEO RC series; Susumu's 1 W HRG in the
# microphones' feed has its own test, test_schematic.test_phantom_feed_matches_parts_md), and each supply at its most.
RATED = {"RC0402": 0.063, "RC0603": 0.1, "RC1206": 0.25, "RC2010FK": 0.75}
SUPPLY = {"+3V3": 3.35, "AMB_5V": 5.25, "SENS_5V": 5.25, "+12V_A": 12.4, "BOOTH_5V": 5.45, "BOOTH_5V_SENSE": 5.45,
          "AIR_VDD": 3.35, "BUS_3V3": 3.35}


def _power(net, ref: str, volts: float) -> tuple[float, float]:
    """(watts across the drawn resistor at `volts`, 1 % low; what its part may take)"""
    mpn = net.parts[ref]["fields"]["MPN"]
    return volts ** 2 / (ohms(net.parts[ref]["value"]) * 0.99), next(w for k, w in RATED.items() if mpn.startswith(k))


@pytest.mark.parametrize("name", ["amb", "air", "hub"])
def test_a_shorted_lead_overheats_no_resistor(name, netlists):
    """Every wire of every lead, joined to ground, and to the highest supply of the same connector, for good: each resistor
    between that wire and a supply or ground stays within its rating. A lead's own supply behind a regulator (the lever's)
    puts the whole input across the resistor before it."""
    net, seen, bad = netlists[name], set(), []
    grounds = {"GND", "AGND"}
    for j in (r for r in net.parts if r.startswith("J")):
        wires = {n for n, nodes in net.nets.items() if any(r == j for r, *_ in nodes)}
        if {"+12V_A", "+3V3"} <= wires:
            continue  # the expansion header inside the hub: the rails themselves, no lead
        most = max((SUPPLY.get(w, 0.0) for w in wires), default=0.0)
        for w in wires - grounds:
            for ref, _, far in _resistors(net, w):
                volts = SUPPLY.get(far, most if far in grounds else 0.0)
                if not volts:
                    continue
                seen.add(ref)
                p, rated = _power(net, ref, volts)
                if p > rated:
                    bad.append(f"{ref} on {j} ({w}): {p:.3f} W of {rated}")
    if name == "hub":
        (feed, _, _), = [r for r in _resistors(net, "BOOTH_VIN") if r[2] == "+12V_A"]
        p, rated = _power(net, feed, SUPPLY["+12V_A"])
        seen.add(feed)
        assert p <= rated, (feed, p)
    assert not bad, bad
    assert len(seen) >= {"amb": 10, "air": 0, "hub": 8}[name], sorted(seen)


def test_an_air_wire_cut_alone_is_not_air():
    """parts.md's table (ARITH): the bands hold 0 to 50 C and no more, and with the ground's or a signal's wire cut one of
    the two shares is outside its own. The supply's wire is not proven here: TI specifies no output below reset, so bring-up
    5.15 is its gate. Cut ground: all current the sensor takes, from either wire, can leave only through the humidity's pull-down, so the
    temperature's pull-up drops little, whatever the unpowered sensor does."""
    assert bi.T_VALID == (0.306, 0.534) and bi.VALID == (0.09, 0.91)  # the firmware's
    assert bi.t_share(0) == pytest.approx(bi.T_VALID[0], abs=5e-4) and bi.t_share(50) == pytest.approx(bi.T_VALID[1], abs=5e-4)
    cut = bi.cut_wires()
    assert cut["ground"] > 0.68 > bi.T_VALID[1] + 0.1  # temperature, at the least
    assert cut["temperature"] > 0.9
    assert cut["humidity"] < 0.03 < bi.VALID[0]
    assert 3.3 * 1.015 / bi.AIR_PULLUP < 11e-6          # into the temperature's output with the supply cut
    gate = (ROOT / "docs" / "bring-up.md").read_text(encoding="utf-8").split("**5.15 ")[1].split("**5.16 ")[0]
    assert "must pass before the board is used" in gate and "between 0.306 and 0.534" in gate and "between 0.09 and 0.91" in gate
    assert bi.pullup_error_c() < 0.03                   # over 0 to 50 C, a tenth of the sensor's own 0.3 C
    assert bi.AIR_PULLUP >= 50e3                        # the least load, SNAS758A p.8


def test_the_bus_rises_in_time():
    """Fast mode's 300 ns at every capacitance the board and a 10 cm spare lead may add, and 3 mA at most."""
    assert bi.rise_ns(bi.BUS_PF) < 150 and bi.rise_ns(bi.BUS_PF + bi.SPARE_PF) < 300
    assert 3.3 * 1.015 / (bi.BUS_PULLUP * 0.99) < 3e-3


def test_the_climate_range_fits_the_converter():
    """0 to 100 %RH and -20 to 60 C stay below +-4.096 V's and the supply's ends; a cut lead (0) and a joined pair
    (0 or 1) lie outside VALID."""
    lo, hi = bi.VALID
    for share in (bi.rh_share(0), bi.rh_share(100), bi.t_share(-20), bi.t_share(60)):
        assert lo <= share <= hi and share * 3.3 < 4.096
    assert lo > 0.02 and hi < 0.98


def test_parts_md_quotes_the_arithmetic():
    text = PARTS_MD.read_text(encoding="utf-8").splitlines()
    missing = [line for line in bi.report() if f"    {line}" not in text]
    assert not missing, missing


# -- the boards ------------------------------------------------------------------------------------

# No copper within this of a mounting hole's center on either layer, so a screw's head or a metal standoff on the
# booth's metal cannot ground the cable's floating GND: an M3 pan head is 5.5 mm across and a 5.5 mm hex standoff
# 6.35 over its corners (ARITH); an M2 pan head is 4.0 mm (ISO 7045, UNVERIFIED).
HOLES = {"amb": (4, 3.5), "air": (2, 2.4)}


@pytest.mark.parametrize("name", sorted(HOLES))
def test_mounting_screws_touch_no_copper(name):
    b = board(name)
    count, keep = HOLES[name]
    holes = {r: fp for r, fp in b["fps"].items() if fp["lib_id"].startswith("MountingHole:")}
    assert len(holes) == count
    bad = []
    for r, h in holes.items():
        c = (h["x"], h["y"])
        assert h["board_only"] and all(p["type"] == "np_thru_hole" for p in h["pads"]), r
        for net, _, w, a, e in b["tracks"]:
            if _to_segment(c, a, e) < keep + w / 2 - 1e-6:
                bad.append(f"{r}: {net} track")
        bad += [f"{r}: {v['net']} via" for v in b["vias"] if math.dist(c, (v["x"], v["y"])) < keep + v["d"] / 2 - 1e-6]
        for ref, fp in b["fps"].items():
            bad += [f"{r}: {ref} pad {p['num']}" for p in fp["pads"]
                    if ref != r and p["layers"] and _to_pad(c, p) < keep - 1e-6]
        for z in b["zones"]:
            for _, poly in z["fill"]:
                pts = [tuple(p) for p in poly]
                bad += [f"{r}: {z['net']} fill" for p, q in zip(pts, pts[1:] + pts[:1]) if _to_segment(c, p, q) < keep - 0.02][:1]
                assert not _inside(c, pts), f"{r} stands in the {z['net']} fill"
    assert not bad, "\n".join(bad)


def _to_segment(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def _to_pad(p, pad) -> float:
    a = math.radians(pad["angle"])
    dx, dy = pad["x"] - p[0], pad["y"] - p[1]
    lx, ly = dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a)
    return math.hypot(max(abs(lx) - pad["w"] / 2, 0), max(abs(ly) - pad["h"] / 2, 0))


def _inside(p, poly) -> bool:
    hit = False
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        if (y0 > p[1]) != (y1 > p[1]) and p[0] < x0 + (p[1] - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


# ref -> (rotation, which edge its lead leaves by): the leads leave by the long edges, off the light sensor's end.
LEADS = {"air sensor": (270, "left"), "spare bus": (270, "left"), "door switch": (90, "right"), "spare switch": (90, "right")}
FACE = {"GH": 2.45, "SH": 2.575}  # the mating face from the footprint's origin (F.Fab of KiCad's footprints)


def test_the_leads_leave_by_the_long_edges(netlists):
    b = board("amb")
    x0, _, x1, _ = b["outline"]
    for function, (rot, side) in LEADS.items():
        fp = b["fps"][_by_function(netlists["amb"], function)]
        face = FACE[re.search(r"JST_(GH|SH)_", fp["lib_id"]).group(1)]
        gap = fp["x"] - face - x0 if side == "left" else x1 - fp["x"] - face
        assert fp["rot"] == rot and 0 <= gap <= 1.0, (function, fp["rot"], gap)
    air = board("air")
    fp = air["fps"][_by_function(netlists["air"], "air sensor")]
    assert fp["rot"] == 180 and 0 <= fp["y"] - FACE["GH"] - air["outline"][1] <= 1.0


def test_nothing_shades_the_light_sensor():
    """The light sensor at the far end from the cable, and nothing taller than a 0603 or an SOT-23 within 8 mm."""
    b = board("amb")
    opt = next(fp for fp in b["fps"].values() if fp["value"] == "OPT4001")
    assert b["outline"][3] - opt["y"] <= 5.0
    near = [r for r, fp in b["fps"].items() if r.startswith("J")
            and math.hypot(max(courtyard_box(fp)[0] - opt["x"], opt["x"] - courtyard_box(fp)[2], 0),
                           max(courtyard_box(fp)[1] - opt["y"], opt["y"] - courtyard_box(fp)[3], 0)) < 8.0]
    assert not near, near


def test_the_air_sensor_stands_off_the_boards_copper():
    """No pour under or round the HDC3120 and no part but its capacitor within 5 mm (SNAS758A section 8.4.1): its
    own pads, their tracks and the capacitor's are the only copper there."""
    b = board("air")
    ref, hdc = next((r, fp) for r, fp in b["fps"].items() if fp["value"] == "HDC3120")
    c = (hdc["x"], hdc["y"])
    for z in b["zones"]:
        for _, poly in z["fill"]:
            pts = [tuple(p) for p in poly]
            assert not _inside(c, pts)
            assert min(_to_segment(c, p, q) for p, q in zip(pts, pts[1:] + pts[:1])) >= 4.0
    near = sorted(r[0] for r, fp in b["fps"].items() if r != ref and math.dist(c, (fp["x"], fp["y"])) < 5.0 and not r.startswith("FID"))
    assert near == ["C"], near
    vias = [v for v in b["vias"] if math.dist(c, (v["x"], v["y"])) < 1.8]
    assert not vias, "a via under the sensor lets flux and air through"


@pytest.mark.parametrize("name", ["amb", "air"])
def test_each_ic_has_its_capacitor(name):
    """A 100 nF or 1 uF on the supply pin's own net within 3 mm of each IC's supply pin."""
    b = board(name)
    pins = {"OPT4001": "1", "TLA2024": "8", "HDC3120": "5", "PCA9615": "1", "TPS7A2033": "1"}
    seen = 0
    for ref, fp in b["fps"].items():
        if fp["value"] not in pins:
            continue
        seen += 1
        pad = next(p for p in fp["pads"] if p["num"] == pins[fp["value"]])
        near = [math.dist((pad["x"], pad["y"]), (q["x"], q["y"])) for r, c in b["fps"].items() if r.startswith("C")
                and "GND" in {p["net"] for p in c["pads"]} for q in c["pads"] if q["net"] == pad["net"]]
        assert min(near) <= 3.0, f"{ref} {fp['value']}: {min(near):.1f} mm"
    assert seen == {"amb": 5, "air": 1}[name]


# About 1 nH a millimeter for a track of this width (rule of thumb): an 8 kV contact strike's first peak, 30 A in about 1 ns
# (IEC 61000-4-2's waveform, UNVERIFIED here), lifts a part's ground by some 30 V a millimeter. 3 mm is 3 nH, some three times
# the via's own; a via fits that near every pin of both boards, and the air sensor's, kept off its part, are at 2.8.
GROUND_PATH = 3.0


@pytest.mark.parametrize("name, count", [("amb", 17), ("air", 5)])
def test_every_ground_pin_has_its_via(name, count):
    """From every IC's and protection part's ground pin, along its own layer's tracks, to the nearest via to the plane
    (or plated hole): ground_paths.py. At eddcc03 the switch converter's was 15 mm, its strip shared with a switch's clamp."""
    import ground_paths
    lengths = ground_paths.paths(board(name))
    assert len(lengths) == count
    far = {k: round(d, 1) for k, d in lengths.items() if d > GROUND_PATH}
    assert not far, far


def test_the_ground_vias_are_in_the_board():
    """route_pcb.py's GROUND_VIAS are in the committed board: a second pass adds none."""
    import route_pcb
    text = (ROOT / "hardware" / "amb" / "amb.kicad_pcb").read_text(encoding="utf-8")
    assert route_pcb.ground_vias("amb", text) == (text, 0)


def test_esd_parts_at_their_connectors(netlists):
    """Every lead's clamp within 8 mm of the pin it guards (the hub's own cable: 11.5, test_layout.py)."""
    b, net = board("amb"), netlists["amb"]
    for function in LEADS:
        j = _by_function(net, function)
        for p in b["fps"][j]["pads"]:
            clamps = [q for r, fp in b["fps"].items() if net.parts.get(r, {}).get("part") in ("ESD2CAN24", "USBLC6-2SC6")
                      for q in fp["pads"] if q["net"] == p["net"]] if p["net"] not in (None, "GND", "BUS_3V3") else None
            if clamps is not None and not p["net"].startswith("unconnected-"):
                d = min((math.dist((p["x"], p["y"]), (q["x"], q["y"])) for q in clamps), default=99)
                assert d <= 8.0, f"{function} pin {p['num']} ({p['net']}): {d:.1f} mm"


LABELS = {"amb": {"AIR": "air sensor", "DOOR": "door switch", "SPARE BUS": "spare bus", "SPARE SW": "spare switch"},
          "air": {"wl-xmultitap": None, "air rev A": None}}  # its name, in two lines: the board is 12 mm wide


@pytest.mark.parametrize("name", sorted(LABELS))
def test_each_lead_is_named_on_the_board(name, netlists):
    """Each lead's connector has its name beside it on the silkscreen, clear of every part, pad, via and text."""
    from test_layout import HARDWARE, kid, kids, parse_sexpr
    tree = parse_sexpr((HARDWARE / name / f"{name}.kicad_pcb").read_text())
    b, boxes = board(name), {}
    for g in kids(tree, "gr_text"):
        if kid(g, "layer")[1] != "F.SilkS":
            continue
        x, y = (float(v) for v in kid(g, "at")[1:3])
        size = float(kid(kid(kid(g, "effects"), "font"), "size")[1])
        w, h = size * len(g[1]) / 2, size / 2 + 0.1
        boxes[g[1]] = (x - w, y - h, x + w, y + h)
    assert set(LABELS[name]) <= set(boxes)
    x0, y0, x1, y1 = b["outline"]
    cross = lambda a, c: a[0] < c[2] and c[0] < a[2] and a[1] < c[3] and c[1] < a[3]  # noqa: E731
    bad = []
    for text, box in boxes.items():
        if box[0] < x0 or box[1] < y0 or box[2] > x1 or box[3] > y1:
            bad.append(f"{text}: off the board")
        bad += [f"{text}: on {r}" for r, fp in b["fps"].items() if fp["courtyard_local"] and cross(box, courtyard_box(fp))]
        bad += [f"{text}: on a via" for v in b["vias"] if cross(box, (v["x"] - .3, v["y"] - .3, v["x"] + .3, v["y"] + .3))]
        bad += [f"{text}: on {t}" for t, other in boxes.items() if t != text and cross(box, other)]
        if LABELS[name].get(text):
            own = _by_function(netlists["amb"], LABELS[name][text])
            c = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
            near = min((r for r in b["fps"] if r.startswith("J")), key=lambda r: math.dist(c, (b["fps"][r]["x"], b["fps"][r]["y"])))
            if near != own:
                bad.append(f"{text}: nearer {near} than {own}")
    assert not bad, "\n".join(bad)
