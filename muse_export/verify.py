"""Read-back verification for a Muse -> Honcho backfill.

Counting is not a duplicate check. The state file records a *set* of message
ids per session, so two content-identical messages (same ``msg_id``, e.g. a
greeting repeated verbatim) collapse into one ledger entry while Honcho keeps
every copy it was sent. A gate written as "sum of ``+N messages`` == ledger
delta" therefore fails a perfectly good import the first time a conversation
repeats a line, and the failure arrives *after* the import already succeeded.

The only authoritative check is Honcho itself. After an import, every session
this run appended to must hold **at least** as many messages as the ledger says
it has loaded:

- equal — the normal case;
- more than the ledger — one or more ``msg_id`` collapses; expected, not a bug;
- fewer than the ledger — the real failure: messages reported as loaded never
  landed.

Usage, from the repo root, with ``scripts/backfill.py``'s stdout captured::

    python -m muse_export.verify data/state.json --workspace muse \\
        --changed backfill.out [--limit N]

Exit status: 0 every changed session reads back at or above the ledger, 1 on a
shortfall or unreadable session, 2 when the capture shows nothing was appended.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from muse_export.honcho import Honcho

PLUS_LINE = re.compile(r"^(\S+): \+([0-9]+) messages$")


def changed_sessions(backfill_stdout: str) -> list[tuple[str, int]]:
    """Sessions the run appended to, paired with the reported message count."""
    out: list[tuple[str, int]] = []
    for line in backfill_stdout.splitlines():
        m = PLUS_LINE.match(line.strip())
        if m and int(m.group(2)) > 0:
            out.append((m.group(1), int(m.group(2))))
    return out


def verify(state: dict, client, changed: list[tuple[str, int]],
           limit: int | None = None) -> tuple[int, int, list[str], int]:
    """Read every changed session back from Honcho.

    Returns ``(ok, surplus, problems, checked)`` where ``surplus`` is the count
    of messages Honcho holds beyond the ledger (``msg_id`` collapses) and
    ``problems`` names each shortfall or unreadable session.
    """
    targets = changed[:limit] if limit else changed
    ok = surplus = 0
    problems: list[str] = []
    for sid, added in targets:
        want = len(state.get(sid, {}).get("loaded", []))
        try:
            got = client.count_messages(sid)
        except Exception as e:  # noqa: BLE001 - any read-back error is a problem, not a crash
            problems.append(f"{sid}: read-back failed ({type(e).__name__}: {e})")
            continue
        if got < want:
            problems.append(
                f"{sid}: SHORTFALL — Honcho has {got}, ledger expects at least "
                f"{want} (added {added})"
            )
            continue
        ok += 1
        surplus += got - want
    return ok, surplus, problems, len(targets)


def describe(ok: int, surplus: int, checked: int) -> str:
    note = f"{ok} changed session(s) read back from Honcho at or above the ledger"
    if surplus:
        note += (f" (+{surplus} message(s) from content-identical msg_id "
                 f"collapses — expected, not duplicates)")
    return note


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Verify a Muse -> Honcho import by reading Honcho back.")
    ap.add_argument("state", help="the loader's state file (data/state.json)")
    ap.add_argument("--workspace", required=True, help="Honcho workspace id")
    ap.add_argument("--changed", required=True,
                    help="captured stdout of scripts/backfill.py")
    ap.add_argument("--limit", type=int, default=0,
                    help="check at most N changed sessions (default: all)")
    args = ap.parse_args(argv)

    state = json.loads(Path(args.state).read_text())
    changed = changed_sessions(Path(args.changed).read_text())
    if not changed:
        print("verify: no sessions were appended to")
        return 2

    client = Honcho(workspace=args.workspace)
    ok, surplus, problems, checked = verify(state, client, changed,
                                            limit=args.limit or None)
    if problems:
        for p in problems:
            print(f"verify: MISMATCH {p}")
        print(f"verify: {ok} of {checked} changed session(s) ok "
              f"before the failure")
        return 1

    print(f"verify: {describe(ok, surplus, checked)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
