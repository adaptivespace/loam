"""Whether a message is really from its From address: DMARC, checked by loam itself.

The email connector hands what this proves to the gateway core as core.Sender: `verified` is True only when DMARC
passes for **exactly the one From address**, with an aligned result loam can vouch for:
- **DKIM**, verified here (dkimpy) against the signer's key in DNS. A signature counts only if it covers From and has
  no `l=` (a body length lets anyone append text below a genuine signature);
- **SPF**, evaluated here (pyspf) for the client IP your own receiving server recorded, in the topmost `Received`
  header written `by` one of the hosts you name for the account (`received_by`). Without them, SPF isn't checked: the
  header to read can't be told apart from the ones a sender wrote below it;
- or your receiving server's own verdict: the one `Authentication-Results` header carrying the **authserv-id you set
  for the account**, saying `dmarc=pass` for the From domain. A receiver removes headers that claim its id (RFC 8601
  §5), so only its own survives; two with that id count for nothing, and any other is ignored, whatever it says.

DMARC itself: the policy record at `_dmarc.<From domain>`, else at the organisational domain (the Public Suffix
List), must exist; its `adkim`/`aspf` set strict or relaxed alignment. No record: `dmarc=none`, not verified.

Nothing here raises: a broken message, a DNS failure or a library error gives `verified=False` with the evidence. When
unsure, it isn't you. The evidence is short and secret-free (domains and an IP, never a header's text).

DNS goes through one `Dns` object (`query(name, rtype) -> list[str]`), passed in, so tests are hermetic: production
uses `Resolver` (dnspython).
"""

import ipaddress
import re
import threading
from collections.abc import Iterable
from email.message import Message
from email.parser import BytesParser
from email.policy import compat32
from email.utils import getaddresses
from typing import Protocol

import authres
import authres.dmarc
import dkim
import dns.exception
import dns.resolver
import spf
from publicsuffixlist import PublicSuffixList

from loam.integrations.core import Sender

DNS_TIMEOUT = 5.0  # seconds per lookup
MAX_SIGNATURES = 5  # DKIM signatures looked at per message; more is noise or an attack on our DNS
ADDRESS = re.compile(r"^[^@\s<>\"(),;:\\\[\]]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
_psl = PublicSuffixList()  # the list bundled with the package; refreshed by upgrading it


class DnsError(Exception):
    """A lookup that couldn't be answered now (timeout, no server): the check is unsure, so it fails."""


class Dns(Protocol):
    def query(self, name: str, rtype: str) -> list[str]:
        """TXT: each record's strings joined; A/AAAA: addresses; MX: "preference host"; PTR: hosts. No such name or
        no such record: []. Raises DnsError when it can't tell."""
        ...


class Resolver:
    """dnspython, with a short timeout per lookup. One per process is enough: it's thread-safe."""

    def __init__(self) -> None:
        self._resolver = dns.resolver.Resolver()
        self._resolver.lifetime = DNS_TIMEOUT

    def query(self, name: str, rtype: str) -> list[str]:
        try:
            answer = self._resolver.resolve(name.rstrip(".") + ".", rtype, raise_on_no_answer=False, search=False)
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            return []
        except dns.exception.DNSException as exc:
            raise DnsError(f"{name} {rtype}: {type(exc).__name__}") from None
        if answer.rrset is None:
            return []
        if rtype == "TXT":
            return [b"".join(r.strings).decode("utf-8", "replace") for r in answer.rrset]
        if rtype == "MX":
            return [f"{r.preference} {r.exchange.to_text(omit_final_dot=True)}" for r in answer.rrset]
        if rtype == "PTR":
            return [r.target.to_text(omit_final_dot=True) for r in answer.rrset]
        return [r.to_text() for r in answer.rrset]


# --- the libraries' DNS, through ours ---------------------------------------------------------------------------


def _dkim_dns(resolver: Dns):
    def txt(name: bytes, timeout: int = 5) -> bytes | None:
        try:
            found = resolver.query(name.decode("ascii").rstrip("."), "TXT")
        except DnsError:
            raise dkim.DnsTimeoutError("DNS lookup failed") from None
        return found[0].encode() if found else None
    return txt


# pyspf looks names up through its module's DNSLookup. It's pointed once at the resolver of the check running on this
# thread, so concurrent syncs each use their own (and tests their fake).
_spf_dns = threading.local()


def _spf_lookup(name: str, qtype: str, strict=True, timeout=None) -> list:
    resolver: Dns | None = getattr(_spf_dns, "resolver", None)
    if resolver is None:
        raise spf.TempError("no resolver for this check")
    try:
        found = resolver.query(name, qtype)
    except DnsError as exc:
        raise spf.TempError(f"DNS {exc}") from None
    if qtype in ("TXT", "SPF"):
        return [((name, qtype), [v.encode()]) for v in found]
    if qtype == "MX":
        return [((name, qtype), (int(v.split()[0]), v.split()[1])) for v in found]
    return [((name, qtype), v) for v in found]


spf.DNSLookup = _spf_lookup


def _spf(resolver: Dns, ip: str, mail_from: str, helo: str) -> str:
    _spf_dns.resolver = resolver
    try:
        result, _code, _explanation = spf.query(i=ip, s=mail_from, h=helo, querytime=20).check()
        return result
    except Exception:  # pyspf raises on malformed input; unsure means it didn't pass
        return "temperror"
    finally:
        _spf_dns.resolver = None


# --- DMARC -----------------------------------------------------------------------------------------------------


def org_domain(domain: str) -> str:
    """The organisational domain (RFC 7489 §3.2): the registrable part, by the Public Suffix List."""
    return _psl.privatesuffix(domain.lower()) or domain.lower()


def aligned(domain: str, from_domain: str, mode: str) -> bool:
    domain, from_domain = domain.lower().rstrip("."), from_domain.lower().rstrip(".")
    return domain == from_domain if mode == "s" else org_domain(domain) == org_domain(from_domain)


def dmarc_record(resolver: Dns, domain: str) -> dict[str, str] | None:
    """The DMARC policy for a From domain (RFC 7489 §6.6.3): its own record, else the organisational domain's.
    Exactly one record starting `v=DMARC1` counts; anything else is no policy."""
    for where in dict.fromkeys((domain, org_domain(domain))):
        records = [r for r in resolver.query(f"_dmarc.{where}", "TXT") if re.match(r"\s*v\s*=\s*DMARC1\s*(;|$)", r)]
        if len(records) == 1:
            tags = {}
            for part in records[0].split(";"):
                key, _, value = part.partition("=")
                if key.strip():
                    tags.setdefault(key.strip().lower(), value.strip().lower())
            return tags
        if records:
            return None
    return None


# --- reading the message -------------------------------------------------------------------------------------------


def headers(raw: bytes) -> Message:
    return BytesParser(policy=compat32).parsebytes(raw, headersonly=True)


def from_address(msg: Message) -> tuple[str, bool]:
    """(the From address, whether it's exactly one plain address in exactly one From header). Several From headers or
    addresses, a group, or an address that isn't one can't be verified: whose would it be?"""
    values = [str(v) for v in msg.get_all("From") or []]
    found = [a for _, a in getaddresses(values) if a]
    first = (found[0] if found else "").strip().lower()
    return first, len(values) == 1 and len(found) == 1 and bool(ADDRESS.match(first))


def _dkim_domains(raw: bytes, resolver: Dns) -> tuple[list[str], list[str]]:
    """(the d= domains of the signatures that verify and cover From without l=, what the others did)."""
    count = sum(1 for k, _ in dkim.DKIM(raw).headers if k.lower() == b"dkim-signature")  # nothing verified yet: just counted
    good, bad = [], []
    for idx in range(min(count, MAX_SIGNATURES)):
        checker = dkim.DKIM(raw, minkey=1024, timeout=int(DNS_TIMEOUT))
        try:
            ok = checker.verify(idx=idx, dnsfunc=_dkim_dns(resolver))
        except Exception:  # dkim.DKIMException and malformed keys or headers alike: this signature doesn't count
            ok = False
        domain = (checker.domain or b"?").decode("ascii", "replace").lower()
        fields = checker.signature_fields or {}
        if ok and b"l" not in fields and b"from" in (checker.include_headers or ()):
            good.append(domain)
        else:
            bad.append(domain if not ok else f"{domain} (l= or From unsigned)")
    return good, bad


_BY = re.compile(r"\bby\s+([A-Za-z0-9.-]+)", re.I)
_FROM = re.compile(r"^\s*from\s+(\S+)[^\[]*\[(?:IPv6:)?([0-9A-Fa-f:.]+)\]", re.I)


def _client(msg: Message, received_by: Iterable[str]) -> tuple[str, str] | None:
    """(client IP, its HELO name) from the topmost Received header written by one of your receiving hosts, if it names
    a public IP. Anything below that header is the sender's to write; anything else is unsure."""
    hosts = {h.lower().rstrip(".") for h in received_by}
    for value in msg.get_all("Received") or []:
        text = " ".join(str(value).split())
        by = _BY.search(text)
        if not by or by.group(1).lower().rstrip(".") not in hosts:
            continue
        found = _FROM.match(text)
        try:
            if found and ipaddress.ip_address(found.group(2)).is_global:
                return found.group(2), found.group(1).strip("()")
        except ValueError:
            pass
        return None  # the topmost one decides: never read further down
    return None


def _mail_from(msg: Message) -> str | None:
    """The envelope sender your delivery agent recorded (the topmost Return-Path); None for a bounce (<>)."""
    value = msg.get("Return-Path")
    if value is None:
        return None
    found = [a for _, a in getaddresses([str(value)]) if a]
    return found[0].lower() if found and "@" in found[0] else None


def _trusted_verdict(msg: Message, authserv_id: str, from_domain: str) -> bool:
    """Your receiving server's own dmarc=pass for the From domain, in the one Authentication-Results header carrying its
    authserv-id. Any other could be the sender's: never read. Two or more with your id mean your server let one through
    that it should have removed (RFC 8601 §5): which is its own can't be told, so none counts.

    staff-engineer: a server that adds no header of its own and removes none would let a sender's forgery through as the
    only one; that's why the authserv-id is opt-in, for a receiver known to remove them, and loam's own DKIM check
    doesn't need it."""
    context = authres.FeatureContext(authres.dmarc)
    ours = []
    for value in msg.get_all("Authentication-Results") or []:
        try:
            header = context.parse_value(" ".join(str(value).split()))
        except Exception:  # unparseable: someone else's, or broken; it says nothing
            continue
        if (header.authserv_id or "").lower() == authserv_id.lower():
            ours.append(header)
    if len(ours) != 1:
        return False
    for result in ours[0].results:
        if result.method == "dmarc" and result.result == "pass":
            header_from = next((p.value for p in result.properties if (p.type, p.name) == ("header", "from")), "")
            if (header_from or "").lower().rstrip(".") == from_domain:
                return True
    return False


def verify(raw: bytes, resolver: Dns, *, authserv_id: str | None = None, received_by: Iterable[str] = ()) -> Sender:
    """Who the message is from, and whether DMARC proves it (see the module). Never raises."""
    try:
        msg = headers(raw)
        address, single = from_address(msg)
    except Exception:
        return Sender("", False, "dmarc: unreadable headers")
    if not single:
        return Sender(address, False, "not one From address")
    domain = address.rsplit("@", 1)[1].rstrip(".")
    try:
        if authserv_id and _trusted_verdict(msg, authserv_id, domain):
            return Sender(address, True, f"dmarc=pass ({authserv_id})")
        policy = dmarc_record(resolver, domain)
        if policy is None:
            return Sender(address, False, f"dmarc=none (no DMARC record for {domain})")
        good, bad = _dkim_domains(raw, resolver)
        for signer in good:
            if aligned(signer, domain, policy.get("adkim", "r")):
                return Sender(address, True, f"dmarc=pass (dkim {signer})")
        why = [f"dkim {', '.join(good + bad)}: not aligned or failed" if good or bad else "no dkim"]
        received_by = list(received_by)
        if received_by:
            client, mail_from = _client(msg, received_by), _mail_from(msg)
            if client and mail_from:
                envelope = mail_from.rsplit("@", 1)[1]
                if aligned(envelope, domain, policy.get("aspf", "r")):
                    result = _spf(resolver, client[0], mail_from, client[1])
                    if result == "pass":
                        return Sender(address, True, f"dmarc=pass (spf {envelope}, client {client[0]})")
                    why.append(f"spf {envelope} for {client[0]}: {result}")
                else:
                    why.append(f"spf {envelope}: not aligned")
            else:
                why.append("spf: no client in your server's Received header")
        return Sender(address, False, f"dmarc=fail ({'; '.join(why)})")
    except DnsError:
        return Sender(address, False, "dmarc=temperror (DNS)")
    except Exception as exc:  # unsure: not proven
        return Sender(address, False, f"dmarc: check failed ({type(exc).__name__})")
