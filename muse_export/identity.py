"""Identity gate: is this muse.ai login the agent you meant to export?

``muse-cli status`` exits 0 for whichever muse.ai account the ``hatch_sess``
cookie belongs to. A machine can hold two accounts logged in at once (two
Chrome profiles; ``muse-cli auth export`` may pick either), and both yield a
working login: "does the login work?" passes for both. A nightly export behind
such a gate would then load the *other* account's conversation under your
peers, and the ledger would record it as done.

The payload ``muse-cli status`` prints names the account: ``vm_id`` (the
agent VM id, one per account) and ``identity.name``. Compare ``vm_id`` with
the expected agent's before exporting — a wrong-account login must fail
loudly, not quietly export.

    from muse_export.identity import check_identity

    problem = check_identity(status, expected_vm_id="76695594-...")
    if problem:
        raise SystemExit(problem)

The expected ``vm_id`` is stable for the life of the agent: read it once from
a known-good ``muse-cli status`` and keep it beside the cookie path (not
inside the cookie file). ``expected_name`` is cosmetic for the error text —
compare ``vm_id`` only, because the display name can be renamed.
"""
from __future__ import annotations


def identity(status) -> tuple[str | None, str | None]:
    """Return ``(vm_id, name)`` from a ``muse-cli status`` payload.

    Missing or malformed fields come back as ``None``: the gate only compares,
    so a strange payload must not raise.
    """
    if not isinstance(status, dict):
        return None, None
    vm_id = status.get("vm_id")
    ident = status.get("identity")
    name = ident.get("name") if isinstance(ident, dict) else None
    return (vm_id if isinstance(vm_id, str) and vm_id else None,
            name if isinstance(name, str) and name else None)


def check_identity(status, expected_vm_id: str | None,
                   expected_name: str | None = None) -> str | None:
    """None when ``status`` is the expected agent's login, else the reason.

    A non-None return is a refusal: skip the export and tell the operator the
    login is the wrong account (re-export from the profile logged into the
    right one). Compares ``vm_id``; ``expected_name`` only decorates the
    message. An empty (or ``None``) ``expected_vm_id`` is a misconfiguration
    and refuses too — an unset constant must not pass every login.
    """
    if not isinstance(expected_vm_id, str) or not expected_vm_id.strip():
        return "identity gate misconfigured: expected vm_id is empty"
    vm_id, name = identity(status)
    if vm_id is None:
        return ("status payload has no vm_id — cannot tell which muse.ai "
                "account this login belongs to")
    if vm_id == expected_vm_id:
        return None
    got = f"{vm_id} ({name})" if name else vm_id
    want = (f"{expected_vm_id} ({expected_name})" if expected_name
            else expected_vm_id)
    return f"wrong muse.ai account: vm_id {got} — expected {want}"
