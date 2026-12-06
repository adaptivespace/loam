"""A scripted mail host for the email connector's tests: an IMAP server and an SMTP server in this process, over
real sockets and real TLS (a CA made for the run), replaying the recorded fixtures (tests/fixtures/mail).

The IMAP server keeps folders as Dovecot does where loam can tell: UIDVALIDITY, UIDNEXT, HIGHESTMODSEQ (CONDSTORE),
flags per message, read-only EXAMINE. It implements the writes too (STORE, EXPUNGE, a FETCH of BODY[] marking a message
\\Seen, SELECT…), so a connector that issued one would leave a trace: `commands` is everything each session sent,
`flags()` what the mailbox holds. `echo` makes it answer a failed login or a bad command with the command line itself,
as some servers do, password included. The SMTP server records what it was given; it refuses `refuse` recipients.
Both take SASL XOAUTH2 too when given `oauth(user, token) -> bool`, as Outlook.com does. A token refused gets NO
or 535, as Microsoft documents it (IMAP `NO AUTHENTICATE failed.`; SMTP 334, the answer, 535), or with `challenge`
an error challenge first, as Gmail does (the client answers it empty). `temporary` makes SMTP answer AUTH 454, and
`garbled` its XOAUTH2 334 with text that isn't base64. `uidplus` offers UIDPLUS (UID EXPUNGE of a set), as most servers
do: the Reader's inbox deletes with it; without it there is only EXPUNGE, of every mail marked \\Deleted."""

import base64
import ipaddress
import re
import socketserver
import ssl
import tempfile
import threading
from dataclasses import dataclass, field
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
OAUTH_ERROR = base64.b64encode(b'{"status":"401","schemes":"bearer"}').decode()
Oauth = Callable[[str, str], bool]  # (user, access token) → whether the server takes it
WRITES = ("STORE", "EXPUNGE", "MOVE", "COPY", "APPEND", "DELETE", "SELECT", "CREATE", "RENAME", "UID STORE", "UID EXPUNGE",
          "UID MOVE", "UID COPY", "CLOSE", "SUBSCRIBE", "SETMETADATA")


# --- TLS: a CA and a certificate for localhost, made once per run ---------------------------------------------------


@cache
def certs(hosts: tuple[str, ...] = ("localhost",)) -> tuple[str, str, str]:
    """(CA file, server certificate file, server key file) in a temporary folder; the certificate is for these host
    names and 127.0.0.1."""
    folder = Path(tempfile.mkdtemp(prefix="loam-fake-mail-"))
    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "loam test CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=2))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                       key_encipherment=False, data_encipherment=False, key_agreement=False, encipher_only=False,
                                       decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    key = ec.generate_private_key(ec.SECP256R1())
    leaf = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hosts[0])]))
            .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=2))
            .add_extension(x509.SubjectAlternativeName([*map(x509.DNSName, hosts), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    paths = folder / "ca.pem", folder / "server.pem", folder / "server.key"
    paths[0].write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    paths[1].write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    paths[2].write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return tuple(str(p) for p in paths)


def client_context() -> ssl.SSLContext:
    """What the connector uses in tests (imap_smtp.tls_context): it trusts the run's CA, and nothing else."""
    return ssl.create_default_context(cafile=certs()[0])


def _server_context() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certs()[1], certs()[2])
    return ctx


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class _Base:
    """Start and stop a server on a free local port, implicit TLS or STARTTLS."""

    def __init__(self, handler: type, tls: str = "tls"):
        self.tls = tls
        self._server = _Server(("127.0.0.1", 0), type(handler.__name__, (handler,), {"owner": self}))
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()


class _Conn(socketserver.StreamRequestHandler):
    owner: "_Base"
    timeout = 10

    def setup(self):
        if self.owner.tls == "tls":
            self.request = _server_context().wrap_socket(self.request, server_side=True)
        super().setup()
        self.secure = self.owner.tls == "tls"

    def starttls(self):
        self.wfile.flush()
        self.request = _server_context().wrap_socket(self.request, server_side=True)
        self.rfile, self.wfile = self.request.makefile("rb"), self.request.makefile("wb")
        self.secure = True

    def send(self, data: bytes | str):
        self.wfile.write(data.encode() if isinstance(data, str) else data)
        self.wfile.flush()

    def line(self) -> bytes | None:
        try:
            got = self.rfile.readline(1 << 20)
        except (OSError, ssl.SSLError):
            return None
        return got.rstrip(b"\r\n") if got else None

    def bearer(self, answer: str) -> tuple[str, str]:
        """(user, token) of a SASL XOAUTH2 answer, ("", "") if it isn't one."""
        found = re.fullmatch(r"user=([^\x01]*)\x01auth=Bearer ([^\x01]*)\x01\x01", base64.b64decode(answer or "").decode("utf-8", "replace"))
        return (found[1], found[2]) if found else ("", "")


# --- IMAP -------------------------------------------------------------------------------------------------------


@dataclass
class Mail:
    uid: int
    raw: bytes
    arrived: datetime
    modseq: int
    flags: set[str] = field(default_factory=set)


@dataclass
class Folder:
    name: str
    uidvalidity: int
    attrs: str = "\\HasNoChildren"
    uidnext: int = 1
    mails: list[Mail] = field(default_factory=list)
    selectable: bool = True


class FakeImap(_Base):
    """with FakeImap(users={"assistant": "pw"}) as server: …  `server.port`, `server.commands` [(user, line)]."""

    def __init__(self, users: dict[str, str], *, tls: str = "tls", condstore: bool = True, auth_plain: bool = True, echo: bool = False,
                 oauth: Oauth | None = None, challenge: bool = False, uidplus: bool = False):
        super().__init__(_ImapConn, tls)
        self.users, self.condstore, self.auth_plain, self.echo, self.oauth = users, condstore, auth_plain, echo, oauth
        self.challenge, self.uidplus = challenge, uidplus
        self.lock = threading.RLock()
        self.modseq = 100
        self._validity = 3_857_529_045
        self.folders: dict[str, Folder] = {}
        self.commands: list[tuple[str | None, str]] = []
        for name, attrs in (("INBOX", "\\HasNoChildren"), ("Junk", "\\HasNoChildren \\Junk"), ("Entw&APw-rfe", "\\HasNoChildren \\Drafts"),
                            ("Follow up", "\\HasNoChildren")):
            self.create(name, attrs)
        self.folders["Archive"] = Folder("Archive", 0, "\\Noselect \\HasChildren", selectable=False)

    # what a test (or another mail client) changes ----------------------------------------------------------------

    def create(self, name: str, attrs: str = "\\HasNoChildren") -> Folder:
        with self.lock:
            self._validity += 1
            self.folders[name] = Folder(name, self._validity, attrs)
            return self.folders[name]

    def reset(self, name: str) -> None:
        if name in self.folders:
            self.recreate(name)
        else:
            self.create(name)

    def recreate(self, name: str) -> None:
        """Delete and create it again, as another client could: empty, with a new UIDVALIDITY."""
        with self.lock:
            attrs = self.folders[name].attrs
            del self.folders[name]
            self.create(name, attrs)

    def append(self, folder: str, raw: bytes, arrived: datetime | None = None, flags: set[str] | None = None) -> int:
        with self.lock:
            f = self.folders[folder]
            self.modseq += 1
            f.mails.append(Mail(f.uidnext, raw, arrived or datetime.now(UTC), self.modseq, set(flags or ())))
            f.uidnext += 1
            return f.uidnext - 1

    def expunge(self, folder: str, uid: int) -> None:
        with self.lock:
            f = self.folders[folder]
            f.mails = [m for m in f.mails if m.uid != uid]
            self.modseq += 1

    def flags(self, folder: str) -> dict[int, set[str]]:
        with self.lock:
            return {m.uid: set(m.flags) for m in self.folders[folder].mails}

    def writes(self) -> list[str]:
        """Every command a session sent that could change the mailbox (FETCH of BODY[] included)."""
        out = []
        for _, line in self.commands:
            words = line.split(" ")[1:]
            cmd = " ".join(words[:2]).upper() if words and words[0].upper() == "UID" else (words[0].upper() if words else "")
            if cmd in WRITES or cmd.split(" ")[-1] in WRITES or re.search(r"\bBODY\[|\bRFC822(?![.]SIZE|[.]HEADER)", line, re.I):
                out.append(line)
        return out


def _quote(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z0-9&+,._-]+", name) else '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _name(args: str) -> str:
    """The folder name a command starts with: quoted (unescaped) or an atom."""
    if args.startswith('"'):
        return re.sub(r'\\(.)', r"\1", re.match(r'"((?:[^"\\]|\\.)*)"', args)[1])
    return args.split(" ")[0]


def _date(d: datetime) -> str:
    return f"{d.day:02d}-{MONTHS[d.month - 1]}-{d.year} {d:%H:%M:%S} {d:%z}"


def _set(text: str, top: int) -> set[int]:
    out: set[int] = set()
    for part in text.split(","):
        a, _, b = part.partition(":")
        lo = top if a == "*" else int(a)
        hi = (top if b == "*" else int(b)) if b else lo
        out.update(range(min(lo, hi), max(lo, hi) + 1))
    return out


class _ImapConn(_Conn):
    owner: FakeImap

    def handle(self):
        self.user: str | None = None
        self.folder: Folder | None = None
        self.readonly = True
        self.condstore = False
        self.send(f"* OK [CAPABILITY {self.caps()}] Fake IMAP ready\r\n")
        while (raw := self.line()) is not None:
            text = raw.decode("utf-8", "replace")
            tag, _, rest = text.partition(" ")
            cmd, _, args = rest.partition(" ")
            cmd = cmd.upper()
            with self.owner.lock:
                self.owner.commands.append((self.user, text))
            try:
                if not self.dispatch(tag, cmd, args, text):
                    return
            except Exception as exc:  # a bug in the fake: say so, like a server would
                self.send(f"{tag} BAD fake server error: {type(exc).__name__}\r\n")

    def caps(self) -> str:
        o = self.owner
        caps = ["IMAP4rev1", "ENABLE", "LITERAL+"]
        if o.tls == "starttls" and not self.secure:
            caps += ["STARTTLS", "LOGINDISABLED"]
        else:
            caps += ["AUTH=PLAIN"] * o.auth_plain + ["AUTH=XOAUTH2"] * bool(o.oauth)
        if o.condstore:
            caps.append("CONDSTORE")
        if o.uidplus:
            caps.append("UIDPLUS")
        return " ".join(caps)

    def dispatch(self, tag: str, cmd: str, args: str, text: str) -> bool:
        o = self.owner
        if cmd == "CAPABILITY":
            self.send(f"* CAPABILITY {self.caps()}\r\n{tag} OK done\r\n")
        elif cmd == "NOOP":
            self.send(f"{tag} OK done\r\n")
        elif cmd == "LOGOUT":
            self.send(f"* BYE bye\r\n{tag} OK done\r\n")
            return False
        elif cmd == "STARTTLS" and o.tls == "starttls" and not self.secure:
            self.send(f"{tag} OK Begin TLS\r\n")
            self.starttls()
        elif cmd == "LOGIN":
            if not self.secure:
                self.send(f"{tag} NO [PRIVACYREQUIRED] plain text\r\n")
                return True
            found = re.fullmatch(r'("(?:[^"\\]|\\.)*"|\S+) ("(?:[^"\\]|\\.)*"|\S+)', args)
            user, password = (re.sub(r'\\(.)', r"\1", v[1:-1]) if v.startswith('"') else v for v in (found[1], found[2])) if found else ("", "")
            self.login(tag, user, password, text)
        elif cmd == "AUTHENTICATE" and args.upper() == "PLAIN" and self.secure:
            self.send("+ \r\n")
            answer = (self.line() or b"").decode()
            with o.lock:
                o.commands.append((None, answer))  # the continuation: base64 of the login
            try:
                _, user, password = base64.b64decode(answer).decode().split("\0")
            except ValueError:
                user, password = "", ""
            self.login(tag, user, password, f"{text} {answer}")
        elif cmd == "AUTHENTICATE" and args.upper() == "XOAUTH2" and self.secure and o.oauth:
            self.send("+ \r\n")
            answer = (self.line() or b"").decode()
            with o.lock:
                o.commands.append((None, answer))
            user, token = self.bearer(answer)
            if o.oauth(user, token):
                self.user = user
                self.send(f"{tag} OK [CAPABILITY {self.caps()}] Logged in\r\n")
            else:
                if o.challenge:
                    self.send(f"+ {OAUTH_ERROR}\r\n")
                    self.line()  # the client's empty answer
                self.send(f"{tag} NO [AUTHENTICATIONFAILED] {'Authentication failed: ' + text + ' ' + answer if o.echo else 'AUTHENTICATE failed.'}\r\n")
        elif self.user is None:
            self.send(f"{tag} BAD {text if o.echo else 'log in first'}\r\n")
        elif cmd == "ENABLE":
            self.condstore = self.condstore or ("CONDSTORE" in args.upper() and o.condstore)
            self.send(f"* ENABLED{' CONDSTORE' if self.condstore else ''}\r\n{tag} OK done\r\n")
        elif cmd == "LIST":
            for f in list(o.folders.values()):
                self.send(f'* LIST ({f.attrs}) "/" {_quote(f.name)}\r\n')
            self.send(f"{tag} OK done\r\n")
        elif cmd in ("CREATE", "DELETE", "STATUS", "APPEND"):  # what another mail client does: tests/imap_contract.ImapMailbox
            self.manage(tag, cmd, args)
        elif cmd in ("EXAMINE", "SELECT"):
            name = _name(args)
            if "(CONDSTORE)" in args.upper():
                self.condstore = o.condstore
            f = o.folders.get(name)
            if f is None or not f.selectable:
                self.folder = None
                self.send(f"{tag} NO [NONEXISTENT] no such folder\r\n")
                return True
            self.folder, self.readonly = f, cmd == "EXAMINE"
            self.send(f"* FLAGS (\\Answered \\Flagged \\Deleted \\Seen \\Draft)\r\n* {len(f.mails)} EXISTS\r\n* 0 RECENT\r\n"
                      f"* OK [UIDVALIDITY {f.uidvalidity}] UIDs valid\r\n* OK [UIDNEXT {f.uidnext}] next\r\n")
            if self.condstore:
                self.send(f"* OK [HIGHESTMODSEQ {max([m.modseq for m in f.mails] + [o.modseq])}] highest\r\n")
            self.send(f"{tag} OK [{'READ-ONLY' if self.readonly else 'READ-WRITE'}] {cmd} completed\r\n")
        elif self.folder is None or self.folder.name not in o.folders or o.folders[self.folder.name] is not self.folder:
            self.send(f"{tag} BAD {text if o.echo else 'no folder selected'}\r\n")
        elif cmd == "UID":
            sub, _, rest = args.partition(" ")
            sub = sub.upper()
            if sub == "SEARCH":
                self.search(tag, rest)
            elif sub == "FETCH":
                self.fetch(tag, rest)
            elif sub == "STORE":
                self.store(tag, rest)
            elif sub == "EXPUNGE" and o.uidplus and not self.readonly:  # of the set, only those marked \Deleted
                wanted = _set(rest.strip(), max([m.uid for m in self.folder.mails] + [0]))
                self.folder.mails = [m for m in self.folder.mails if not (m.uid in wanted and "\\Deleted" in m.flags)]
                o.modseq += 1
                self.send(f"{tag} OK done\r\n")
            else:
                self.send(f"{tag} NO not here\r\n")
        elif cmd == "EXPUNGE" and not self.readonly:
            f = self.folder
            f.mails = [m for m in f.mails if "\\Deleted" not in m.flags]
            self.send(f"{tag} OK done\r\n")
        else:
            self.send(f"{tag} BAD {text if o.echo else 'unknown or not allowed now'}\r\n")
        return True

    def manage(self, tag: str, cmd: str, args: str):
        o, name = self.owner, _name(args)
        if cmd == "CREATE":
            o.create(name)
        elif cmd == "DELETE":
            o.folders.pop(name, None)
        elif name not in o.folders:
            self.send(f"{tag} NO [NONEXISTENT] no such folder\r\n")
            return
        elif cmd == "STATUS":
            self.send(f"* STATUS {_quote(name)} (UIDVALIDITY {o.folders[name].uidvalidity})\r\n")
        else:  # APPEND "folder" [flags] ["date"] {n}: the message follows once we say go
            size = int(re.search(r"\{(\d+)\}$", args)[1])
            self.send("+ go\r\n")
            raw = self.rfile.read(size)
            self.line()
            when = re.search(r'"(\d{1,2}-\w{3}-\d{4} [\d:]+ [+-]\d{4})"', args)
            o.append(name, raw, datetime.strptime(when[1].strip(), "%d-%b-%Y %H:%M:%S %z") if when else None)
        self.send(f"{tag} OK done\r\n")

    def login(self, tag: str, user: str, password: str, text: str):
        if self.owner.users.get(user) == password and password:
            self.user = user
            self.send(f"{tag} OK [CAPABILITY {self.caps()}] Logged in\r\n")
        else:
            self.send(f"{tag} NO [AUTHENTICATIONFAILED] {'Authentication failed: ' + text if self.owner.echo else 'Authentication failed.'}\r\n")

    def search(self, tag: str, criteria: str):
        mails = self.folder.mails
        found = set(m.uid for m in mails)
        words = criteria.split()
        i = 0
        while i < len(words):
            w = words[i].upper()
            if w == "SINCE":
                d, mon, y = words[i + 1].split("-")
                day = datetime(int(y), MONTHS.index(mon) + 1, int(d)).date()
                found &= {m.uid for m in mails if m.arrived.date() >= day}
                i += 2
            elif w == "UID":
                found &= _set(words[i + 1], max([m.uid for m in mails] + [0]))
                i += 2
            elif w == "ALL":
                i += 1
            elif w in ("DELETED", "UNDELETED"):
                found &= {m.uid for m in mails if ("\\Deleted" in m.flags) == (w == "DELETED")}
                i += 1
            else:
                self.send(f"{tag} BAD unknown search key\r\n")
                return
        self.send(f"* SEARCH{''.join(f' {u}' for u in sorted(found))}\r\n{tag} OK done\r\n")

    def fetch(self, tag: str, rest: str):
        uids, _, items = rest.partition(" ")
        items = items.strip("()").upper()
        wanted = _set(uids, max([m.uid for m in self.folder.mails] + [0]))
        for seq, m in enumerate(list(self.folder.mails), 1):
            if m.uid not in wanted:
                continue
            parts = [f"UID {m.uid}"]
            body = None
            if "FLAGS" in items.split():
                parts.append(f"FLAGS ({' '.join(sorted(m.flags))})")
            if "INTERNALDATE" in items:
                parts.append(f'INTERNALDATE "{_date(m.arrived)}"')
            if "RFC822.SIZE" in items:
                parts.append(f"RFC822.SIZE {len(m.raw)}")
            if self.condstore:
                parts.append(f"MODSEQ ({m.modseq})")
            peek = re.search(r"BODY(\.PEEK)?\[\](?:<(\d+)\.(\d+)>)?", items)
            if peek:
                body = m.raw[int(peek[2]): int(peek[2]) + int(peek[3])] if peek[2] else m.raw
                if not peek[1] and not self.readonly:  # BODY[] marks it read, as at any server
                    m.flags.add("\\Seen")
                    self.owner.modseq += 1
                    m.modseq = self.owner.modseq
            if body is None:
                self.send(f"* {seq} FETCH ({' '.join(parts)})\r\n")
            else:
                name = f"BODY[]<{peek[2]}>" if peek[2] else "BODY[]"
                self.send(f"* {seq} FETCH ({' '.join(parts)} {name} {{{len(body)}}}\r\n".encode() + body + b")\r\n")
        self.send(f"{tag} OK done\r\n")

    def store(self, tag: str, rest: str):
        if self.readonly:
            self.send(f"{tag} NO [READ-ONLY] examined\r\n")
            return
        uids, op, flags = rest.split(" ", 2)
        for m in self.folder.mails:
            if m.uid in _set(uids, m.uid):
                names = set(flags.strip("()").split())
                m.flags = m.flags | names if op.startswith("+") else m.flags - names if op.startswith("-") else names
        self.send(f"{tag} OK done\r\n")


# --- SMTP -------------------------------------------------------------------------------------------------------


class FakeSmtp(_Base):
    """with FakeSmtp(users={"assistant": "pw"}) as server: …  `server.received`: [(mail from, [rcpt to], raw)]."""

    def __init__(self, users: dict[str, str], *, tls: str = "tls", echo: bool = False, refuse: tuple[str, ...] = (), oauth: Oauth | None = None,
                 challenge: bool = False):
        super().__init__(_SmtpConn, tls)
        self.users, self.echo, self.refuse, self.oauth, self.challenge = users, echo, refuse, oauth, challenge
        self.temporary = self.garbled = False
        self.received: list[tuple[str, list[str], bytes]] = []
        self.logins: list[str] = []
        self.commands: list[str] = []  # XOAUTH2 answers sent after a 334


class _SmtpConn(_Conn):
    owner: FakeSmtp

    def handle(self):
        self.user = None
        self.send("220 fake.example ESMTP\r\n")
        mail_from, rcpts = None, []
        while (raw := self.line()) is not None:
            text = raw.decode("utf-8", "replace")
            verb = text.split(" ")[0].upper()
            o = self.owner
            if verb in ("EHLO", "HELO"):
                ext = ["250-fake.example", "250-SIZE 52428800", "250-8BITMIME"]
                if o.tls == "starttls" and not self.secure:
                    ext.append("250-STARTTLS")
                else:
                    ext.append("250-AUTH PLAIN LOGIN" + " XOAUTH2" * bool(o.oauth))
                self.send("\r\n".join(ext) + "\r\n250 SMTPUTF8\r\n")
            elif verb == "STARTTLS" and not self.secure:
                self.send("220 go ahead\r\n")
                self.starttls()
            elif verb == "AUTH" and o.temporary:
                self.send("454 4.7.0 Temporary authentication failure\r\n")
            elif verb == "AUTH" and text.split(" ")[1:2] == ["XOAUTH2"] and o.oauth:
                if len(text.split(" ")) > 2:  # with the initial response
                    answer = text.split(" ")[2]
                else:
                    self.send("334 x\r\n" if o.garbled else "334 \r\n")
                    answer = (self.line() or b"").decode()
                    o.commands.append(answer)
                user, token = self.bearer(answer)
                if self.secure and o.oauth(user, token):
                    self.user = user
                    o.logins.append(user)
                    self.send("235 2.7.0 Authentication successful\r\n")
                else:
                    if o.challenge:
                        self.send(f"334 {OAUTH_ERROR}\r\n")
                        self.line()  # the client's empty answer
                    self.send(f"535 5.7.3 {'Authentication unsuccessful: ' + text + ' ' + answer if o.echo else 'Authentication unsuccessful'}\r\n")
            elif verb == "AUTH":
                parts = text.split(" ")
                try:
                    _, user, password = base64.b64decode(parts[2]).decode().split("\0")
                except (ValueError, IndexError):
                    user, password = "", ""
                if self.secure and o.users.get(user) == password and password:
                    self.user = user
                    o.logins.append(user)
                    self.send("235 2.7.0 Authentication successful\r\n")
                else:
                    self.send(f"535 5.7.8 {'Authentication failed: ' + text if o.echo else 'Authentication credentials invalid'}\r\n")
            elif verb == "MAIL":
                if self.user is None:
                    self.send("530 5.7.0 Authentication required\r\n")
                    continue
                mail_from, rcpts = re.search(r"<([^>]*)>", text)[1], []
                self.send("250 OK\r\n")
            elif verb == "RCPT":
                to = re.search(r"<([^>]*)>", text)[1]
                if to in o.refuse:
                    self.send(f"550 5.1.1 {'<' + to + '>: ' + text if o.echo else 'no such user'}\r\n")
                    continue
                rcpts.append(to)
                self.send("250 OK\r\n")
            elif verb == "DATA":
                self.send("354 go\r\n")
                data = bytearray()
                while (chunk := self.line()) is not None and chunk != b".":
                    data += (chunk[1:] if chunk.startswith(b"..") else chunk) + b"\r\n"
                o.received.append((mail_from, rcpts, bytes(data)))
                self.send("250 2.0.0 queued\r\n")
            elif verb == "QUIT":
                self.send("221 bye\r\n")
                return
            elif verb in ("RSET", "NOOP"):
                self.send("250 OK\r\n")
            else:
                self.send(f"502 {text if o.echo else 'not implemented'}\r\n")
