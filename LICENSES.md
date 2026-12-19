# Licenses

Two licenses, the PI's choice (2026-12-19, "wl-xhub, public").

| What | License | Text |
|---|---|---|
| The board's design files: everything under `hardware/` except code, that is KiCad schematics, boards, symbols, footprints and 3D models made here, the fabrication outputs, bills of materials, and the case's drawings | CERN Open Hardware Licence Version 2, Permissive (SPDX `CERN-OHL-P-2.0`) | `LICENSE-HARDWARE` |
| Everything else: firmware (`firmware/`), tools (`tools/`), tests, the programs that generate the board's files (`hardware/gen/`), and the documentation | Apache License 2.0 (SPDX `Apache-2.0`) | `LICENSE` |

A file that says otherwise in its own header follows its header. A file copied from another project
keeps that project's license, named where the copy is declared (`wl.yaml`, `tools:`), and in
`docs/dependencies.md` once that file exists.

`LICENSE-HARDWARE` is the licence text as published by SPDX's license-list-data
(`text/CERN-OHL-P-2.0.txt`, read 2026-12-19), unmodified.
