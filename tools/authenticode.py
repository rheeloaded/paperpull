"""The Authenticode signature of a Windows program, read and checked on any
system, for tools/windows_sign.py.

    check_signed(unsigned, signed, pin) -> dict

holds a file the signing PC sent back to the file it was sent, and raises
NotSigned unless the two are the same program but for one signature, made
by exactly the pinned certificate over that program, with an RFC 3161
timestamp over that signature. It returns who signed, who timestamped and
when, for the job's record.

It is not Windows' own check, which also follows the certificate to a root
it trusts and asks whether anything was revoked. The signing PC and the
package run both ask Windows that. This is the check of the machine that
drives them, made from the bytes alone, so neither of those two can hand
over a file that differs from the one that was built.

Only what signtool writes for `/fd SHA256 /tr ... /td SHA256` with an RSA
key is read. Anything else, a second signature included, is refused rather
than guessed at.
"""
from __future__ import annotations

import datetime
import hashlib

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID

# Everything here is in cryptography 41, the oldest this has been run with
# (Ubuntu 24.04's python3-cryptography is 41.0.7).


class NotSigned(Exception):
    """The file is not the one sent, signed as pinned."""


# -- the program itself ------------------------------------------------------------

def _u16(data: bytes, at: int) -> int:
    return int.from_bytes(data[at:at + 2], "little")


def _u32(data: bytes, at: int) -> int:
    return int.from_bytes(data[at:at + 4], "little")


def pe_layout(data: bytes) -> tuple[int, int, int, int]:
    """(where the checksum is, where the certificate table's entry is, the
    table's offset, its size) of a PE file."""
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise NotSigned("not a Windows program")
    pe = _u32(data, 0x3C)
    if pe + 24 > len(data) or data[pe:pe + 4] != b"PE\0\0":
        raise NotSigned("not a Windows program")
    opt = pe + 24
    magic = _u16(data, opt)
    if magic == 0x10B:
        count_at, dirs = opt + 92, opt + 96
    elif magic == 0x20B:
        count_at, dirs = opt + 108, opt + 112
    else:
        raise NotSigned("a Windows program of a kind this does not read")
    if _u32(data, count_at) < 5 or dirs + 40 > len(data):
        raise NotSigned("a Windows program with no certificate table entry")
    entry = dirs + 4 * 8
    return opt + 64, entry, _u32(data, entry), _u32(data, entry + 4)


def product_version(data: bytes) -> str:
    """The ProductVersion a program's version resource names, as Windows
    shows it in the file's properties. Raises NotSigned when there is none.
    The resource is inside what the signature covers."""
    checksum, entry, _, _ = pe_layout(data)
    pe = _u32(data, 0x3C)
    opt = pe + 24
    dirs = entry - 4 * 8
    sections_at = opt + _u16(data, pe + 20)
    sections = [(_u32(data, at + 12), max(_u32(data, at + 8), _u32(data, at + 16)), _u32(data, at + 20))
                for at in range(sections_at, sections_at + 40 * _u16(data, pe + 6), 40)]

    def offset(rva: int, size: int) -> int:
        for start, length, raw in sections:
            if start <= rva and rva + size <= start + length:
                at = raw + rva - start
                if at + size <= len(data):
                    return at
        raise NotSigned("a version resource outside the program")

    root_rva, root_size = _u32(data, dirs + 2 * 8), _u32(data, dirs + 2 * 8 + 4)
    if not root_rva or not root_size:
        raise NotSigned("the program has no resources, so no version")
    root = offset(root_rva, root_size)

    def entries(at: int) -> list:
        count = _u16(data, at + 12) + _u16(data, at + 14)
        if at + 16 + 8 * count > len(data):
            raise NotSigned("a version resource that does not fit")
        return [(_u32(data, e), _u32(data, e + 4)) for e in range(at + 16, at + 16 + 8 * count, 8)]

    def first_below(at: int, name: int = None) -> int:
        for ident, target in entries(at):
            if name is None or ident == name:
                return target
        raise NotSigned("the program has no version resource")

    level = first_below(root, 16)          # RT_VERSION
    for _ in range(2):                     # its name, then its language
        if not level & 0x80000000:
            raise NotSigned("a version resource of a shape this does not read")
        level = first_below(root + (level & 0x7FFFFFFF))
    if level & 0x80000000 or root + level + 16 > len(data):
        raise NotSigned("a version resource of a shape this does not read")
    rva, size = _u32(data, root + level), _u32(data, root + level + 4)
    blob = data[offset(rva, size):][:size]
    key = "ProductVersion\0".encode("utf-16-le")
    found = blob.find(key)
    if found < 0:
        raise NotSigned("the version resource names no ProductVersion")
    at = found + len(key)
    at += -at % 4                          # the value starts on four bytes
    end = at
    while end + 1 < len(blob) and blob[end:end + 2] != b"\0\0":
        end += 2
    return blob[at:end].decode("utf-16-le", "replace").strip()


def _without_signature(data: bytes) -> tuple[bytes, int, int]:
    """The file with its checksum and certificate table entry zeroed and
    the table cut off, with the table's offset and size."""
    checksum, entry, at, size = pe_layout(data)
    out = bytearray(data)
    out[checksum:checksum + 4] = b"\0" * 4
    out[entry:entry + 8] = b"\0" * 8
    if size:
        if at + size != len(data) or at % 8:
            raise NotSigned("the certificate table is not where signtool puts it, at the end")
        del out[at:]
    return bytes(out), at, size


def pe_digest(data: bytes, algorithm=hashlib.sha256) -> bytes:
    """The Authenticode digest, of everything but the checksum, the
    certificate table entry and the table."""
    checksum, entry, at, size = pe_layout(data)
    end = at if size else len(data)
    h = algorithm()
    h.update(data[:checksum])
    h.update(data[checksum + 4:entry])
    h.update(data[entry + 8:end])
    return h.digest()


def same_program(unsigned: bytes, signed: bytes) -> None:
    """Refuse a signed file that differs from the one sent by anything but
    its checksum, its certificate table and the zeros that align it."""
    before, _, size = _without_signature(unsigned)
    if size:
        raise NotSigned("the file sent to be signed was signed already")
    after, at, size = _without_signature(signed)
    if not size:
        raise NotSigned("the file came back with no signature")
    if not (len(before) <= len(after) < len(before) + 8) or after[:len(before)] != before \
            or after[len(before):].strip(b"\0"):
        raise NotSigned("the file came back changed, not only signed")


# -- DER, as far as a signature needs ----------------------------------------------

class _Node:
    __slots__ = ("tag", "head", "start", "end", "data")

    def __init__(self, data: bytes, tag: int, head: int, start: int, end: int):
        self.data, self.tag, self.head, self.start, self.end = data, tag, head, start, end

    @property
    def value(self) -> bytes:
        return self.data[self.start:self.end]

    @property
    def whole(self) -> bytes:
        return self.data[self.head:self.end]

    def kids(self) -> list:
        out, i = [], self.start
        while i < self.end:
            node = _read(self.data, i, self.end)
            out.append(node)
            i = node.end
        return out


def _read(data: bytes, at: int, limit: int | None = None) -> _Node:
    limit = len(data) if limit is None else limit
    if at + 2 > limit:
        raise NotSigned("the signature is cut short")
    tag = data[at]
    if tag & 0x1F == 0x1F:
        raise NotSigned("the signature holds a tag this does not read")
    n, i = data[at + 1], at + 2
    if n & 0x80:
        count = n & 0x7F
        if not 1 <= count <= 4 or i + count > limit:
            raise NotSigned("the signature holds a length this does not read")
        n, i = int.from_bytes(data[i:i + count], "big"), i + count
    if i + n > limit:
        raise NotSigned("the signature is cut short")
    return _Node(data, tag, at, i, i + n)


def _oid(node: _Node) -> str:
    if node.tag != 0x06:
        raise NotSigned("the signature holds something else where a name of a kind belongs")
    raw, parts, n = node.value, [], 0
    for b in raw:
        n = (n << 7) | (b & 0x7F)
        if not b & 0x80:
            parts.append(n)
            n = 0
    first = min(parts[0] // 40, 2)
    return ".".join(str(p) for p in [first, parts[0] - 40 * first] + parts[1:])


def _want(node: _Node, tag: int, what: str) -> _Node:
    if node.tag != tag:
        raise NotSigned("the signature's %s is not where it belongs" % what)
    return node


SIGNED_DATA = "1.2.840.113549.1.7.2"
SPC_INDIRECT_DATA = "1.3.6.1.4.1.311.2.1.4"
SPC_PE_IMAGE_DATA = "1.3.6.1.4.1.311.2.1.15"
CONTENT_TYPE = "1.2.840.113549.1.9.3"
MESSAGE_DIGEST = "1.2.840.113549.1.9.4"
RFC3161_TIMESTAMP = "1.3.6.1.4.1.311.3.3.1"
NESTED_SIGNATURE = "1.3.6.1.4.1.311.2.4.1"
TST_INFO = "1.2.840.113549.1.9.16.1.4"
DIGESTS = {"2.16.840.1.101.3.4.2.1": (hashlib.sha256, hashes.SHA256),
           "2.16.840.1.101.3.4.2.2": (hashlib.sha384, hashes.SHA384),
           "2.16.840.1.101.3.4.2.3": (hashlib.sha512, hashes.SHA512)}
SHA256 = "2.16.840.1.101.3.4.2.1"
RSA = {"1.2.840.113549.1.1.1", "1.2.840.113549.1.1.11", "1.2.840.113549.1.1.12",
       "1.2.840.113549.1.1.13"}


def _attributes(node: _Node) -> dict:
    out = {}
    for attr in node.kids():
        kind, values = _want(attr, 0x30, "attribute").kids()[:2]
        oid = _oid(kind)
        if oid in out:
            raise NotSigned("the signature names %s twice" % oid)
        out[oid] = _want(values, 0x31, "attribute values").kids()
    return out


def windows_name(name: x509.Name) -> str:
    """A certificate's name as Windows writes it, most particular part
    first, as Get-AuthenticodeSignature reports it and signer.json holds."""
    label = {"2.5.4.3": "CN", "2.5.4.10": "O", "2.5.4.11": "OU", "2.5.4.7": "L",
             "2.5.4.8": "S", "2.5.4.6": "C", "2.5.4.9": "STREET", "2.5.4.5": "SERIALNUMBER",
             "1.2.840.113549.1.9.1": "E"}
    parts = []
    for rdn in reversed(list(name.rdns)):
        for attr in rdn:
            parts.append("%s=%s" % (label.get(attr.oid.dotted_string, "OID." + attr.oid.dotted_string),
                                    attr.value))
    return ", ".join(parts)


def _signed_data(content_info: _Node, content_type: str):
    """(the content's node, its certificates, its one signer info) of a
    CMS SignedData whose content is of content_type."""
    kids = _want(content_info, 0x30, "content").kids()
    if len(kids) != 2 or _oid(kids[0]) != SIGNED_DATA:
        raise NotSigned("the signature is not a signed-data message")
    sd = _want(_want(kids[1], 0xA0, "signed data").kids()[0], 0x30, "signed data").kids()
    encap = _want(sd[2], 0x30, "content").kids()
    if _oid(encap[0]) != content_type or len(encap) != 2:
        raise NotSigned("the signature signs content of another kind")
    content = _want(encap[1], 0xA0, "content").kids()[0]
    certs, infos = [], None
    for node in sd[3:]:
        if node.tag == 0xA0:
            certs = [x509.load_der_x509_certificate(c.whole) for c in node.kids()]
        elif node.tag == 0x31:
            infos = node.kids()
    if not infos or len(infos) != 1:
        raise NotSigned("the signature has %d signers, not one" % len(infos or []))
    return content, certs, infos[0]


def _check_signer(info: _Node, certs: list, signed_over: bytes, content_type: str):
    """Check one signer info's signature over its signed attributes, and
    their digest of signed_over. (its certificate, its signature's bytes,
    its unsigned attributes)."""
    kids = info.kids()
    if _want(kids[0], 0x02, "version").value != b"\x01":
        raise NotSigned("the signer is named in a way this does not read")
    sid = _want(kids[1], 0x30, "signer").kids()
    issuer_der, serial = sid[0].whole, int.from_bytes(_want(sid[1], 0x02, "serial").value, "big", signed=True)
    digest_oid = _oid(_want(kids[2], 0x30, "digest").kids()[0])
    if digest_oid not in DIGESTS:
        raise NotSigned("the signature uses a digest this does not read")
    plain, kind = DIGESTS[digest_oid]
    attrs_node = _want(kids[3], 0xA0, "signed attributes")
    attrs = _attributes(attrs_node)
    sig_alg = _oid(_want(kids[4], 0x30, "signature algorithm").kids()[0])
    if sig_alg not in RSA:
        raise NotSigned("the signature is not an RSA signature")
    signature = _want(kids[5], 0x04, "signature").value
    unsigned = _attributes(kids[6]) if len(kids) > 6 and kids[6].tag == 0xA1 else {}
    if len(attrs.get(CONTENT_TYPE, [])) != 1 or _oid(attrs[CONTENT_TYPE][0]) != content_type:
        raise NotSigned("the signed attributes name another kind of content")
    if len(attrs.get(MESSAGE_DIGEST, [])) != 1 \
            or _want(attrs[MESSAGE_DIGEST][0], 0x04, "digest").value != plain(signed_over).digest():
        raise NotSigned("the signed attributes are not over this content")
    cert = next((c for c in certs if c.serial_number == serial
                 and c.issuer.public_bytes() == issuer_der), None)
    if cert is None:
        raise NotSigned("the signature does not carry its signer's certificate")
    key = cert.public_key()
    if not isinstance(key, rsa.RSAPublicKey):
        raise NotSigned("the signer's key is not an RSA key")
    try:
        key.verify(signature, b"\x31" + attrs_node.data[attrs_node.head + 1:attrs_node.end],
                   padding.PKCS1v15(), kind())
    except InvalidSignature:
        raise NotSigned("the signature does not verify")
    return cert, signature, unsigned


def _thumbprint(cert: x509.Certificate) -> str:
    return cert.fingerprint(hashes.SHA1()).hex().upper()


def _generalized(node: _Node) -> datetime.datetime:
    text = _want(node, 0x18, "time").value.decode("ascii")
    if not text.endswith("Z"):
        raise NotSigned("the timestamp's time is not in UTC")
    whole, _, fraction = text[:-1].partition(".")
    when = datetime.datetime.strptime(whole, "%Y%m%d%H%M%S").replace(tzinfo=datetime.timezone.utc)
    return when + datetime.timedelta(microseconds=int((fraction + "000000")[:6] or 0))


def _timestamp(values: list, signature: bytes, pin: dict) -> dict:
    if len(values) != 1:
        raise NotSigned("the signature carries %d timestamps, not one" % len(values))
    tst, certs, info = _signed_data(values[0], TST_INFO)
    tst_der = _want(tst, 0x04, "timestamp").value
    cert, _, _ = _check_signer(info, certs, tst_der, TST_INFO)
    fields = _read(tst_der, 0).kids()
    imprint = fields[2].kids()
    kind = _oid(imprint[0].kids()[0])
    if kind not in DIGESTS or _want(imprint[1], 0x04, "imprint").value != DIGESTS[kind][0](signature).digest():
        raise NotSigned("the timestamp is not over this signature")
    if kind != SHA256:
        raise NotSigned("the timestamp's digest is not SHA-256")
    subject = windows_name(cert.subject)
    end = pin.get("timestamp_subject_end", "")
    if end and not subject.endswith(end):
        raise NotSigned("the timestamp is by %s" % subject)
    when = _generalized(fields[4])
    _check_timestamp_chain(cert, certs, pin, when)
    return {"when": when, "by": subject}


def _spki_sha256(cert: x509.Certificate) -> str:
    return hashlib.sha256(cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()


def _valid_from(cert: x509.Certificate) -> datetime.datetime:
    at = getattr(cert, "not_valid_before_utc", None)
    return at if at is not None else cert.not_valid_before.replace(tzinfo=datetime.timezone.utc)


def _valid_to(cert: x509.Certificate) -> datetime.datetime:
    at = getattr(cert, "not_valid_after_utc", None)
    return at if at is not None else cert.not_valid_after.replace(tzinfo=datetime.timezone.utc)


def _issued_by(cert: x509.Certificate, issuer: x509.Certificate) -> bool:
    try:
        cert.verify_directly_issued_by(issuer)
        return True
    except (ValueError, TypeError, InvalidSignature):
        return False


def _time_stamping(cert: x509.Certificate) -> bool:
    try:
        usage = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    except x509.ExtensionNotFound:
        return False
    return ExtendedKeyUsageOID.TIME_STAMPING in usage


def _a_ca(cert: x509.Certificate) -> bool:
    """basicConstraints says CA, and keyUsage, when there is one, allows
    signing certificates."""
    try:
        if not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
            return False
    except x509.ExtensionNotFound:
        return False
    try:
        return cert.extensions.get_extension_for_class(x509.KeyUsage).value.key_cert_sign
    except x509.ExtensionNotFound:
        return True


def _check_timestamp_chain(tsa: x509.Certificate, certs: list, pin: dict, when: datetime.datetime) -> None:
    """The timestamp's certificate, for time stamping, issued by a CA for
    time stamping that the pinned root's key signed. The root is pinned by
    its key, which the token carries in a certificate of the root's own or
    a cross-signed one, and by its name."""
    root_key = pin.get("timestamp_root_spki_sha256")
    if not root_key or not pin.get("timestamp_root"):
        raise NotSigned("the pin names no timestamp root")
    if not _time_stamping(tsa):
        raise NotSigned("the timestamp's certificate is not for time stamping")
    if not _valid_from(tsa) <= when <= _valid_to(tsa):
        raise NotSigned("the timestamp is outside its own certificate's time")
    ca = next((c for c in certs if c.subject == tsa.issuer and _issued_by(tsa, c)), None)
    if ca is None:
        raise NotSigned("the timestamp's certificate is not issued by a CA the token carries")
    if not _time_stamping(ca):
        raise NotSigned("the timestamp's CA is not for time stamping")
    if not _a_ca(ca):
        raise NotSigned("the timestamp's CA is not a CA by its own certificate")
    if not _valid_from(ca) <= when <= _valid_to(ca):
        raise NotSigned("the timestamp is outside its CA's time")
    root = next((c for c in certs if _spki_sha256(c) == root_key.lower()), None)
    if root is None or windows_name(root.subject) != pin.get("timestamp_root") or not _issued_by(ca, root):
        raise NotSigned("the timestamp's CA is not issued by the pinned root, %s" % pin.get("timestamp_root"))


def read_signature(signed: bytes) -> dict:
    """The certificate table's one PKCS#7 signature, checked over the
    program it is in, with what it says. No pin is checked here."""
    _, _, at, size = pe_layout(signed)
    if not size:
        raise NotSigned("the file carries no signature")
    # The digest stops where the table starts, so anything after the table
    # would be unsigned. The table, its alignment zeros included, is last.
    if at + size != len(signed) or at % 8:
        raise NotSigned("the certificate table is not where signtool puts it, at the end")
    table = signed[at:at + size]
    length, revision, kind = _u32(table, 0), _u16(table, 4), _u16(table, 6)
    if revision != 0x0200 or kind != 0x0002 or not 8 < length <= size or size - length >= 8:
        raise NotSigned("the certificate table holds something other than one signature")
    message = _read(table, 8, length)
    # The one signature and then nothing but the zeros that align the table.
    rest = table[message.end:]
    if len(rest) >= 8 or rest.strip(b"\0"):
        raise NotSigned("the certificate table holds more than one signature and its alignment")
    content, certs, info = _signed_data(message, SPC_INDIRECT_DATA)
    spc = _want(content, 0x30, "program digest").kids()
    if _oid(_want(spc[0], 0x30, "program data").kids()[0]) != SPC_PE_IMAGE_DATA:
        raise NotSigned("the signature is not a program's")
    digest_info = _want(spc[1], 0x30, "program digest").kids()
    if _oid(digest_info[0].kids()[0]) != SHA256:
        raise NotSigned("the program's digest is not SHA-256")
    if _want(digest_info[1], 0x04, "program digest").value != pe_digest(signed):
        raise NotSigned("the signature is over another program")
    cert, signature, unsigned = _check_signer(info, certs, content.value, SPC_INDIRECT_DATA)
    if NESTED_SIGNATURE in unsigned:
        raise NotSigned("the file carries a second signature")
    if RFC3161_TIMESTAMP not in unsigned:
        raise NotSigned("the signature carries no RFC 3161 timestamp")
    return {"cert": cert, "signature": signature, "timestamp_values": unsigned[RFC3161_TIMESTAMP]}


def check_signed(unsigned: bytes, signed: bytes, pin: dict) -> dict:
    """What check_signed's caller records: the signer's thumbprint, subject
    and issuer, and the timestamp's time and signer. Raises NotSigned."""
    same_program(unsigned, signed)
    return check_signature(signed, pin)


def check_signature(signed: bytes, pin: dict) -> dict:
    """check_signed for a file whose unsigned bytes are not at hand, as a
    release has only the signed installer: the signature over the program
    it is in, by the pinned certificate, timestamped as pinned."""
    found = read_signature(signed)
    cert = found["cert"]
    thumb, subject, issuer = _thumbprint(cert), windows_name(cert.subject), windows_name(cert.issuer)
    if thumb != pin["thumbprint"].upper() or subject != pin["subject"] or issuer != pin["issuer"]:
        raise NotSigned("signed by %s (%s), from %s, not the pinned certificate" % (subject, thumb, issuer))
    stamp = _timestamp(found["timestamp_values"], found["signature"], pin)
    valid_from = _valid_from(cert)
    valid_to = _valid_to(cert)
    if not valid_from <= stamp["when"] <= valid_to:
        raise NotSigned("timestamped %s, outside the certificate's %s to %s"
                        % (stamp["when"].isoformat(), valid_from.isoformat(), valid_to.isoformat()))
    return {"thumbprint": thumb, "subject": subject, "issuer": issuer,
            "timestamp": stamp["when"].strftime("%Y-%m-%dT%H:%M:%SZ"), "timestamp_by": stamp["by"]}
