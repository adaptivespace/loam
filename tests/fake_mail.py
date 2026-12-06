"""Mail as the tests deliver it: the recorded fixtures in tests/fixtures/mail (synthetic, no real data), DKIM-
signed when the test runs with a key made for the run (no private key in the repo), and a DNS held in memory that
answers for the fixtures' domains, so DMARC checks are hermetic: nothing here touches the network."""

import base64
from functools import cache
from pathlib import Path

import dkim
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from loam.integrations.mail_auth import DnsError

FIXTURES = Path(__file__).parent / "fixtures" / "mail"
SELECTOR = "sel"
SIGNED_HEADERS = [b"From", b"To", b"Cc", b"Subject", b"Date", b"Message-ID", b"In-Reply-To", b"References", b"MIME-Version", b"Content-Type"]
# Which fixture its sender's domain signs when it's delivered: the forged one is signed by nobody.
SIGNERS = {"01-owner.eml": "example.org", "02-ana.eml": "example.com", "04-newsletter.eml": "news.example.com"}
YOU = "owner@example.org"  # the owner's address in the fixtures


@cache
def key(domain: str) -> tuple[bytes, str]:
    """(private key PEM, the DNS TXT record publishing it) for a domain, made once per test run."""
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption())
    public = private.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return pem, f"v=DKIM1; k=rsa; p={base64.b64encode(public).decode()}"


def sign(raw: bytes, domain: str, *, length: bool = False) -> bytes:
    """The message with a DKIM-Signature by `domain` on top, as its outgoing server would add it."""
    present = {line.split(b":", 1)[0].lower() for line in raw.split(b"\r\n\r\n", 1)[0].split(b"\r\n") if b":" in line}
    signed = [h for h in SIGNED_HEADERS if h.lower() in present]
    return dkim.sign(raw, SELECTOR.encode(), domain.encode(), key(domain)[0], include_headers=signed, length=length) + raw


def crlf(text: str | bytes) -> bytes:
    data = text.encode() if isinstance(text, str) else text
    return b"\r\n".join(data.replace(b"\r\n", b"\n").split(b"\n"))


def fixture(name: str) -> bytes:
    return crlf((FIXTURES / name).read_bytes())


def delivered(name: str, changes: dict[bytes, bytes] | None = None) -> bytes:
    """A fixture as it lands in the mailbox, with `changes` made by its sender (so before signing): signed by its
    sender's domain, if that domain signs."""
    raw = fixture(name)
    for old, new in (changes or {}).items():
        raw = raw.replace(old, new)
    return sign(raw, SIGNERS[name]) if name in SIGNERS else raw


class FakeDns:
    """mail_auth.Dns over a dict: (name, type) → values. Anything else has no record. `down` makes every lookup fail;
    `asked` is every lookup, in order."""

    def __init__(self, records: dict[tuple[str, str], list[str]] | None = None):
        self.records = dict(records or {})
        self.asked: list[tuple[str, str]] = []
        self.down = False

    def query(self, name: str, rtype: str) -> list[str]:
        self.asked.append((name.lower().rstrip("."), rtype))
        if self.down:
            raise DnsError(f"{name} {rtype}: Timeout")
        return list(self.records.get((name.lower().rstrip("."), rtype), []))


def world() -> FakeDns:
    """The fixtures' DNS: example.org (yours) publishes DMARC p=reject, a DKIM key and SPF for its one server;
    example.com (Ana) DMARC p=none and a key; news.example.com signs, under example.com's policy."""
    return FakeDns({
        ("_dmarc.example.org", "TXT"): ["v=DMARC1; p=reject; rua=mailto:dmarc@example.org"],
        (f"{SELECTOR}._domainkey.example.org", "TXT"): [key("example.org")[1]],
        ("example.org", "TXT"): ["v=spf1 ip4:93.184.216.34 -all", "google-site-verification=abc"],
        ("_dmarc.example.com", "TXT"): ["v=DMARC1; p=none"],
        (f"{SELECTOR}._domainkey.example.com", "TXT"): [key("example.com")[1]],
        (f"{SELECTOR}._domainkey.news.example.com", "TXT"): [key("news.example.com")[1]],
        (f"{SELECTOR}._domainkey.evil.example", "TXT"): [key("evil.example")[1]],
    })
