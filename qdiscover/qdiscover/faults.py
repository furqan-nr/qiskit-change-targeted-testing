"""The development fault set: every fault of registrations R3, R4 and R5 (138 reverted historical fixes).

The records are read from the archived repositories, not copied:

- R3: ``furqan-nr/cart`` at the registered commit, file ``r3/faults.json`` (base 2.6.1)
- R4: ``furqan-nr/06_r4_repo``, file ``selection/pools.json`` (pools B on 2.6.1, C24 on 1.4.6, A231 on 2.3.1)
- R5: ``furqan-nr/06_r4_repo``, file ``data/pools_r5.json`` (nine bases)

Only identifiers, commits, dates, bases and file paths are loaded. These faults are openly labelled as
development faults and may be used for design.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

R4_BASES = {"B": "2.6.1", "C24": "1.4.6", "A231": "2.3.1"}


@dataclass(frozen=True)
class Fault:
    id: str
    commit: str
    registration: str
    pool: str
    base: str
    date: str | None = None
    rust: bool | None = None

    def to_json(self) -> dict:
        return asdict(self)


def load_development_faults(r4_repo: str | Path, cart_repo: str | Path) -> list[Fault]:
    r4_repo, cart_repo = Path(r4_repo), Path(cart_repo)
    out: list[Fault] = []
    r3 = json.loads((cart_repo / "r3" / "faults.json").read_text())
    for c in r3["faults"]:
        out.append(Fault(c["id"], c["commit"], "R3", "R3", r3.get("qiskit", "2.6.1"), c.get("date"), c.get("rust")))
    r4 = json.loads((r4_repo / "selection" / "pools.json").read_text())["pools"]
    for pool, lst in r4.items():
        for c in lst:
            out.append(Fault(c["id"], c["commit"], "R4", pool, R4_BASES[pool], c.get("date"), c.get("rust")))
    r5 = json.loads((r4_repo / "data" / "pools_r5.json").read_text())
    for base, v in r5.items():
        for c in v["faults"]:
            out.append(Fault(c["id"], c["commit"], "R5", f"R5_{base}", base, c.get("date"), c.get("rust")))
    keys = [(f.registration, f.id) for f in out]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate fault records")
    return out
