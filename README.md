[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/gwyntel/muse-honcho-backfill)

# muse-honcho-backfill

Load your [Muse](https://muse.ai) agent data exports into [Honcho](https://github.com/plastic-labs/honcho) (self-hosted, by Plastic Labs) so your whole chat history becomes long-term memory — backdated to the original timestamps, one Honcho session per conversation.

## Why

Muse is great in the moment, but its memory lives in per-chat context. Honcho is persistent memory that survives nuked chat windows. A weekly export + this loader keeps Honcho's picture of you and your projects complete without you having to log anything by hand.

## How it works

1. **Export** (weekly): Muse app → Settings → Data Controls → "Download your agent data". You get a zip (or folder) containing one `.txt` transcript per conversation plus your workspace files.
2. **Run**: `python scripts/backfill.py path/to/export`
3. The loader parses each transcript into messages, splits it into **episodes** (a gap of 4+ hours between messages starts a new episode — see "Sessions" below), and loads messages oldest-first in batches of 100 — each with its original UTC timestamp (`created_at`), so history lands backdated, not "everything happened today".
4. Re-running is safe: a state file records every loaded message hash, so weekly uploads only append what's new. Zero duplicates.

## Setup

```bash
pip install -r requirements.txt
export HONCHO_BASE_URL="http://localhost:8000"   # your Honcho
# export HONCHO_API_KEY="..."                     # only if your Honcho needs one
python scripts/backfill.py ~/Downloads/'EYI Package_10-06-2026_1791319307.zip' \
  --workspace my-workspace --user-peer me --agent-peer muse
```

If your Honcho is only reachable through a proxy:

```bash
export HONCHO_HTTP_PROXY="http://proxy:3128" HONCHO_HTTPS_PROXY="http://proxy:3128"
```

## What lands in Honcho

- **Sessions**: the export does **not** delineate side chats from the main chat (verified: one transcript, everything chronological, manifest marks every turn `channels=["main"]`). Two signals combine: **heart markers** and **time gaps**. Every assistant reply in a side chat ends with `[<heart>] [side]` (e.g. `[💚] [side]`) — the parser reads the heart and starts a new episode on heart changes, so a side chat opened mid-flow still gets its own session. A gap of ≥4 hours (tunable via `--gap-hours`) between consecutive messages also starts a new episode. Sessions are named `muse-<slug>-side-<color>-<yyyymmdd>-<hhmm>` (or `muse-<slug>-<yyyymmdd>-<hhmm>` for main), tagged with the `muse-export` scope; metadata carries conversation title, source file, episode start/end, and heart.
  - Known limitation: user messages are attributed to the next reply's chat, so back-to-back user messages from different chats with no reply between them can misattribute (rare).
- **Peers**: your user peer + agent peer (defaults `gwyneth`/`muse` — override with `--user-peer` / `--agent-peer`), both added to every session.
- **Messages**: `You` → user peer, `Muse AI` → agent peer. Chat-widget placeholders (`[[hatch_widget:…]]`) are stripped; empty turns (tool/background activity with no chat text — about half of all turns) load as `[no message text in export]` placeholders so the true turn order survives; messages over the 25k-char Honcho cap are truncated with a note in metadata.

## Verifying an import

"Do not duplicate" is checked against Honcho, not against arithmetic on the
loader's own output. The state file keeps each session's message ids as a
**set**, so two content-identical messages (same `msg_id`) collapse into one
ledger entry while Honcho keeps every copy it was sent — a conversation that
repeats a line verbatim will always show `+N messages` against a smaller hash
delta, and that is not an error.

Read the sessions back instead, after a run, with the loader's stdout captured:

```bash
python scripts/backfill.py "$EXPORT" --workspace my-workspace > backfill.out
python -m muse_export.verify data/state.json \
  --workspace my-workspace --changed backfill.out
```

Every session the run appended to must hold **at least** the messages the
ledger says it has loaded. Equal is normal; more is the surplus case above;
**fewer is the failure** — messages reported as loaded never landed. A session
the capture names but the state file has no ledger entry for (or an entry whose
`loaded` is missing, empty, or not a list) is a failure too, not a pass: with
nothing to compare against, any count would satisfy the check, and that is what
a wrong, empty, or other-workspace state file looks like. A capture holding
several runs is merged per session, not counted twice.

`--limit N` checks only the first N changed sessions; the summary line then
says `N of M changed session(s)` instead of reading like a full pass.

Exit status:

- `0` — every checked session reads back at or above the ledger
- `1` — verification problem: a shortfall, a session with no ledger entry, or a
  read-back that errored
- `2` — usage error (bad flag or value)
- `3` — nothing was appended, so there was nothing to verify (a no-op run,
  deliberately not the same code as a pass)
- `4` — input problem: the state or capture file could not be read or decoded as
  UTF-8, or a Honcho client could not be built from the environment

## Identity gate — refuse a wrong-account login

`muse-cli status` exits 0 for whichever muse.ai account the saved `hatch_sess`
cookie belongs to. A machine can hold two accounts at once (two Chrome
profiles; `muse-cli auth export` may pick either), and both give a working
login — so a gate that only asks "does the login work?" passes for both. An
export behind such a gate can quietly load *another account's* conversation
under your peers.

The status payload names the account: `vm_id` (one per agent VMs) and
`identity.name`. Compare `vm_id` with the expected agent's before exporting:

```python
from muse_export.identity import check_identity

problem = check_identity(status, expected_vm_id="76695594-4f5a-4a37-81ff-33e082a70916",
                         expected_name="Prism")
if problem:          # e.g. "wrong muse.ai account: vm_id a379… (Eevee) — expected 76695594-… (Prism)"
    raise SystemExit(problem)   # skip the export; tell the operator to re-export the right profile
```

`None` means the login is the expected agent. An empty `expected_vm_id`, a
payload without `vm_id`, or a different `vm_id` all return a refusal string.
Read the expected `vm_id` once from a known-good `muse-cli status`; it is
stable for the life of the agent and belongs beside the cookie path, not
inside the cookie file.

## Tests and privacy

Run `python tests/test_parse.py`, `python tests/test_verify.py`,
`python tests/test_identity.py`, and `python tests/test_synthetic_export.py`
locally; GitHub Actions runs all four
on pushes and pull requests. The synthetic-export test builds a ZIP in a
temporary directory with one transcript, a manifest, and a workspace text
file, then runs the parser, loader, and read-back verifier against an in-memory
Honcho stand-in. It checks heart-based side chats, a time gap, multiline text,
widget stripping, an empty turn, timestamp preservation, a repeated message,
rerun idempotence, and a simulated remote shortfall. It needs no credentials,
network, or persistent test ZIP.

The test transcript is **entirely invented**. Only the export layout and
structural patterns were inspected from a real sample; none of its messages,
identifiers, timestamps, filenames, or workspace artifacts were copied. A real
export contains your actual conversations: **never commit it.** The loader
reads from wherever you point it, and its state file defaults to `data/`
(gitignored). The older parser fixture is hand-written too.

## License

[Mutualist License v1.2](LICENSE) (MutuaL-1.2).
