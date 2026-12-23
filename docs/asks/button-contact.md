# The button: what should a wet cable do?

A choice for the PI, prepared 2026-12-23 after hardware review 7. **Nothing here is chosen or applied.** It is best settled before the boards
are ordered, since (b) changes parts on the board. Every figure is calculated from the parts drawn (`tests/test_hardware_docs.py` repeats the
main ones); no board exists and nothing has been measured.

## The problem

The button's wire can get wet: urine, saliva, juice or wash water across the switch or the plug. Water conducts a little. Today a press is "the
wire's resistance to ground drops". A wet film does the same, so a film of **330 Ω to 3.3 kΩ** (305 Ω to 3.6 kΩ at the worst) reads as a
**press that nobody made**, and the hub cannot flag it. A wetter one reads "not measured", a drier one reads right. A film that dries passes
through the whole range.

## The three ways

- **(a) A normally closed contact.** The switch is wired so that it is closed at rest and a press opens it. A wet film can only make a wire look *more*
  closed, so it looks like rest. One line of firmware is turned round. The board stays as it is.
- **(b) A narrower window.** New values for three of the four resistors R907 to R910. Fewer films look like a press, but some still do.
- **(c) Leave it.** The harness is sealed, and the risk is accepted and written down.

| | (a) normally closed | (b) narrower window | (c) as it is |
|---|---|---|---|
| **A false press comes from** | a contact that does not close well: dirt or corrosion of about 2 kΩ or more in the switch, or 1.5 to 14.7 kΩ in the wire's joints; a broken lead *between* the contact and its resistors; a knock that opens the contact for an instant (UNVERIFIED: depends on the switch). **No film to ground** | a film of 600 Ω to 1.1 kΩ (560 Ω to 1.2 kΩ at the worst) | a film of 330 Ω to 3.3 kΩ (305 Ω to 3.6 kΩ at the worst) |
| **A real press is hidden by** | a film under 3.3 kΩ, for as long as it is there: it reads as rest. Under 550 Ω the button reads "not measured" even at rest | more than about 210 Ω (155 at the worst) in the contact and the cable; a film under 2.2 kΩ: "not measured" while pressed | more than about 1.5 kΩ in the contact and the cable; a film under 550 Ω: "not measured" while pressed |
| **A broken or shorted wire in the cable** | not measured | not measured | not measured |
| **A film to the lever's 5 V wire** (only in a plug the two share) | 550 Ω to 2.2 kΩ: a false press | hides a press, or not measured | hides a press, or not measured |
| **The button's wire on the lever's position wire** | a false press with the lever at 33 to 58 % | at 13 to 20 % | at 8 to 33 % |
| **Parts** | a switch that has a normally closed contact (many have both; ours is not chosen). The same 732 Ω and 5.9 kΩ, soldered **on the contact's own terminals** | R908 5.76 kΩ, R909 1.0 kΩ, R910 2.0 kΩ (R907 stays 1.24 kΩ), 0603, 1 %. Same board, new parts list and order files | none |
| **What an experimenter would notice** | wet: presses go missing, or the button shows "not measured"; the animal seems to stop pressing. A bad contact: the button **stays pressed**, plain to see. | wet: now and then a false press, more often "not measured". A slightly worn contact shows "not measured" or misses presses sooner than today | wet: presses that nobody made, one held for as long as the film lasts or several while it dries, and nothing on the console says why |

In all three, the two cables with their own shields (parts.md, "The two booth cables") keep the last two wire faults out, but for water inside a shared
plug; and the plug and the switch are to be sealed. **Do not combine (a) and (b):** with (b)'s thresholds, 210 Ω more in a closed contact would leave (a)'s rest.

## What each choice then needs

- **(a)** the patch below; design §5.6 and parts.md reworded; the circuit simulation's press and release cases swapped; the runbook's steps 0.3 (cold: 732 Ω up,
  6.63 kΩ down), 5.6 and 5.13 turned round; the switch named in XH-103. Firmware and button must match: with one changed and not the
  other, the button reads pressed at rest, which step 5.6 shows at once.
- **(b)** `BUTTON_STRING` in `hardware/gen/sheet_booth.py`; the schematic, parts list and order files made again; the simulation run again. The same resistors
  set the lever's lifted-ground threshold, which moves from 0.41 to 0.66 V: harmless by calculation.
- **(c)** nothing more.

## The patch for (a)

Not applied. Tried in a copy of this tree on 2026-12-23: it applies, and every host test of `xhub-fw` passes with it. It has not run on a chip.

**Why a lost signal is still never a press.** The code keeps `button_ok &&` in front: a press is given only while `BUTTON_FAULT_N` is high in the record before
the sample, in it and in the one after it. A missing record is stored as all zeros, so its fault line reads low: not measured. A broken wire goes to 3.3 V, which with (a) is on
the pressed side, so the fault line alone makes the difference: it falls 2.8 to 4.4 µs after the break (simulated, from the same level (a) rests at), before the next record, 6.67 µs later, which
the rule waits for. A plug that is out opens its presence pin too. The comparator's rest level and the fault thresholds are unchanged.

```diff
diff --git a/firmware/hub/src/record.rs b/firmware/hub/src/record.rs
index 2917aa3..7061412 100644
--- a/firmware/hub/src/record.rs
+++ b/firmware/hub/src/record.rs
@@ -56,7 +56,8 @@ pub const fn levels(gpio: u32) -> u32 {
 }
 
 /// The booth from three levels words in time order, the middle one the sample's own, and the lever's code
-/// from the tick's conversion. Every booth pin is active low (`pinmap.toml`).
+/// from the tick's conversion. Every booth pin is active low (`pinmap.toml`) but BUTTON_N: the button's contact is
+/// normally closed and a press opens it, so high is pressed (`button_closed`: the button is down).
 ///
 /// **The three-record rule** (design §5.6): an input is good only if its own fault line is high in all three
 /// words. A fault line can fall a little after the level it guards has gone wrong, which the later
@@ -69,7 +70,7 @@ pub fn booth(words: [u32; 3], lever_code: Option<i16>) -> BoothRaw {
     let button_ok = good(pins::BUTTON_FAULT_N);
     BoothRaw {
         lever_code,
-        button_closed: button_ok && !high(own, pins::BUTTON_N),
+        button_closed: button_ok && high(own, pins::BUTTON_N),
         present: [!high(own, pins::LEVER_PRESENT_N), !high(own, pins::BUTTON_PRESENT_N)],
         lever_ok: good(pins::BOOTH_FAULT_N),
         button_ok,
diff --git a/firmware/hub/tests/hub_fw.rs b/firmware/hub/tests/hub_fw.rs
index 9f5867d..35d4468 100644
--- a/firmware/hub/tests/hub_fw.rs
+++ b/firmware/hub/tests/hub_fw.rs
@@ -30,7 +30,7 @@ fn data_word(a: i16, b: i16) -> u32 {
 fn levels(button_n: bool, lever_present_n: bool, button_present_n: bool, lever_fault_n: bool, button_fault_n: bool) -> u32 {
     let mut l = u32::MAX >> (32 - 15);
     for (pin, high) in [
-        (pins::BUTTON_N, button_n),
+        (pins::BUTTON_N, !button_n), // `button_n` false: pressed, the contact open, the pin high
         (pins::LEVER_PRESENT_N, lever_present_n),
         (pins::BUTTON_PRESENT_N, button_present_n),
         (pins::BOOTH_FAULT_N, lever_fault_n),
@@ -66,7 +66,7 @@ fn recs_at(k: u64, lv: impl Fn(u64) -> u32) -> Records {
 
 const PH_OK: [u8; 2] = [48, 48];
 /// Every GPIO high: no button, no plug, no fault.
-const GPIO_OK: u32 = u32::MAX;
+const GPIO_OK: u32 = !(1 << pins::BUTTON_N); // no fault, no plug, the button up: its contact closed, the pin low
 const AMB: Sample = Sample::Value(100);
 
 #[test]
diff --git a/firmware/hub/tests/sim/mod.rs b/firmware/hub/tests/sim/mod.rs
index c3bf4c7..d22f533 100644
--- a/firmware/hub/tests/sim/mod.rs
+++ b/firmware/hub/tests/sim/mod.rs
@@ -28,7 +28,7 @@ const WORD_LANDS: [u64; 5] = [70, 950, 1_800, 2_650, 3_500];
 pub fn gpio(button: bool, present: [bool; 2], lever_ok: bool, button_ok: bool) -> u32 {
     let mut g = u32::MAX;
     for (pin, low) in [
-        (pins::BUTTON_N, button),
+        (pins::BUTTON_N, !button), // a press opens the contact
         (pins::LEVER_PRESENT_N, present[0]),
         (pins::BUTTON_PRESENT_N, present[1]),
         (pins::BOOTH_FAULT_N, !lever_ok),
diff --git a/hardware/hub/pinmap.toml b/hardware/hub/pinmap.toml
index 50deb78..2cc2b6a 100644
--- a/hardware/hub/pinmap.toml
+++ b/hardware/hub/pinmap.toml
@@ -29,7 +29,7 @@ EXP_SCLK = 14
 EXP_MOSI = 15
 # GPIO17-21, the booth (sheet "booth", design section 5.6): all inside the word sampled at each conversion.
 BUTTON_FAULT_N = 17 # low = the button's wire is open or shorted: not measured
-BUTTON_N = 18       # the button: low = pressed (a comparator's output, 10k to +3V3)
+BUTTON_N = 18       # the button, a normally closed contact: high = pressed (a comparator's output, 10k to +3V3)
 LEVER_PRESENT_N = 19    # the lever plug's presence pin: low = plugged in; high = not measured
 BUTTON_PRESENT_N = 20   # the button plug's presence pin: the same
 BOOTH_FAULT_N = 21  # low = any fault of the lever's cable (its supply, ground or position wire): the lever not measured
```
