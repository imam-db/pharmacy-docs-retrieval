"""The held-out split is run once. This is where "once" is kept (spec §7, §11).

A held-out run first claims its name in a ledger file that is committed with the results. A second
run under the same name is refused: a number that could be re-rolled until it looks good is not a
held-out number. The claim is written before the first question is asked, so a run that crashed
half-way has still used its turn; what happened then is written up, not repeated.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

LEDGER = Path(__file__).resolve().parent / "heldout_ledger.json"
HELD_OUT = "test"


class HeldOutError(Exception):
    pass


def used(path: Path = LEDGER) -> list[dict[str, str]]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def claim(what: str, path: Path = LEDGER, **details: object) -> None:
    """Record that `what` is being run on the held-out split; refuse if it was run before."""
    entries = used(path)
    before = next((e for e in entries if e["what"] == what), None)
    if before:
        raise HeldOutError(
            f"{what} was already run on the held-out split at {before['at']}. It is run once; "
            "report that run, with whatever went wrong in it."
        )
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    entries.append({"what": what, "at": stamp, **{k: str(v) for k, v in details.items()}})
    path.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8", newline="\n")


def check_request(split: str, confirmed: bool, *, partial: bool, peeking: str = "") -> None:
    """The rules a command must pass before it touches the held-out split."""
    if split != HELD_OUT:
        if confirmed:
            raise HeldOutError("--held-out goes with --split test only")
        return
    if not confirmed:
        raise HeldOutError("the test split is the held-out set: it is run once, with --held-out")
    if partial:
        raise HeldOutError("the held-out split is run whole: no --ids and no --limit")
    if peeking:
        raise HeldOutError(f"{peeking} is not available on the held-out split")
