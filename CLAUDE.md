# Working conventions — wl-xhub

These conventions bind every session (human- or AI-driven) working in this repository. They are the
lab's (wl-xcon's `CLAUDE.md`), as they apply to a board and its firmware.

## Read order before touching anything
1. `docs/CHECKPOINT.md` — where the build is, what is next, and what to read. Believe it.
2. `docs/backlog.md` — what is open, one line each.
3. The design, `docs/superpowers/specs/2026-12-19-wl-xhub-design.md`, and the plan it names (the plan's
   header, then your task). **§8 of the design is the one source of the link format.**
4. `docs/decisions.md` — what the PI decided.
5. Before any KiCad work: wl-shook's `docs/lessons-for-future-projects.md` (§0 to §2a at least). Its
   checks that could not fail are the ones this board will meet too.

## The link format is shared
- The sync box's board (wl-sync) decodes what this hub sends. The format is changed only by a new
  version in the design's §8, agreed with wl-sync first; its golden files change with it, never alone.
- `LINK_BAUD` is a named constant in both firmwares. The 12.5 MBd fallback is a one-line change at each
  end, never a second format.

## Hardware
- **Agents never order and never contact a vendor.** Boards are made by PCBWay, 5 boards with 1
  assembled (the lab standard); the PI chooses when and orders. Fab outputs are prepared, not sent.
- **A part is read from its maker's data sheet before it enters a generator,** with the page and the date
  read. A fact the design marks UNVERIFIED stays so until it is read.
- **The arbiter is the independent checker, not the tool's own report.** ERC and DRC by `kicad-cli`;
  a parser that finds nothing is a parser failure until shown otherwise.
- **The symbol is not the part.** Once a part number exists, check the symbol's pins against the
  footprint's pads and the data sheet, and test the pairing, not just the net.
- **No light toward the animal, no mains, no USB cable during a session** (design §2, §10).

## Rules
- **US English** everywhere (code, docs, comments).
- **This repository is public.** No home paths, personal names, e-mail addresses, vendor contacts,
  machine names or private details of the lab in any file.
- **No timing, noise or precision claim without a measurement.** Every speed, latency and noise figure
  in the design is a TARGET or ARITH. A number for this hub comes from a script in `tools/`, with its
  record under `docs/measurements/`, and says which unit and which instruments made it. Literature and
  data-sheet numbers carry their source and the date read.
- **A value that is not known is never sent as known.** "Not measured" (`0x8000`) always carries its
  reason; a real sample is never sent as `0x8000`.
- **Real-time code is compiled** (the lab's rule): the firmware is Rust. Python is for tools, reference
  implementations and tests.
- **Sim first.** New firmware ships with a host test against the simulated link. Nothing merges red.
- **Hot-path discipline.** From the tick to the sent frame: no allocation, no logging, no lock another
  core can hold, no unbounded loop.
- **Prove a test can fail.** Break the code, see the test name the fault, put it back; `cargo mutants`
  on a new module. Read the output, not the exit code.
- **A safety component ships with its consumer, or its absence fails.** Missing wiring refuses to
  build or start; it never does nothing quietly. Test the path, not the piece.
- **No welfare-critical function.** The hub carries no reward, fluid or stimulation. A change that would
  make it part of one is a new design and a welfare review, asked of the PI first.
- **Dependency policy.** A new dependency needs a one-line reason where it is declared, a
  `third_party` entry in `wl.yaml`, and a line in `docs/dependencies.md` with its license read from
  the project's own files and the date (otherwise UNVERIFIED). A copyleft or closed license needs the
  PI's yes.
- **No fabrication.** A fact about outside software or hardware is read from the maker's own page and
  cited with a date, or marked UNVERIFIED.
- **Cite the library for science-facing choices** (wl-xcon's `docs/references/library.bib`).
- **Read the neighboring repository's source before specifying against it.** Change nothing there:
  write what we need in `docs/asks/`.
- **Ask, do not file.** A decision that is science-facing, animal-facing or expensive to get wrong
  goes to the PI as a question when it arises. `docs/decisions.md` records the answer.
- **What is open lives in `docs/backlog.md`, one line per item** (`XH-NNN`). Closing one removes its
  line in the commit that does the work ("closes XH-007").
- **Leave the repository resumable.** A session ends by rewriting `docs/CHECKPOINT.md` in place, one
  page.
- **The lab's colors, by hex, never by word.** Navy `#030711`, magenta `#C9187B` (one accent per
  surface), teal `#12A5A1` (`#0A6E6B` on paper), paper `#FAF8F3`, ink `#16202E`, quiet gray `#55606F`
  (captions), hairline `#8894A6` (rules only). Silkscreen art comes from wl-style's outlined lockups.
- **Polished visuals only** (the PI): no overlapping or clipped text anywhere shown, silkscreen included.

## Branches and commits
The design and the plan are on `main`. Later work builds on a branch, and `main` moves only on the
PI's merge, by name, after review and a clean full check. Imperative subject line; the body explains
why when it is not obvious. The history is part of the lab record.
