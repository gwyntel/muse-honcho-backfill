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
- more than the ledger — messages Honcho holds that the ledger's id set does
  not (a repeated ``msg_id``, or anything already in the session); expected,
  not a bug;
- fewer than the ledger — the real failure: messages reported as loaded never
  landed;
- no ledger entry at all — also a failure. With nothing to compare against,
  ``want`` would be 0 and any Honcho count would satisfy it, which is exactly
  what a wrong, empty, or other-workspace state file looks like.

Usage, from the repo root, with ``scripts/backfill.py``'s stdout captured::

    python -m muse_export.verify data/state.json --workspace muse \\
        --changed backfill.out [--limit N]

Exit status:

- 0 — every checked session reads back at or above the ledger;
- 1 — a verification problem: shortfall, no ledger entry, or a read-back that
  errored;
- 2 — usage error (argparse: unknown flag, bad value);
- 3 — the capture shows nothing was appended, so nothing was verified (a no-op
  run, deliberately not the same code as a pass);
- 4 — an input problem: the state or capture file could not be read or decoded
  as UTF-8, or a Honcho client could not be built from the environment.

``--limit N`` checks the first N changed sessions; the summary then says
``N of M`` instead of reading like a full pass.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from muse_export.honcho import Honcho

PLUS_LINE = re.compile(r"^(\S+): \+([0-9]+) messages$")

EXIT_VERIFIED = 0
EXIT_MISMATCH = 1
EXIT_NOTHING_APPENDED = 3
EXIT_INPUT = 4


def changed_sessions(backfill_stdout: str) -> list[tuple[str, int]]:
    """Sessions the run appended to, paired with the messages reported added.

    A capture file can hold several runs (two ``backfill.py`` invocations
    appended to the same file, e.g. a midday pass after a morning one). Those
    lines are merged per session id, keeping first-seen order: the ledger
    accumulates across runs too, so counting one session twice would inflate
    both the pass count and the surplus.
    """
    totals: dict[str, int] = {}
    for line in backfill_stdout.splitlines():
        m = PLUS_LINE.match(line.strip())
        if m:
            added = int(m.group(2))
            if added > 0:
                totals[m.group(1)] = totals.get(m.group(1), 0) + added
    return list(totals.items())


def verify(state: dict, client, changed: list[tuple[str, int]],
           limit: int | None = None) -> tuple[int, int, list[str], int]:
    """Read every changed session back from Honcho.

    Returns ``(ok, surplus, problems, checked)`` where ``surplus`` is the count
    of messages Honcho holds beyond the ledger and ``problems`` names each
    shortfall, unverifiable session, or unreadable read-back.
    """
    if limit is not None and limit < 1:
        raise ValueError(f"limit must be >= 1, got {limit}")

    targets = changed[:limit] if limit is not None else changed
    ok = surplus = 0
    problems: list[str] = []
    for sid, added in targets:
        entry = state.get(sid)
        if entry is None:
            problems.append(
                f"{sid}: NOT IN STATE — no ledger entry to verify against "
                f"(added {added}); wrong state file, or a run that never wrote it"
            )
            continue
        loaded = entry.get("loaded") if isinstance(entry, dict) else None
        if not isinstance(loaded, list) or not loaded:
            # A non-list ``loaded`` (a bare string, an int, a dict) is corrupt:
            # ``len("abc")`` is 3 and would pass against any Honcho count, and
            # ``len(5)`` would traceback out of here.
            problems.append(
                f"{sid}: EMPTY OR CORRUPT LEDGER — its state entry holds no "
                f"loaded message list to verify against (added {added})"
            )
            continue
        want = len(loaded)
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


def describe(surplus: int, checked: int,
             total: int | None = None) -> str:
    """One-line summary of a passing run.

    ``total`` is the number of changed sessions in the capture; pass it so a
    ``--limit`` run says ``N of M`` rather than reading like a full pass. On a
    passing run every checked session is at or above the ledger, so there is no
    separate pass count to report. The surplus clause lists the possible causes
    instead of asserting one: a repeated ``msg_id`` and messages this import did
    not load are indistinguishable from Honcho's side.
    """
    total = checked if total is None else total
    scope = (f"{checked} of {total} changed session(s)" if checked < total
             else f"{total} changed session(s)")
    note = f"{scope} read back from Honcho at or above the ledger"
    if surplus:
        note += (f"; Honcho holds {surplus} more message(s) than the ledger "
                 f"records (a repeated msg_id, or messages this import did not "
                 f"load — expected, not a failure)")
    return note


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Verify a Muse -> Honcho import by reading Honcho back.")
    ap.add_argument("state", help="the loader's state file (data/state.json)")
    ap.add_argument("--workspace", required=True, help="Honcho workspace id")
    ap.add_argument("--changed", required=True,
                    help="captured stdout of scripts/backfill.py")
    ap.add_argument("--limit", type=int, default=None,
                    help="check at most N changed sessions (default: all)")
    args = ap.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        ap.error(f"--limit must be >= 1, got {args.limit}")

    try:
        state = json.loads(Path(args.state).read_text(encoding="utf-8"))
    except OSError as e:
        print(f"verify: cannot read state file {args.state!r}: "
              f"{e.strerror or e}")
        return EXIT_INPUT
    except UnicodeDecodeError as e:
        print(f"verify: state file {args.state!r} is not UTF-8 text: {e}")
        return EXIT_INPUT
    except json.JSONDecodeError as e:
        print(f"verify: state file {args.state!r} is not valid JSON: {e}")
        return EXIT_INPUT
    if not isinstance(state, dict):
        print(f"verify: state file {args.state!r} is not a JSON object")
        return EXIT_INPUT

    try:
        capture = Path(args.changed).read_text(encoding="utf-8")
    except OSError as e:
        print(f"verify: cannot read capture {args.changed!r}: "
              f"{e.strerror or e}")
        return EXIT_INPUT
    except UnicodeDecodeError as e:
        print(f"verify: capture {args.changed!r} is not UTF-8 text: {e}")
        return EXIT_INPUT

    changed = changed_sessions(capture)
    if not changed:
        print("verify: no sessions were appended to — nothing to verify")
        return EXIT_NOTHING_APPENDED

    try:
        client = Honcho(workspace=args.workspace)
    except Exception as e:  # noqa: BLE001 - env/config problems must not traceback
        print(f"verify: cannot build a Honcho client for workspace "
              f"{args.workspace!r}: {type(e).__name__}: {e}")
        return EXIT_INPUT

    ok, surplus, problems, checked = verify(state, client, changed,
                                            limit=args.limit)
    total = len(changed)
    if problems:
        for p in problems:
            print(f"verify: MISMATCH {p}")
        print(f"verify: {ok} of {checked} checked session(s) at or above the "
              f"ledger, {len(problems)} with problems")
        if checked < total:
            print(f"verify: only {checked} of {total} changed session(s) were "
                  f"checked (--limit {args.limit})")
        return EXIT_MISMATCH

    print(f"verify: {describe(surplus, checked, total)}")
    return EXIT_VERIFIED


if __name__ == "__main__":
    raise SystemExit(main())
