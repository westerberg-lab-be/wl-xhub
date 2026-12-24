# The button: a contact that opens when it is pressed

**Decided by the PI on 2026-12-23: way (a), the normally closed contact.** Asked what should happen when liquid gets into the animal's button or its
plug, the answer was "Button that opens (Recommended)". The switch is closed at rest and a press opens it, so **`BUTTON_N` high = pressed**. It was
applied on branch `build-1` the same day. The board did not change. Every figure here is calculated or simulated; no board exists and nothing has been measured.

## What remains

- **Water can hide real presses.** A film of 330 Ω to 3.3 kΩ to ground reads as rest for as long as it is there; a wetter one reads "not measured".
- **A corroded contact reads as a steady press**, from about 2 kΩ up, and so does a lead broken between the contact and its resistors.
- **Water in a plug can no longer join the button's wire to the lever's.** The PI chose two sockets the same day, so each input has its own plug:
  [parts.md](../hardware/parts.md), "Two sockets: what that ends, and what it does not".
- **The button's socket, open and wet, can read as a press**: cap it when it is not in use.

## What it asks of whoever builds the button

A switch with a **normally closed** contact; 732 Ω in series and 5.9 kΩ across it, **soldered on that contact's own terminals**; the button and its plug sealed; its three wires in
their own jacket and shield (XH-103).

## The problem

The button's wire can get wet: urine, saliva, juice or wash water across the switch or the plug. Water conducts a little. As first drawn, a press was "the
wire's resistance to ground drops". A wet film does the same, so a film of **330 Ω to 3.3 kΩ** (305 Ω to 3.6 kΩ at the worst) read as a
**press that nobody made**, and the hub could not flag it. A wetter one read "not measured", a drier one read right. A film that dries passes
through the whole range.

## The three ways, as they were put

- **(a) A normally closed contact: chosen.** The switch is wired so that it is closed at rest and a press opens it. A wet film can only make a wire look *more*
  closed, so it looks like rest. One line of firmware is turned round. The board stays as it is.
- **(b) A narrower window.** New values for three of the four resistors R907 to R910. Fewer films look like a press, but some still do.
- **(c) Leave it.** The harness is sealed, and the risk is accepted and written down.

| | **(a) normally closed: chosen** | (b) narrower window | (c) as it is |
|---|---|---|---|
| **A false press comes from** | a contact that does not close well: dirt or corrosion of about 2 kΩ or more in the switch, or 1.5 to 14.7 kΩ in the wire's joints; a broken lead *between* the contact and its resistors; a knock that opens the contact for an instant (UNVERIFIED: depends on the switch). **No film to ground** | a film of 600 Ω to 1.1 kΩ (560 Ω to 1.2 kΩ at the worst) | a film of 330 Ω to 3.3 kΩ (305 Ω to 3.6 kΩ at the worst) |
| **A real press is hidden by** | a film under 3.3 kΩ, for as long as it is there: it reads as rest. Under 550 Ω (610 at the worst) the button reads "not measured" even at rest | more than about 210 Ω (155 at the worst) in the contact and the cable; a film under 2.2 kΩ: "not measured" while pressed | more than about 1.5 kΩ in the contact and the cable; a film under 550 Ω: "not measured" while pressed |
| **A broken or shorted wire in the cable** | not measured | not measured | not measured |
| **A film to the lever's 5 V wire** (both cables damaged, or liquid inside the case) | 550 Ω to 2.2 kΩ: a false press | hides a press, or not measured | hides a press, or not measured |
| **The button's wire on the lever's position wire** | a false press with the lever at 33 to 58 % | at 13 to 20 % | at 8 to 33 % |
| **Parts** | a switch that has a normally closed contact (many have both; ours is not picked yet). The same 732 Ω and 5.9 kΩ, soldered **on the contact's own terminals** | R908 5.76 kΩ, R909 1.0 kΩ, R910 2.0 kΩ (R907 stays 1.24 kΩ), 0603, 1 %. Same board, new parts list and order files | none |
| **What an experimenter would notice** | wet: presses go missing, or the button shows "not measured"; the animal seems to stop pressing. A bad contact: the button **stays pressed**, plain to see. | wet: now and then a false press, more often "not measured". A slightly worn contact shows "not measured" or misses presses sooner than today | wet: presses that nobody made, one held for as long as the film lasts or several while it dries, and nothing on the console says why |

In all three, the two cables with their own shields (parts.md, "The two booth cables") keep the last two wire faults out, and since the two sockets no
plug holds both wires; and the plug and the switch are to be sealed. **Do not combine (a) and (b):** with (b)'s thresholds, 210 Ω more in a closed contact would leave (a)'s rest.

## Where it was applied

- Firmware: `firmware/hub/src/record.rs`, `booth`, one line. The link's words are as before: bit 1 set is still "pressed", bit 9 still "not measured", no golden case changed.
- **A lost signal is still never a press.** A press is given only while `BUTTON_FAULT_N` is high in the record before the sample, in it and in the one after. A broken wire
  stands on the pressed side now, so that line alone makes the difference: it falls 2.8 to 4.4 µs after the break (simulated), before the next record, 6.67 µs later. A missing record is
  stored as all zeros, so its fault line reads low. A plug that is out opens its presence pin too.
- The simulation (`booth.cir`): the contact closed at rest, with two wet films and the button's plug pulled added.
- The documents: design §5.6 and §11, parts.md, the runbook's steps 0.3, 5.6 and 5.13.
- The tests: `firmware/hub/tests/hub_fw.rs` fails if the firmware and these documents disagree on which level is a press; `tests/test_hardware_docs.py` repeats the sums.
