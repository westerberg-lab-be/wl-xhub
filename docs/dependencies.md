# Dependencies

Software this repository needs that the lab does not write, one line each, under the dependency rule
(`CLAUDE.md`): the reason is also given where the dependency is declared, and each has a `third_party`
entry in `wl.yaml`. A license is read from the project's own files, with the date it was read; one not
read is marked UNVERIFIED. A copyleft or closed license needs the PI's yes before it enters.

Files copied from another project are listed under "Copied files" with the project's license; each is
also declared under `tools:` in `wl.yaml` with `forked_from` at the full commit copied.

| Dependency | Version | Declared in | Why | License (read from, date) |
|---|---|---|---|---|
| Rust (rustc, cargo, `core`) | `1.100.0` | `rust-toolchain.toml` | The firmware and its host tests; one compiler for CI, every builder and the image | Apache-2.0 OR MIT for the toolchain and the standard library compiled into the firmware; a few library parts carry other permissive licenses (Unicode-3.0, BSD-2-Clause, Apache-2.0 WITH LLVM-exception, Unlicense OR MIT). Read from the toolchain's own `share/doc/rust/COPYRIGHT.html` and `COPYRIGHT-library.html`, 2026-12-19. The toolchain's source tree also holds copyleft parts (its `src/gcc`, GPL-3.0-or-later), which this repository neither builds nor links. |
| Python | `>=3.11` | `pyproject.toml` | Tools, the link's independent reference, the tests; nothing on the hub | PSF-2.0 (Python Software Foundation License Version 2), read from the distribution's `LICENSE.txt`, 2026-12-19 |
| pytest | any | `pyproject.toml`, the `dev` extra | Runs the Python tests | MIT, read from pytest 9.0.2's own `LICENSE` (in its installed `dist-info`), 2026-12-19 |

## Copied files

None yet.
