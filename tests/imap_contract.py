"""The IMAP contract of the email connector, one script for every server: the in-process fake
(tests/test_email.py), a Dovecot container (tests/test_dovecot.py) and the owner's Docker host
(scripts/imap-contract-check.sh, which runs this file in loam's own image):

1. discovery lists the folders, and only the inbox is synced until picked;
2. a first sync fetches what's in the folder, as history; an agent then reads one message in full;
3. nothing was marked read: the flags at the server are what they were;
4. a sync with nothing new fetches nothing (the CONDSTORE/UIDNEXT cursor);
5. a new message comes in and one is expunged: the delta brings the one and deletes the other;
6. the folder is deleted and created again (a new UIDVALIDITY): a full resync drops every old key;
7. through all of it, every command sent was a read (the client-side record), and the flags never changed.

It talks to the server as another mail client would (`Mailbox`) to set each step up, and to loam's connector
only through its contract (discover, pull, fetch_body). Only the standard library, loam and tests/fake_mail.

Run against a server:  python tests/imap_contract.py --host H --port P --tls tls|starttls --user U --cafile CA.pem
(the password in IMAP_CONTRACT_PASSWORD), or `cert DIR` to write a CA, a certificate and its key for a test server.
"""

import argparse
import imaplib
import os
import ssl
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

sys.path.insert(0, str(Path(__file__).resolve().parent))  # fake_mail, when run as a script

from fake_mail import SIGNERS, delivered, world  # noqa: E402
from loam.config import Settings  # noqa: E402
from loam.integrations import core, imap_smtp  # noqa: E402
from loam.secrets import SecretAccessor, remember  # noqa: E402

FOLDER = "loam contract"  # a space in the name, on purpose
NAMES = sorted(SIGNERS) + ["03-forged.eml"]


class Mailbox(Protocol):
    """The server as another mail client changes it."""

    def reset(self, folder: str) -> None: ...  # an empty folder of that name
    def append(self, folder: str, raw: bytes, arrived: datetime) -> None: ...
    def expunge(self, folder: str, uid: int) -> None: ...
    def recreate(self, folder: str) -> None: ...  # deleted and created again: a new UIDVALIDITY
    def flags(self, folder: str) -> dict[int, set[str]]: ...


class _Store:
    """The SecretStore's part a SecretAccessor uses, over fixed values (no Infisical, no environment)."""

    configured = False
    settings = Settings()

    def __init__(self, values: dict[str, str]):
        self.values = values

    def resolve(self, name: str) -> str | None:
        value = self.values.get(name)
        if value:
            remember(value)
        return value


def make_ctx(host: str, port: int, tls: str, user: str, password: str, now: datetime) -> core.Ctx:
    config = imap_smtp.ImapSmtpConfig(imap_host=host, imap_port=port, imap_tls=tls)
    secrets = SecretAccessor(_Store({"CONTRACT_USER": user, "CONTRACT_PASSWORD": password}),
                             {"imap_username": "CONTRACT_USER", "imap_password": "CONTRACT_PASSWORD"})
    return core.Ctx(config, secrets, core.HttpClient(), now, "Europe/Berlin", lambda m: None)


class _Recorder:
    """Every command the connector's guarded client sends, by name (client side: what loam did, whatever the server)."""

    def __init__(self):
        self.sent: list[str] = []
        self._original = imap_smtp._Guard._command

    def __enter__(self):
        recorder = self

        def record(client, name, *args):
            sub = (args[0].decode() if isinstance(args[0], bytes) else str(args[0])).upper() if name.upper() == "UID" and args else ""
            recorder.sent.append(f"{name.upper()} {sub}".strip())
            return recorder._original(client, name, *args)

        imap_smtp._Guard._command = record
        return self

    def __exit__(self, *exc):
        imap_smtp._Guard._command = self._original


def _unseen(flags: dict[int, set[str]]) -> bool:
    return not any("\\Seen" in f for f in flags.values())


def run(box: Mailbox, ctx: core.Ctx, step: Callable[[str], None] = print) -> list[str]:
    """The contract, step by step; an AssertionError says which step failed. Returns the commands loam sent."""
    now = ctx.now
    window = core.Window(now - timedelta(days=60), now + timedelta(days=400))
    kind = imap_smtp.ImapSmtp()
    source = lambda cursor=None: core.SourceState(FOLDER, cursor)  # noqa: E731
    box.reset(FOLDER)
    for i, name in enumerate(NAMES):
        box.append(FOLDER, delivered(name), now - timedelta(hours=len(NAMES) - i))
    before = box.flags(FOLDER)
    assert len(before) == len(NAMES) and _unseen(before), "the seeded messages should be there, unread"

    with _Recorder() as record:
        found = {s.remote_id: s for s in kind.discover(ctx)}
        assert FOLDER in found and "INBOX" in found, f"1. discovery lists the folders: {sorted(found)}"
        assert found["INBOX"].visible and not found[FOLDER].visible, "1. only the inbox is synced until picked"
        step("1. discovery lists the folders; only the inbox is synced until picked")

        first = kind.pull(ctx, source(), window)
        subjects = {i.data["subject"]: i for i in first.items}
        assert len(first.items) == len(NAMES) and first.history and not first.deleted_keys, f"2. first sync: {sorted(subjects)}"
        q3 = subjects["Q3 summary"]
        assert q3.data["sender"] == {"address": "owner@example.org", "verified": True, "evidence": "dmarc=pass (dkim example.org)"}
        assert subjects["Urgent: wire the money"].data["sender"]["verified"] is False, "2. the forged From isn't verified"
        body = kind.fetch_body(ctx, source(first.cursor), q3.remote_key)
        assert body and "please draft the Q3 summary" in body, "2. the full text is fetched on demand"
        step(f"2. a first sync fetched {len(first.items)} messages as history; one was read in full")

        assert box.flags(FOLDER) == before, f"3. nothing was marked read: {box.flags(FOLDER)}"
        step("3. nothing was marked read")

        again = kind.pull(ctx, source(first.cursor), window)
        assert again.not_modified and not again.items, "4. nothing new: nothing fetched"
        step("4. a sync with nothing new fetched nothing")

        ana = subjects["The numbers"]
        box.expunge(FOLDER, int(ana.remote_key.split(":")[1]))
        box.append(FOLDER, delivered("01-owner.eml").replace(b"Q3 summary", b"Q4 plan").replace(b"<q3-1@", b"<q4-1@"), now)
        delta = kind.pull(ctx, source(first.cursor), window)
        assert [i.data["subject"] for i in delta.items] == ["Q4 plan"] and not delta.history, f"5. the new one: {delta.items}"
        assert delta.deleted_keys == [ana.remote_key], f"5. the expunged one: {delta.deleted_keys}"
        assert delta.items[0].data["sender"]["verified"] is False, "5. edited after signing: DKIM fails"
        assert kind.fetch_body(ctx, source(delta.cursor), ana.remote_key) is None, "5. an expunged message's text is gone"
        step("5. the delta brought the new message and deleted the expunged one")

        box.recreate(FOLDER)
        box.append(FOLDER, delivered("01-owner.eml"), now)
        resync = kind.pull(ctx, source(delta.cursor), window)
        old = sorted({i.remote_key for i in first.items + delta.items} - {ana.remote_key})
        assert sorted(resync.deleted_keys) == old, f"6. every old key goes: {resync.deleted_keys}"
        assert len(resync.items) == 1 and resync.history and resync.items[0].remote_key.split(":")[0] != q3.remote_key.split(":")[0]
        assert kind.fetch_body(ctx, source(resync.cursor), q3.remote_key) is None, "6. an old key reads nothing"
        step("6. a new UIDVALIDITY made a full resync")

    reads = set(imap_smtp.READS) | {f"UID {s}" for s in imap_smtp.UID_READS}
    assert set(record.sent) <= reads, f"7. a command that isn't a read: {sorted(set(record.sent) - reads)}"
    assert "EXAMINE" in record.sent and not {"SELECT", "STORE", "EXPUNGE", "COPY", "MOVE", "APPEND", "DELETE"} & set(record.sent)
    assert _unseen(box.flags(FOLDER)), "7. nothing marked read"
    step(f"7. every command was a read ({', '.join(sorted(set(record.sent)))}); nothing was marked read")
    return record.sent


# --- a real server, as a mail client changes it ------------------------------------------------------------------


class ImapMailbox:
    """Mailbox over a plain imaplib login: the test's own client, not the connector's (it writes)."""

    def __init__(self, host: str, port: int, tls: str, user: str, password: str, context: ssl.SSLContext):
        self.args = host, port, tls, user, password, context

    def _client(self) -> imaplib.IMAP4:
        host, port, tls, user, password, context = self.args
        if tls == "tls":
            c = imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=30)
        else:
            c = imaplib.IMAP4(host, port, timeout=30)
            c.starttls(ssl_context=context)
        c.login(user, password)
        return c

    def _validity(self, c: imaplib.IMAP4, folder: str) -> int | None:
        typ, data = c.status(f'"{folder}"', "(UIDVALIDITY)")
        return int(data[0].split(b"UIDVALIDITY ")[1].rstrip(b")")) if typ == "OK" else None

    def reset(self, folder: str) -> None:
        c = self._client()
        try:
            c.delete(f'"{folder}"')
            assert c.create(f'"{folder}"')[0] == "OK"
        finally:
            c.logout()

    def recreate(self, folder: str) -> None:
        c = self._client()
        try:
            old = self._validity(c, folder)
            for _ in range(5):  # a server may derive UIDVALIDITY from the clock: same second, same number
                c.delete(f'"{folder}"')
                assert c.create(f'"{folder}"')[0] == "OK"
                if self._validity(c, folder) != old:
                    return
                time.sleep(1.1)
            raise AssertionError("the server kept the UIDVALIDITY of a recreated folder")
        finally:
            c.logout()

    def append(self, folder: str, raw: bytes, arrived: datetime) -> None:
        c = self._client()
        try:
            assert c.append(f'"{folder}"', None, imaplib.Time2Internaldate(arrived.timestamp()), raw)[0] == "OK"
        finally:
            c.logout()

    def expunge(self, folder: str, uid: int) -> None:
        c = self._client()
        try:
            c.select(f'"{folder}"')
            c.uid("STORE", str(uid), "+FLAGS.SILENT", "(\\Deleted)")
            c.expunge()
        finally:
            c.logout()

    def flags(self, folder: str) -> dict[int, set[str]]:
        c = self._client()
        try:
            c.select(f'"{folder}"', readonly=True)
            typ, data = c.uid("FETCH", "1:*", "(UID FLAGS)")
            out = {}
            for line in data or []:
                if isinstance(line, bytes) and b"UID " in line:
                    uid = int(line.split(b"UID ")[1].split()[0].rstrip(b")"))
                    flags = line.split(b"FLAGS (")[1].split(b")")[0].decode().split() if b"FLAGS (" in line else []
                    out[uid] = {f for f in flags if f != "\\Recent"}
            return out
        finally:
            c.logout()


def against_server(host: str, port: int, tls: str, user: str, password: str, cafile: str, step=print) -> list[str]:
    """The contract against a real server, with the fixtures' DNS (DKIM keys made for this run)."""
    context = lambda: ssl.create_default_context(cafile=cafile)  # noqa: E731
    imap_smtp.tls_context, imap_smtp.dns = context, world()
    ctx = make_ctx(host, port, tls, user, password, datetime.now(UTC))
    return run(ImapMailbox(host, port, tls, user, password, context()), ctx, step)


def write_cert(folder: str) -> None:
    """A CA (ca.pem) and a certificate for localhost and the check's Dovecot (tls.crt, tls.key), readable by its user."""
    import shutil

    from fake_imap import certs

    ca, crt, key = certs(hosts=("localhost", "loam-imap-check-dovecot"))
    out = Path(folder)
    for src, name in ((ca, "ca.pem"), (crt, "tls.crt"), (key, "tls.key")):
        shutil.copyfile(src, out / name)
        (out / name).chmod(0o644)  # a throwaway key for a throwaway server, read by Dovecot's own user


def main() -> int:
    parser = argparse.ArgumentParser(description="The email connector's IMAP contract against a server.")
    sub = parser.add_subparsers(dest="command", required=True)
    cert = sub.add_parser("cert", help="write ca.pem, tls.crt and tls.key for a test server into DIR")
    cert.add_argument("dir")
    check = sub.add_parser("run", help="run the contract (password in IMAP_CONTRACT_PASSWORD)")
    check.add_argument("--host", required=True)
    check.add_argument("--port", type=int, required=True)
    check.add_argument("--tls", choices=("tls", "starttls"), required=True)
    check.add_argument("--user", required=True)
    check.add_argument("--cafile", required=True)
    args = parser.parse_args()
    if args.command == "cert":
        write_cert(args.dir)
        return 0
    password = os.environ.get("IMAP_CONTRACT_PASSWORD") or sys.exit("IMAP_CONTRACT_PASSWORD isn't set")
    try:
        against_server(args.host, args.port, args.tls, args.user, password, args.cafile, step=lambda s: print(f"  {s}", flush=True))
    except AssertionError as exc:
        print(f"contract broken: {exc}", file=sys.stderr)
        return 1
    print(f"the contract holds over {args.tls}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
