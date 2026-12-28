"""Identity-gate tests — pure payloads, no network, no real accounts."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from muse_export.identity import check_identity, identity

PRISM = "76695594-4f5a-4a37-81ff-33e082a70916"
EEVEE = "a379d64b-7f4a-485e-b018-30ac2bcbb8bc"

PRISM_STATUS = {"vm_id": PRISM, "identity": {"name": "Prism"}}
EEVEE_STATUS = {"vm_id": EEVEE, "identity": {"name": "Eevee"}}


def test_identity_reads_vm_id_and_name():
    assert identity(PRISM_STATUS) == (PRISM, "Prism")


def test_identity_missing_fields_are_none():
    assert identity({}) == (None, None)
    assert identity({"vm_id": PRISM}) == (PRISM, None)
    assert identity({"identity": "not-a-dict"}) == (None, None)
    assert identity(None) == (None, None)


def test_check_identity_none_for_expected_account():
    assert check_identity(PRISM_STATUS, PRISM) is None


def test_check_identity_rejects_other_account():
    problem = check_identity(EEVEE_STATUS, PRISM)
    assert problem is not None
    assert "wrong muse.ai account" in problem
    assert EEVEE in problem and "(Eevee)" in problem
    assert PRISM in problem


def test_check_identity_names_the_expected_agent():
    problem = check_identity(EEVEE_STATUS, PRISM, expected_name="Prism")
    assert problem is not None
    assert f"{PRISM} (Prism)" in problem


def test_check_identity_rejects_payload_without_vm_id():
    problem = check_identity({"identity": {"name": "Prism"}}, PRISM)
    assert problem is not None
    assert "no vm_id" in problem


def test_check_identity_rejects_empty_expected_vm_id():
    assert check_identity(PRISM_STATUS, "") is not None
    assert check_identity(PRISM_STATUS, None) is not None


def test_check_identity_rejects_non_dict_payload():
    assert check_identity("not a dict", PRISM) is not None
    assert check_identity(None, PRISM) is not None


if __name__ == "__main__":
    # run every test_* in this module so a new test can never be left unrun
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all identity tests passed")
