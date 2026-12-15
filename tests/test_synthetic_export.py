"""Exercise the export-to-ledger path with invented data in a Muse-shaped ZIP.

The real export was inspected for format and structural features only. No
message, filename, identifier, timestamp, or workspace artifact was copied.
"""
import contextlib
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from muse_export.parse import build_episodes, parse_export_zip
from muse_export.verify import changed_sessions, verify
from scripts import backfill

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_muse_export.txt"
TRANSCRIPT_NAME = "Conversation with Muse AI_04-18-2025_1744970400.txt"


def make_export(path: Path) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(TRANSCRIPT_NAME, FIXTURE.read_text(encoding="utf-8"))
        archive.writestr("manifest.json", '{"synthetic": true}')
        # Muse exports include workspace files, which are not chat transcripts.
        archive.writestr("workspace/goals/model-garden/files/notes.txt",
                         "Invented workspace artifact; not a chat message.\n")
    return path


class FakeHoncho:
    """Network-free stand-in: retain payloads so the read-back is independent."""
    def __init__(self, workspace):
        self.workspace = workspace
        self.sessions = {}
        self.peers = set()

    def ensure_peer(self, peer_id, metadata):
        self.peers.add(peer_id)

    def ensure_session(self, session_id, metadata, scopes):
        self.sessions.setdefault(session_id, {"messages": [], "metadata": metadata,
                                              "scopes": scopes})

    def add_peers(self, session_id, peer_ids):
        self.sessions[session_id]["peers"] = peer_ids

    def add_messages(self, session_id, messages):
        self.sessions[session_id]["messages"].extend(messages)

    def count_messages(self, session_id):
        return len(self.sessions[session_id]["messages"])


def run_loader(export: Path, state: Path, client: FakeHoncho) -> str:
    args = ["backfill.py", str(export), "--workspace", "synthetic-tests",
            "--user-peer", "fictional-gardener", "--agent-peer", "fictional-muse",
            "--state", str(state)]
    capture = io.StringIO()
    with patch.object(backfill, "Honcho", return_value=client), \
         patch.object(sys, "argv", args), contextlib.redirect_stdout(capture):
        assert backfill.main() == 0
    return capture.getvalue()


def test_muse_shaped_zip_ignores_workspace_text_and_parses_the_transcript():
    with tempfile.TemporaryDirectory() as tmp:
        convs = parse_export_zip(make_export(Path(tmp) / "synthetic.zip"))
    assert len(convs) == 1
    assert convs[0].name == "Conversation with Muse AI"
    assert convs[0].source_file == TRANSCRIPT_NAME
    messages = convs[0].messages
    assert len(messages) == 15
    assert messages[2].text == "The first shelf has ferns.\nThe second shelf has moss."
    assert "hatch_widget" not in messages[3].text
    assert messages[5].heart == messages[7].heart == "green"
    assert messages[5].text == "Let's make the kite blue."
    assert messages[12].heart == "on-fire"
    assert messages[10].text == ""  # Muse export includes empty turns.
    assert messages[13].msg_id == messages[14].msg_id  # Same timestamp + body.


def test_synthetic_export_reaches_honcho_once_and_readback_catches_shortfall():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        export = make_export(root / "synthetic.zip")
        state_path = root / "ledger.json"
        client = FakeHoncho("synthetic-tests")
        capture = run_loader(export, state_path, client)
        state = json.loads(state_path.read_text(encoding="utf-8"))
        changed = changed_sessions(capture)
        assert capture.endswith("done.\n")
        assert len(changed) == len(client.sessions) == len(state) == 5
        assert sum(len(s["messages"]) for s in client.sessions.values()) == 15
        assert sum(len(s["loaded"]) for s in state.values()) == 14
        assert any("content-identical msg_id collapse" in line
                   for line in capture.splitlines())
        assert all(s["peers"] == ["fictional-gardener", "fictional-muse"]
                   and s["scopes"] == ["muse-export"]
                   for s in client.sessions.values())
        assert all(m["content"] != "" and "hatch_widget" not in m["content"]
                   for s in client.sessions.values() for m in s["messages"])
        assert any(m["content"] == backfill.EMPTY_PLACEHOLDER
                   for s in client.sessions.values() for m in s["messages"])
        assert any(s["metadata"]["heart"] == "on-fire"
                   for s in client.sessions.values())
        timestamps = [m["created_at"] for s in client.sessions.values()
                      for m in s["messages"]]
        assert timestamps[0] == "2025-04-18T09:00:00+00:00"
        assert timestamps[-1] == "2025-04-18T14:02:00+00:00"
        assert timestamps[-2] == timestamps[-1]  # The repeated pair.
        assert all(ts.endswith("+00:00") for ts in timestamps)
        ok, surplus, problems, checked = verify(state, client, changed)
        assert (ok, surplus, problems, checked) == (5, 1, [], 5)

        # A second import of the same ZIP must be a no-op, even for the
        # content-identical pair whose hash collapsed in the ledger.
        second = run_loader(export, state_path, client)
        assert "up to date" in second
        assert changed_sessions(second) == []
        assert sum(len(s["messages"]) for s in client.sessions.values()) == 15
        assert state == json.loads(state_path.read_text(encoding="utf-8"))

        # The verifier checks the remote, not the loader's self-report.
        sid = changed[0][0]
        client.sessions[sid]["messages"].pop()
        _, _, problems, _ = verify(state, client, changed)
        assert len(problems) == 1 and sid in problems[0] and "SHORTFALL" in problems[0]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all synthetic-export tests passed")
