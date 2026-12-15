"""Read-back verification tests — fake client, no network, no real exports."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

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


def test_changed_sessions_reads_only_appended_lines():
    out = (
        "parsed 1 conversation(s), 9 messages\n"
        "muse-a-20261201-0118: +3 messages\n"
        "muse-b-20261202-1615: up to date (1 loaded)\n"
        "muse-c-20261203-0930: +0 messages\n"
        "done.\n"
    )
    assert changed_sessions(out) == [("muse-a-20261201-0118", 3)]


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


def test_describe_mentions_collapses_only_when_present():
    assert "collapse" not in describe(2, 0, 2)
    assert "collapse" in describe(2, 1, 2)


if __name__ == "__main__":
    test_changed_sessions_reads_only_appended_lines()
    test_equal_counts_pass()
    test_surplus_is_the_collapse_case_not_a_failure()
    test_shortfall_fails_and_names_the_session()
    test_read_back_error_is_reported_not_raised()
    test_limit_caps_checks_and_untouched_sessions_are_never_read()
    test_describe_mentions_collapses_only_when_present()
    print("all verify tests passed")
