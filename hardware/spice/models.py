"""The SPICE models the benches use (Task 14): the makers' own where one exists and ngspice can read
it, and this repository's labeled stand-ins (`standins.lib`) where none does.

**The makers' models are not in this repository.** Texas Instruments' files say "(C) Copyright ...
Texas Instruments Incorporated. All rights reserved." with no grant to redistribute, and THAT
Corporation's download page provides its models "as a service to our customers" with no grant
either (both read 2026-12-19). So each is fetched from its maker at test time, held to the SHA-256
of the archive read on that date, and kept in `hardware/spice/models/fetched/`, which git ignores.
A maker that revises a file changes its hash: the fetch then fails, and the new file is read before
its hash is moved here.

    python3 hardware/spice/models.py          # fetch what is missing, check every hash

Each entry: the part on the hub, the maker's file and its own version line, the URL fetched, the
archive's SHA-256, the member used, and the date read. Where a maker publishes a model that cannot
be used, the reason is in `NOT_USED`, and the stand-in in `standins.lib` says what it models and
what it leaves out.
"""

from __future__ import annotations

import hashlib
import io
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
FETCHED = HERE / "models" / "fetched"
STANDINS = HERE / "standins.lib"
# A generic client name: no person, no address (the repository's public rule).
USER_AGENT = "wl-xmultitap-model-fetch"


@dataclass(frozen=True)
class MakerModel:
    key: str
    hub_part: str
    maker: str
    title: str
    version: str
    url: str
    sha256: str
    member: str
    subckt: str
    read: str


MAKER_MODELS = (
    MakerModel("opa197", "OPA2197 (each half)", "Texas Instruments", "OPAx197 PSpice Model, SBOMA34D (Rev. D)",
               "file header: 'Model Version: Final 1.3', 'Date: 23JUN2022', datasheet SBOS737C",
               "https://www.ti.com/lit/mo/sboma34d/sboma34d.zip",
               "9e55fcaa23d54cee025dda3fa9872b11c41c531f82e0802c2b93d51e943666e5", "OPAx197.LIB", "OPAx197",
               "2026-12-19"),
    MakerModel("that1512", "THAT 1512", "THAT Corporation", "THAT Macro Models, File Revision 05",
               "member header: '1512S08 Macromodel', 'Rev 01, JBL 5-10-17'",
               "https://thatcorp.com/wp-content/uploads/2020/11/THATMacroModels-Rev05.zip",
               "a5699cf253cbe2b063a03b2dd8cc2927fe1ab03903ed2f1bb9ae23a0e867733b", "1512_Macro_01.lib", "THAT1512",
               "2026-12-19"),
    MakerModel("tlv3501", "TLV3502 (each half)", "Texas Instruments",
               "TLV3501 and TLV3502 PSpice Model, SBOMBU5 (TI's E2E answer: the TLV3501 model stands for each "
               "TLV3502 channel, its shutdown pin held enabled)",
               "file header: 'Version 2.0', 'Date: 07/26/2021', datasheet SBOS321E",
               "https://www.ti.com/lit/mo/sbombu5/sbombu5.zip",
               "3f61b6eae05a5a734ee195160bfcc637fdd75a06c898f8fad15ca26a9b5d8e1e", "tlv3501.lib", "TLV3501",
               "2026-12-19"),
    MakerModel("tps7a4901", "TPS7A4901", "Texas Instruments", "TPS7A4901 Unencrypted PSpice Transient Model, SBVM528A",
               "file header: 'Model Version: Final 1.2', 'Date: 28FEB2017', datasheet SBVS121E",
               "https://www.ti.com/lit/mo/sbvm528a/sbvm528a.zip",
               "45e211bc72fea46f7fbc1c084c062873890cd85ac4db9dd4bd8b3bc1daf66c49", "TPS7A4901_TRANS.LIB",
               "TPS7A4901_TRANS", "2026-12-19"),
    MakerModel("tps7a3001", "TPS7A3001", "Texas Instruments", "TPS7A3001 Unencrypted PSpice Transient Model, SBVM664",
               "file header (read 2026-12-19); no revision letter on TI's page",
               "https://www.ti.com/lit/mo/sbvm664/sbvm664.zip",
               "68515515a49cef9beb0dd9087198929f9724677ebfa81236c51f6997805efa2e", "TPS7A3001_TRANS.LIB",
               "TPS7A3001_TRANS", "2026-12-19"),
)

# Makers' models that exist but are not used, and why (read 2026-12-19). Each part has a stand-in.
NOT_USED = {
    "LM74700-Q1": "TI's LM74700-Q1 PSpice Transient Model (SNOM667) is encrypted PSpice ($CDNENCSTART), "
                  "which ngspice cannot read",
    "TPS62913": "TI's TPS62913 PSpice Transient Model (SLVMDF8B) is encrypted PSpice ($CDNENCSTART_ADV2); its "
                "other model (SLVMDI9C) is for SIMPLIS",
    "TPS65131": "TI's product page lists no simulation model",
    "TPS7A2033": "TI's page lists only the adjustable TPS7A20's model (SBVM961), not the fixed 3.3 V part",
    "IRLML0030": "no model found on Infineon's pages by search (UNVERIFIED that none exists)",
    "ADS8588S": "TI's TINA-TI Transient Spice Model (SBAM312) is an encrypted TINA library; its IBIS model "
                "(SBAM310) is digital I/O only",
    "ESD2CAN24": "not searched for: the stand-in is the data sheet's capacitance and leakage, which is all a bench "
                 "below its 24 V stand-off sees",
    "1N4004GP, 1N4148W, DFLS140": "not searched for (XH-031, XH-023): generic stand-ins, reverse-biased in every bench",
    "HFBR-1414TZ": "not searched for: the stand-in is a diode fitted to the data sheet's forward voltage",
}


def path(m: MakerModel) -> Path:
    return FETCHED / m.key / m.member


def fetch(m: MakerModel) -> Path:
    """The model's file, fetched once and held to its archive's hash; raises if the maker's file
    is not the one read."""
    out = path(m)
    stamp = out.with_suffix(out.suffix + ".sha256")
    if out.exists() and stamp.exists() and stamp.read_text().strip() == m.sha256:
        return out
    req = urllib.request.Request(m.url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    got = hashlib.sha256(data).hexdigest()
    if got != m.sha256:
        raise RuntimeError(f"{m.url}: SHA-256 {got}, not the {m.sha256} read on {m.read}. "
                           "The maker's file changed: read it before moving the hash in models.py.")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if n.rsplit("/", 1)[-1] == m.member]
        if len(names) != 1:
            raise RuntimeError(f"{m.url}: {m.member} found {len(names)} times")
        body = z.read(names[0])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(body)
    stamp.write_text(m.sha256 + "\n")
    return out


def fetch_all() -> dict[str, Path]:
    return {m.key: fetch(m) for m in MAKER_MODELS}


if __name__ == "__main__":
    for key, p in fetch_all().items():
        print(f"{key}: {p.relative_to(HERE.parents[1])}")
    sys.exit(0)
