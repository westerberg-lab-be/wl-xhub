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
| serde_json | `1` (locked at 1.0.157) | `firmware/link/Cargo.toml` and `firmware/core/Cargo.toml`, `[dev-dependencies]` | Tests only, never in a firmware image: `firmware/link/tests/frame.rs` reads the golden files' JSON, `firmware/core/tests/unit.rs` the unit block's fixture | MIT OR Apache-2.0, read from the crate's `Cargo.toml` `license` field and its own `LICENSE-MIT` and `LICENSE-APACHE`, 2026-12-19 |
| itoa, memchr, serde_core, zmij | as `Cargo.lock` (1.0.19, 2.8.4, 1.0.230, 1.0.23) | pulled in by serde_json | serde_json's own dependencies, built for the tests only (`cargo tree -e normal,dev`) | itoa and serde_core MIT OR Apache-2.0; memchr Unlicense OR MIT; zmij MIT. Each read from the crate's `Cargo.toml` `license` field and its own license files (`LICENSE-MIT`, `LICENSE-APACHE`, `UNLICENSE`, `COPYING`), 2026-12-19. `Cargo.lock` also names serde, serde_derive, syn, quote, proc-macro2 and unicode-ident, which this build does not compile |
| libm | `0.2` (locked at 0.2.16) | `firmware/core/Cargo.toml` | In the firmware: `log10` and `round` for the ambient scale (design §5.5), which a `no_std` crate does not have; no dependencies of its own (`cargo tree -e normal,build`) | MIT, read from the crate's `Cargo.toml` `license` field and its own `LICENSE.txt`, 2026-12-19. That file says portions derive from musl libc and the CORE-MATH project under terms compatible with MIT, musl's math code being "licensed under extremely permissive terms" by its copyright holders. MIT asks that its notice go with every copy, and this one is compiled into the firmware image: the notice goes with the image when one is distributed (Task 16) |
| numpy | `==2.3.5` | `pyproject.toml`, the `dev` extra | Tools and tests only, never on the hub: `tools/design_fir.py` designs the mic FIR (design §6) and `tests/test_fir_design.py` recomputes its response. Pinned (2026-12-19) to the version that wrote `fir_coeffs.rs`, as is scipy, so another release cannot move a tap across a rounding boundary and fail `test_coeffs_are_current` on its own; also pinned in `ci.yml`. Both need Python `>=3.11` (their `Requires-Python`, read 2026-12-19) | BSD-3-Clause, read from numpy 2.3.5's own `LICENSE.txt` (in its installed `dist-info`), 2026-12-19. Libraries a PyPI wheel bundles beside it carry their own licenses, not read here (UNVERIFIED); nothing of numpy is distributed with the firmware |
| scipy | `==1.16.3` | `pyproject.toml`, the `dev` extra | `tools/design_fir.py` only: `scipy.signal.firls` designs the mic FIR whose rounded taps are committed in `firmware/core/src/fir_coeffs.rs`; only those integers reach the firmware | BSD-3-Clause, read from scipy 1.16.3's own `LICENSE.txt` (in its installed `dist-info`), 2026-12-19. Libraries a PyPI wheel bundles beside it carry their own licenses, not read here (UNVERIFIED); nothing of scipy is distributed with the firmware |
| pytest | any | `pyproject.toml`, the `dev` extra | Runs the Python tests | MIT, read from pytest 9.0.2's own `LICENSE` (in its installed `dist-info`), 2026-12-19 |

## Copied files

None yet.
