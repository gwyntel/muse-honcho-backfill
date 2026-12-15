"""Read-back verification tests — fake client, no network, no real exports."""
import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import muse_export.verify as V
from muse_export.verify import (
    changed_sessions,
    describe,
    verify,
)


class FakeClient:
    """Stands in for muse_export.honcho.Honcho; counts only."""

    def __init__(self, counts: dict):
        self.counts = counts
        self.calls: list[str] = []

    def count_messages(self, session_id: str) -> int:
        self.calls.append(session_id)
        value = self.counts[session_id]
        if isinstance(value, Exception):
            raise value
        return value


STATE = {
    "muse-a-20261201-0118": {"loaded": ["h1", "h2", "h3"]},
    "muse-b-20261202-1615": {"loaded": ["h4"]},
}

CAPTURE = "muse-a-20261201-0118: +3 messages\n"


@contextlib.contextmanager
def patched_honcho(counts: dict):
    """Swap the real client for FakeClient so main() never touches the network."""
    real = V.Honcho
    V.Honcho = lambda workspace=None: FakeClient(counts)
    try:
        yield
    finally:
        V.Honcho = real


def run_main(counts: dict, capture: str | None = CAPTURE, state: dict = STATE,
             state_raw=None, extra: tuple = (),
             state_bytes: bytes | None = None,
             capture_bytes: bytes | None = None) -> tuple[int, str]:
    """Invoke main() against temp files. Returns ``(exit code, stdout)``.

    ``capture=None`` and ``state_raw=False`` mean "do not write that file", so
    the unreadable-input paths can be exercised. ``state_bytes`` /
    ``capture_bytes`` write non-UTF-8 files for the decode paths.
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        state_path, capture_path = tmp / "state.json", tmp / "backfill.out"
        if state_bytes is not None:
            state_path.write_bytes(state_bytes)
        elif state_raw is None:
            state_path.write_text(json.dumps(state))
        elif state_raw is not False:
            state_path.write_text(state_raw)
        if capture_bytes is not None:
            capture_path.write_bytes(capture_bytes)
        elif capture is not None:
            capture_path.write_text(capture)
        argv = [str(state_path), "--workspace", "w",
                "--changed", str(capture_path), *extra]
        out = io.StringIO()
        with patched_honcho(counts), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            try:
                rc = V.main(argv)
            except SystemExit as e:  # argparse usage errors
                rc = e.code if isinstance(e.code, int) else 1
        return rc, out.getvalue()


def test_changed_sessions_reads_only_appended_lines():
    out = (
        "parsed 1 conversation(s), 9 messages\n"
        "muse-a-20261201-0118: +3 messages\n"
        "muse-b-20261202-1615: up to date (1 loaded)\n"
        "muse-c-20261203-0930: +0 messages\n"
        "done.\n"
    )
    assert changed_sessions(out) == [("muse-a-20261201-0118", 3)]


def test_changed_sessions_merges_repeated_runs_of_one_session():
    # two runs appended to the same capture file; the ledger accumulated too
    out = (
        "muse-a-20261201-0118: +2 messages\n"
        "muse-b-20261202-1615: +1 messages\n"
        "muse-a-20261201-0118: +3 messages\n"
    )
    assert changed_sessions(out) == [
        ("muse-a-20261201-0118", 5),
        ("muse-b-20261202-1615", 1),
    ]


def test_equal_counts_pass():
    ok, surplus, problems, checked = verify(
        STATE, FakeClient({"muse-a-20261201-0118": 3}),
        [("muse-a-20261201-0118", 3)])
    assert (ok, surplus, problems, checked) == (1, 0, [], 1)


def test_surplus_is_the_collapse_case_not_a_failure():
    # a content-identical msg_id collapsed in the ledger; Honcho kept both copies
    ok, surplus, problems, _ = verify(
        STATE, FakeClient({"muse-a-20261201-0118": 4}),
        [("muse-a-20261201-0118", 3)])
    assert problems == []
    assert (ok, surplus) == (1, 1)


def test_shortfall_fails_and_names_the_session():
    ok, surplus, problems, _ = verify(
        STATE, FakeClient({"muse-a-20261201-0118": 2}),
        [("muse-a-20261201-0118", 3)])
    assert (ok, surplus) == (0, 0)
    assert len(problems) == 1
    assert "SHORTFALL" in problems[0]
    assert "muse-a-20261201-0118" in problems[0]


def test_read_back_error_is_reported_not_raised():
    ok, _, problems, _ = verify(
        STATE, FakeClient({"muse-a-20261201-0118": RuntimeError("boom")}),
        [("muse-a-20261201-0118", 1)])
    assert ok == 0
    assert "read-back failed" in problems[0]


def test_limit_caps_checks_and_untouched_sessions_are_never_read():
    client = FakeClient({"muse-a-20261201-0118": 3,
                         "muse-b-20261202-1615": 1})
    changed = [("muse-a-20261201-0118", 3), ("muse-b-20261202-1615", 1)]
    ok, _, problems, checked = verify(STATE, client, changed, limit=1)
    assert (ok, problems, checked) == (1, [], 1)
    assert client.calls == ["muse-a-20261201-0118"]


def test_session_absent_from_the_ledger_is_a_problem_not_a_pass():
    # the review's hole: want would be 0, so any count passed vacuously
    client = FakeClient({"muse-ghost-20261204-1010": 999})
    ok, surplus, problems, _ = verify(
        {}, client, [("muse-ghost-20261204-1010", 5)])
    assert (ok, surplus) == (0, 0)
    assert len(problems) == 1
    assert "NOT IN STATE" in problems[0]
    assert "muse-ghost-20261204-1010" in problems[0]


def test_empty_ledger_entry_is_a_problem_too():
    # present but nothing loaded: same vacuous pass, so same verdict
    ok, surplus, problems, _ = verify(
        {"muse-a-20261201-0118": {"loaded": []}},
        FakeClient({"muse-a-20261201-0118": 999}),
        [("muse-a-20261201-0118", 5)])
    assert (ok, surplus) == (0, 0)
    assert "EMPTY OR CORRUPT LEDGER" in problems[0]


def test_non_list_loaded_is_named_not_a_pass_or_a_traceback():
    # len("abc") == 3 would pass against any count; len(5) would raise TypeError
    for bad in ("abc", "", 5, {"h1": "h2"}):
        ok, surplus, problems, _ = verify(
            {"muse-a-20261201-0118": {"loaded": bad}},
            FakeClient({"muse-a-20261201-0118": 999}),
            [("muse-a-20261201-0118", 5)])
        assert (ok, surplus) == (0, 0), bad
        assert len(problems) == 1 and "EMPTY OR CORRUPT LEDGER" in problems[0], bad


def test_state_entry_that_is_not_a_dict_is_named_too():
    ok, surplus, problems, _ = verify(
        {"muse-a-20261201-0118": "nope"},
        FakeClient({"muse-a-20261201-0118": 999}),
        [("muse-a-20261201-0118", 5)])
    assert (ok, surplus) == (0, 0)
    assert "EMPTY OR CORRUPT LEDGER" in problems[0]


def test_negative_and_zero_limit_raise():
    for bad in (-1, 0):
        try:
            verify(STATE, FakeClient({}), [("muse-a-20261201-0118", 3)],
                   limit=bad)
        except ValueError as e:
            assert "limit must be >= 1" in str(e)
        else:
            raise AssertionError(f"limit={bad} did not raise")


def test_describe_mentions_surplus_only_when_present():
    assert "more message" not in describe(0, 2)
    assert "more message" in describe(1, 2)


def test_describe_does_not_assert_a_cause_it_did_not_prove():
    # a repeated msg_id and a pre-existing message look identical from here
    line = describe(1, 2)
    assert "collapse" not in line
    assert "expected, not a failure" in line


def test_describe_says_how_many_were_checked_when_partial():
    full = describe(0, 2, 2)
    assert "2 changed session(s)" in full
    assert " of " not in full
    partial = describe(0, 5, 100)
    assert "5 of 100 changed session(s)" in partial


def test_main_exit_zero_on_a_clean_run():
    rc, out = run_main({"muse-a-20261201-0118": 3})
    assert rc == 0
    assert "1 changed session(s) read back" in out


def test_main_exit_one_on_a_mismatch():
    rc, out = run_main({"muse-a-20261201-0118": 2})
    assert rc == 1
    assert "SHORTFALL" in out
    assert "0 of 1 checked session(s) at or above the ledger, 1 with problems" in out


def test_main_exit_one_when_the_capture_names_an_unknown_session():
    rc, out = run_main(
        {"muse-ghost-20261204-1010": 999},
        capture="muse-ghost-20261204-1010: +5 messages\n")
    assert rc == 1
    assert "NOT IN STATE" in out


def test_main_rejects_a_limit_below_one():
    for bad in ("-1", "0"):
        rc, out = run_main({"muse-a-20261201-0118": 3}, extra=("--limit", bad))
        assert rc == 2
        assert f"--limit must be >= 1, got {bad}" in out


def test_main_exit_three_when_nothing_was_appended():
    rc, out = run_main({}, capture="muse-a-20261201-0118: up to date (3 loaded)\n")
    assert rc == 3
    assert "nothing to verify" in out


def test_main_partial_run_says_so_in_the_success_line():
    state = {f"muse-x-2026120{i}-0000": {"loaded": ["h"]} for i in range(1, 6)}
    capture = "".join(f"muse-x-2026120{i}-0000: +1 messages\n"
                      for i in range(1, 6))
    rc, out = run_main({k: 1 for k in state}, capture=capture, state=state,
                       extra=("--limit", "2"))
    assert rc == 0
    assert "2 of 5 changed session(s)" in out


def test_main_exit_four_on_unreadable_state():
    rc, out = run_main({}, state_raw=False)
    assert rc == 4
    assert "cannot read state file" in out

    rc, out = run_main({}, state_raw="{not json")
    assert rc == 4
    assert "not valid JSON" in out

    rc, out = run_main({}, state_raw="[1, 2, 3]")
    assert rc == 4
    assert "is not a JSON object" in out


def test_main_exit_four_on_unreadable_capture():
    rc, out = run_main({}, capture=None)
    assert rc == 4
    assert "cannot read capture" in out


def test_main_exit_four_on_non_utf8_state():
    # \xff\xfe is neither OSError nor JSONDecodeError: it used to traceback
    # and exit 1, which README defines as "a verification problem"
    rc, out = run_main({}, state_bytes=b"\xff\xfe\x00not utf-8")
    assert rc == 4
    assert "is not UTF-8 text" in out


def test_main_exit_four_on_non_utf8_capture():
    rc, out = run_main({}, capture_bytes=b"\xff\xfe\x00not utf-8")
    assert rc == 4
    assert "is not UTF-8 text" in out


def test_main_exit_one_on_a_corrupt_ledger_entry():
    rc, out = run_main({"muse-a-20261201-0118": 999},
                       state={"muse-a-20261201-0118": {"loaded": "abc"}})
    assert rc == 1
    assert "EMPTY OR CORRUPT LEDGER" in out


if __name__ == "__main__":
    # run every test_* in this module so a new test can never be left unrun
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all verify tests passed")
