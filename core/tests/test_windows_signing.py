"""Windows releases are signed on the maintainer's signing PC with the
Certum certificate held in SimplySign (tools/windows_sign.py, the agent in
packaging/windows_signing). Nothing here touches the network or the PC.

What comes back from the PC is checked from its bytes alone
(tools/authenticode.py): the same program that was sent, with one signature
by exactly the pinned certificate over it, and an RFC 3161 timestamp over
that signature. The signatures here are made in the test, with a
certificate made for it, the way signtool lays them out.
"""
import base64
import datetime
import hashlib
import io
import json
import os
import re
import shlex
import struct
import subprocess
import sys
import urllib.parse
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import authenticode  # noqa: E402
import windows_sign  # noqa: E402

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import padding, rsa  # noqa: E402
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID  # noqa: E402

SIGNING = REPO / "packaging" / "windows_signing"
FILES = windows_sign.fixed_files((SIGNING / "files.txt").read_text(encoding="ascii"))


# -- the list of files to sign ---------------------------------------------------------

def test_the_list_to_sign_is_the_build_jobs_list():
    """The stage run copies out, and the agent accepts, exactly the files
    the Azure build job sets aside, which core/tests holds to what
    python-build-standalone leaves unsigned."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_desktop_package_python as pkg
    assert FILES == list(pkg.SIGNED)
    assert FILES == pkg._set_aside_list(pkg._windows_steps())
    workflow = (REPO / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    assert workflow.count(r"Get-Content ci\packaging\windows_signing\files.txt") == 2, "the stage and the package job"


def test_the_agent_installs_exactly_its_files():
    install = (SIGNING / "install.ps1").read_text(encoding="ascii")
    names = re.search(r"\$Names = @\(([^)]*)\)", install).group(1)
    assert sorted(re.findall(r"'([^']+)'", names)) == sorted(windows_sign.AGENT_FILES)
    assert sorted(p.name for p in SIGNING.iterdir() if p.is_file()) == sorted(windows_sign.AGENT_FILES)


def test_the_agent_scripts_are_ascii_for_windows_powershell():
    """Windows PowerShell 5.1 reads a script with no byte order mark as
    the PC's code page, so anything past ASCII could read as something
    else."""
    for p in list(SIGNING.glob("*.ps1")) + list(SIGNING.glob("tests/*.ps1")):
        p.read_bytes().decode("ascii")


def test_the_agent_anchors_every_pattern_at_the_very_end():
    """In .NET a pattern ending in $ also matches before a final newline,
    so "0.78.0\\n" would pass for a version. \\z does not."""
    for p in SIGNING.glob("*.ps1"):
        text = p.read_text(encoding="ascii")
        assert not re.findall(r"-c?(?:not)?match '\^[^']*\$'", text), p.name


# -- which jobs may be signed ------------------------------------------------------------

CASES = json.loads((SIGNING / "tests" / "job_cases.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_orchestrator_and_the_agent_take_the_same_jobs(case):
    """test_validation.ps1 runs the same cases through the agent's
    Test-Job on the signing PC (python tools/windows_sign.py test-agent)."""
    why = windows_sign.check_job(json.loads(case["json"]), FILES)
    assert (why is None) == case["ok"], why


def test_the_cases_cover_both_phases_and_every_field():
    taken = [c for c in CASES if c["ok"]]
    assert {json.loads(c["json"])["phase"] for c in taken} == {1, 2}
    refused = " ".join(c["name"] for c in CASES if not c["ok"])
    for word in ("kind", "version", "commit", "run id", "phase", "job id", "file", "hash", "package run"):
        assert word in refused, word


# -- a signature like signtool's, made here ----------------------------------------------

def _der(tag, content):
    n = len(content)
    if n < 0x80:
        head = bytes([n])
    else:
        raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
        head = bytes([0x80 | len(raw)]) + raw
    return bytes([tag]) + head + content


def _seq(*items):
    return _der(0x30, b"".join(items))


def _set(*items):
    return _der(0x31, b"".join(sorted(items)))


def _int(n):
    return _der(0x02, n.to_bytes(max(1, (n.bit_length() + 8) // 8), "big"))


def _oid(dotted):
    parts = [int(p) for p in dotted.split(".")]
    out = bytes([parts[0] * 40 + parts[1]])
    for p in parts[2:]:
        chunk = [p & 0x7F]
        p >>= 7
        while p:
            chunk.insert(0, 0x80 | (p & 0x7F))
            p >>= 7
        out += bytes(chunk)
    return _der(0x06, out)


def _octets(b):
    return _der(0x04, b)


def _ctx(n, content):
    return _der(0xA0 + n, content)


NULL = b"\x05\x00"
SHA256_ALG = _seq(_oid(authenticode.SHA256), NULL)
RSA_ALG = _seq(_oid("1.2.840.113549.1.1.1"), NULL)


def _name(cn, o, rest=()):
    return x509.Name([x509.NameAttribute(k, v) for k, v in rest] +
                     [x509.NameAttribute(NameOID.ORGANIZATION_NAME, o), x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _cert(subject, issuer, key, signer_key, days=(-14, 351), time_stamping=False, ca=False, cert_sign=None):
    now = datetime.datetime(2026, 12, 15, tzinfo=datetime.timezone.utc)
    b = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(key.public_key())
         .serial_number(x509.random_serial_number())
         .not_valid_before(now + datetime.timedelta(days=days[0]))
         .not_valid_after(now + datetime.timedelta(days=days[1])))
    if time_stamping:
        b = b.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.TIME_STAMPING]), critical=True)
    if ca:
        b = b.add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
    if cert_sign is not None:
        b = b.add_extension(x509.KeyUsage(digital_signature=not cert_sign, content_commitment=False,
                                          key_encipherment=False, data_encipherment=False, key_agreement=False,
                                          key_cert_sign=cert_sign, crl_sign=cert_sign, encipher_only=False,
                                          decipher_only=False), critical=True)
    return b.sign(signer_key, hashes.SHA256())


def _spki(key):
    return hashlib.sha256(key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()


class Keys:
    def __init__(self):
        new = lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)  # noqa: E731
        self.ca_key, self.key, self.tsa_key, self.other_key = new(), new(), new(), new()
        ca_name = _name("Test Code Signing CA", "Test CA Org", [(NameOID.COUNTRY_NAME, "PL")])
        self.subject = _name("Test Publisher LLC", "Test Publisher LLC", [
            (NameOID.COUNTRY_NAME, "US"), (NameOID.STATE_OR_PROVINCE_NAME, "Virginia"),
            (NameOID.LOCALITY_NAME, "Richmond")])
        self.ca = _cert(ca_name, ca_name, self.ca_key, self.ca_key)
        self.cert = _cert(self.subject, ca_name, self.key, self.ca_key)
        self.other = _cert(self.subject, ca_name, self.other_key, self.ca_key)
        # The timestamp's chain, a root, a CA for time stamping and the
        # authority, as Certum's is.
        self.root_key, self.ts_ca_key = new(), new()
        self.root_name = _name("Test Trusted Root", "Test Root Org", [(NameOID.COUNTRY_NAME, "PL")])
        self.ts_ca_name = _name("Test Timestamping CA", "Test CA Org", [(NameOID.COUNTRY_NAME, "PL")])
        self.root = _cert(self.root_name, self.root_name, self.root_key, self.root_key, days=(-3000, 3000),
                          ca=True, cert_sign=True)
        self.ts_ca = _cert(self.ts_ca_name, self.root_name, self.ts_ca_key, self.root_key, days=(-2000, 3000),
                           time_stamping=True, ca=True, cert_sign=True)
        self.tsa_name = _name("Test Timestamp 2026", "Test CA Org", [(NameOID.COUNTRY_NAME, "PL")])
        self.tsa = _cert(self.tsa_name, self.ts_ca_name, self.tsa_key, self.ts_ca_key, days=(-300, 3000),
                         time_stamping=True)
        self.ts_chain = (self.ts_ca, self.root)
        self.pin = {"thumbprint": self.cert.fingerprint(hashes.SHA1()).hex().upper(),
                    "subject": "CN=Test Publisher LLC, O=Test Publisher LLC, L=Richmond, S=Virginia, C=US",
                    "issuer": "CN=Test Code Signing CA, O=Test CA Org, C=PL",
                    "timestamp_subject_end": ", O=Test CA Org, C=PL",
                    "timestamp_root": "CN=Test Trusted Root, O=Test Root Org, C=PL",
                    "timestamp_root_spki_sha256": _spki(self.root_key)}


def shared_keys() -> Keys:
    """One set of test keys for every test here and in the release tests,
    kept where this file loaded twice, under two names, finds the same."""
    import types
    held = sys.modules.setdefault("_paperpull_test_signing_keys", types.ModuleType("_paperpull_test_signing_keys"))
    if not hasattr(held, "keys"):
        held.keys = Keys()
    return held.keys


@pytest.fixture(scope="module")
def keys():
    return shared_keys()


def _signed_data(content_oid, content, cert, key, digest, extra_certs=(), unsigned=b"", content_type=None):
    attrs = (_seq(_oid(authenticode.CONTENT_TYPE), _set(_oid(content_type or content_oid))) +
             _seq(_oid(authenticode.MESSAGE_DIGEST), _set(_octets(digest))))
    signature = key.sign(_der(0x31, attrs), padding.PKCS1v15(), hashes.SHA256())
    info = _seq(_int(1), _seq(cert.issuer.public_bytes(), _int(cert.serial_number)), SHA256_ALG,
                _der(0xA0, attrs), RSA_ALG, _octets(signature), unsigned)
    certs = b"".join(c.public_bytes(serialization.Encoding.DER) for c in (cert,) + tuple(extra_certs))
    sd = _seq(_int(1), _set(SHA256_ALG), _seq(_oid(content_oid), _ctx(0, content)), _ctx(0, certs), _set(info))
    return _seq(_oid(authenticode.SIGNED_DATA), _ctx(0, sd)), signature


def _timestamp(keys, signature, when=b"20261215130804Z", over=None, tsa=None, tsa_key=None, chain=None):
    imprint = hashlib.sha256(over if over is not None else signature).digest()
    tst = _seq(_int(1), _oid("1.2.3.4"), _seq(SHA256_ALG, _octets(imprint)), _int(7), _der(0x18, when))
    token, _ = _signed_data(authenticode.TST_INFO, _octets(tst), tsa or keys.tsa, tsa_key or keys.tsa_key,
                            hashlib.sha256(tst).digest(), extra_certs=keys.ts_chain if chain is None else chain)
    return token


def _program(body=b"PaperPull" * 97, version=None):
    """A PE32+ file, as small as the reader needs, of an odd length so
    signing has to align it. With version, its one section is a resource
    tree holding a version resource whose ProductVersion is version."""
    if version is not None:
        rsrc = bytearray()
        for ident, target in ((16, 0x80000000 | 24), (1, 0x80000000 | 48), (0x409, 72)):
            rsrc += struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", ident, target)
        key = "ProductVersion\0".encode("utf-16-le")
        blob = bytearray(b"\0" * 6) + key
        blob += b"\0" * (-len(blob) % 4) + (version + "\0").encode("utf-16-le")
        rsrc += struct.pack("<IIII", 0x1000 + 88, len(blob), 0, 0) + blob
        body = bytes(rsrc) + body
    head = bytearray(0x40)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x40)
    coff = struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, 240, 0x22)
    opt = bytearray(240)
    struct.pack_into("<H", opt, 0, 0x20B)
    struct.pack_into("<I", opt, 64, 0x1234)            # a checksum
    struct.pack_into("<I", opt, 108, 16)               # sixteen data directories
    section = bytearray(40)
    section[:5] = b".text"
    if version is not None:
        section[:5] = b".rsrc"
        at = 0x40 + 4 + len(coff) + len(opt) + len(section)
        struct.pack_into("<IIII", section, 8, len(body), 0x1000, len(body), at)
        struct.pack_into("<II", opt, 112 + 2 * 8, 0x1000, 88 + len(blob))
    data = bytes(head) + b"PE\0\0" + coff + bytes(opt) + bytes(section) + body
    return data + (b"\x01" if len(data) % 8 == 0 else b"")


def sign(keys, unsigned, *, cert=None, key=None, timestamp=True, stamp=None, nested=False, tamper=None):
    """unsigned signed as signtool would. tamper(bytes) -> bytes runs on
    the program before its digest is taken, so the signature is over it."""
    cert, key = cert or keys.cert, key or keys.key
    data = bytearray(unsigned + b"\0" * (-len(unsigned) % 8))
    if tamper:
        data = bytearray(tamper(bytes(data)))
    digest = authenticode.pe_digest(bytes(data))
    spc = _seq(_seq(_oid(authenticode.SPC_PE_IMAGE_DATA), _seq(_der(0x03, b"\x00"))),
               _seq(SHA256_ALG, _octets(digest)))
    spc_value = authenticode._read(spc, 0).value
    unsigned_attrs = b""
    # The signature's own bytes are needed for the timestamp, so sign once
    # without, then again with the attributes, which the signature does not cover.
    _, signature = _signed_data(authenticode.SPC_INDIRECT_DATA, spc, cert, key, hashlib.sha256(spc_value).digest())
    attrs = []
    if timestamp:
        attrs.append(_seq(_oid(authenticode.RFC3161_TIMESTAMP), _set(stamp or _timestamp(keys, signature))))
    if nested:
        attrs.append(_seq(_oid(authenticode.NESTED_SIGNATURE), _set(_seq(_oid("1.2.3")))))
    if attrs:
        unsigned_attrs = _der(0xA1, b"".join(attrs))
    pkcs7, _ = _signed_data(authenticode.SPC_INDIRECT_DATA, spc, cert, key, hashlib.sha256(spc_value).digest(),
                            extra_certs=(keys.ca,), unsigned=unsigned_attrs)
    table = struct.pack("<IHH", 8 + len(pkcs7), 0x0200, 2) + pkcs7
    table += b"\0" * (-len(table) % 8)
    checksum, entry, _, _ = authenticode.pe_layout(bytes(data))
    struct.pack_into("<II", data, entry, len(data), len(table))
    struct.pack_into("<I", data, checksum, 0xBEEF)
    return bytes(data) + table


def test_a_file_signed_as_pinned_is_taken(keys):
    plain = _program()
    found = authenticode.check_signed(plain, sign(keys, plain), keys.pin)
    assert found == {"thumbprint": keys.pin["thumbprint"], "subject": keys.pin["subject"],
                     "issuer": keys.pin["issuer"], "timestamp": "2026-12-15T13:08:04Z",
                     "timestamp_by": "CN=Test Timestamp 2026, O=Test CA Org, C=PL"}


def test_a_file_already_aligned_is_taken_too(keys):
    plain = _program(b"x" * 64)
    plain = plain[:len(plain) - len(plain) % 8]
    assert len(plain) % 8 == 0
    authenticode.check_signed(plain, sign(keys, plain), keys.pin)


def _refused(keys, plain, signed, says, pin=None):
    with pytest.raises(authenticode.NotSigned, match=says):
        authenticode.check_signed(plain, signed, pin or keys.pin)


def test_a_file_changed_and_signed_is_refused(keys):
    """The signing PC signed something else, validly. The bytes differ
    from the file sent, so it is not the program that was built."""
    plain = _program()
    changed = sign(keys, plain, tamper=lambda d: d[:-16] + b"EVIL" + d[-12:])
    _refused(keys, plain, changed, "changed, not only signed")
    longer = sign(keys, plain + b"\0" * 8)
    _refused(keys, plain, longer, "changed, not only signed")


def test_a_file_changed_after_signing_is_refused(keys):
    plain = _program()
    signed = bytearray(sign(keys, plain))
    signed[0x200] ^= 1
    _refused(keys, plain, bytes(signed), "changed")
    # The same change in the file sent too: the program then matches and
    # the signature is what no longer fits.
    altered = bytearray(plain)
    altered[0x200] ^= 1
    _refused(keys, bytes(altered), bytes(signed), "over another program")


def test_another_certificate_with_the_same_name_is_refused(keys):
    plain = _program()
    _refused(keys, plain, sign(keys, plain, cert=keys.other, key=keys.other_key), "not the pinned certificate")


def test_a_pin_on_another_name_or_issuer_refuses(keys):
    plain = _program()
    signed = sign(keys, plain)
    for change in ({"subject": keys.pin["subject"].replace("Richmond", "Norfolk")},
                   {"issuer": "CN=Certum Code Signing 2021 CA, O=Asseco Data Systems S.A., C=PL"},
                   {"thumbprint": "A873151231CDFCC55DA88CFC05C0DEE0C66D4021"}):
        _refused(keys, plain, signed, "not the pinned certificate", dict(keys.pin, **change))


def test_a_signature_its_key_did_not_make_is_refused(keys):
    """The pinned certificate carried, and the signature by another key."""
    plain = _program()
    data = plain + b"\0" * (-len(plain) % 8)
    digest = authenticode.pe_digest(data)
    spc = _seq(_seq(_oid(authenticode.SPC_PE_IMAGE_DATA)), _seq(SHA256_ALG, _octets(digest)))
    spc_value = authenticode._read(spc, 0).value
    attrs = (_seq(_oid(authenticode.CONTENT_TYPE), _set(_oid(authenticode.SPC_INDIRECT_DATA))) +
             _seq(_oid(authenticode.MESSAGE_DIGEST), _set(_octets(hashlib.sha256(spc_value).digest()))))
    forged = keys.other_key.sign(_der(0x31, attrs), padding.PKCS1v15(), hashes.SHA256())
    info = _seq(_int(1), _seq(keys.cert.issuer.public_bytes(), _int(keys.cert.serial_number)), SHA256_ALG,
                _der(0xA0, attrs), RSA_ALG, _octets(forged))
    sd = _seq(_int(1), _set(SHA256_ALG), _seq(_oid(authenticode.SPC_INDIRECT_DATA), _ctx(0, spc)),
              _ctx(0, keys.cert.public_bytes(serialization.Encoding.DER)), _set(info))
    pkcs7 = _seq(_oid(authenticode.SIGNED_DATA), _ctx(0, sd))
    table = struct.pack("<IHH", 8 + len(pkcs7), 0x0200, 2) + pkcs7
    table += b"\0" * (-len(table) % 8)
    out = bytearray(data)
    _, entry, _, _ = authenticode.pe_layout(data)
    struct.pack_into("<II", out, entry, len(data), len(table))
    _refused(keys, plain, bytes(out) + table, "does not verify")


def test_a_signature_without_a_good_timestamp_is_refused(keys):
    plain = _program()
    _refused(keys, plain, sign(keys, plain, timestamp=False), "no RFC 3161 timestamp")
    _refused(keys, plain, sign(keys, plain, stamp=_timestamp(keys, b"", over=b"another signature")),
             "not over this signature")


def test_a_timestamp_outside_the_certificate_is_refused(keys):
    """RSA signatures of this kind are the same each time, so the file is
    signed once to learn its signature and again with a timestamp, from
    2030, over it."""
    plain = _program()
    signature = authenticode.read_signature(sign(keys, plain))["signature"]
    late = sign(keys, plain, stamp=_timestamp(keys, signature, when=b"20300101000000Z"))
    _refused(keys, plain, late, "outside the certificate")


def test_a_second_signature_is_refused(keys):
    plain = _program()
    _refused(keys, plain, sign(keys, plain, nested=True), "second signature")


def test_a_file_sent_signed_already_or_returned_unsigned_is_refused(keys):
    plain = _program()
    signed = sign(keys, plain)
    _refused(keys, signed, sign(keys, plain), "signed already")
    _refused(keys, plain, plain, "no signature")
    _refused(keys, plain, b"MZ" + b"\0" * 10, "not a Windows program")
    _refused(keys, plain, signed + b"\0" * 8, "not where signtool puts it")


def test_the_timestamp_must_be_by_the_pinned_authority(keys):
    plain = _program()
    _refused(keys, plain, sign(keys, plain), "the timestamp is by",
             dict(keys.pin, timestamp_subject_end=", O=Asseco Data Systems S.A., C=PL"))


def _stamped(keys, plain, **kw):
    """plain signed with a timestamp made as kw says, over its signature."""
    signature = authenticode.read_signature(sign(keys, plain))["signature"]
    return sign(keys, plain, stamp=_timestamp(keys, signature, **kw))


def test_the_timestamp_must_chain_to_the_pinned_root_not_only_carry_its_names(keys):
    """An authority of the same names under another root, the one the
    review found a name's ending let through."""
    plain = _program()
    assert authenticode.check_signed(plain, _stamped(keys, plain), keys.pin)["timestamp_by"].startswith(
        "CN=Test Timestamp 2026")
    fake_root_key, fake_ca_key, fake_tsa_key = (rsa.generate_private_key(public_exponent=65537, key_size=2048)
                                                for _ in range(3))
    fake_root = _cert(keys.root_name, keys.root_name, fake_root_key, fake_root_key, days=(-3000, 3000), ca=True)
    fake_ca = _cert(keys.ts_ca_name, keys.root_name, fake_ca_key, fake_root_key, days=(-2000, 3000),
                    time_stamping=True, ca=True)
    fake_tsa = _cert(keys.tsa_name, keys.ts_ca_name, fake_tsa_key, fake_ca_key, days=(-300, 3000),
                     time_stamping=True)
    _refused(keys, plain, _stamped(keys, plain, tsa=fake_tsa, tsa_key=fake_tsa_key, chain=(fake_ca, fake_root)),
             "not issued by the pinned root")
    # The real root carried beside the other chain does not help it.
    _refused(keys, plain, _stamped(keys, plain, tsa=fake_tsa, tsa_key=fake_tsa_key,
                                   chain=(fake_ca, fake_root, keys.root)), "not issued by the pinned root")
    _refused(keys, plain, _stamped(keys, plain, chain=(keys.root,)), "not issued by a CA the token carries")
    _refused(keys, plain, _stamped(keys, plain, chain=(keys.ts_ca,)), "not issued by the pinned root")
    _refused(keys, plain, sign(keys, plain), "names no timestamp root",
             {k: v for k, v in keys.pin.items() if k != "timestamp_root_spki_sha256"})


def test_the_timestamp_certificate_must_be_for_time_stamping(keys):
    plain = _program()
    plain_tsa = _cert(keys.tsa_name, keys.ts_ca_name, keys.tsa_key, keys.ts_ca_key, days=(-300, 3000))
    _refused(keys, plain, _stamped(keys, plain, tsa=plain_tsa), "not for time stamping")
    short_tsa = _cert(keys.tsa_name, keys.ts_ca_name, keys.tsa_key, keys.ts_ca_key, days=(-300, -1),
                      time_stamping=True)
    _refused(keys, plain, _stamped(keys, plain, tsa=short_tsa), "outside its own certificate's time")


def test_the_timestamps_ca_must_be_a_ca_by_its_own_certificate(keys):
    """Signed by the pinned root and for time stamping, but not marked a
    CA, or marked one whose key may not sign certificates."""
    plain = _program()
    for ca, cert_sign in ((False, None), (False, True), (True, False)):
        not_ca = _cert(keys.ts_ca_name, keys.root_name, keys.ts_ca_key, keys.root_key, days=(-2000, 3000),
                       time_stamping=True, ca=ca, cert_sign=cert_sign)
        _refused(keys, plain, _stamped(keys, plain, chain=(not_ca, keys.root)), "not a CA by its own certificate")
    plain_ca = _cert(keys.ts_ca_name, keys.root_name, keys.ts_ca_key, keys.root_key, days=(-2000, 3000),
                     time_stamping=True, ca=True)
    assert authenticode.check_signed(plain, _stamped(keys, plain, chain=(plain_ca, keys.root)), keys.pin), \
        "a CA with no keyUsage at all is a CA"


def _table_grown(signed, extra, *, into_length):
    """signed with extra bytes at the end of its certificate table, counted
    in the table's own length or only in the directory's size."""
    data = bytearray(signed)
    _, entry, at, size = authenticode.pe_layout(signed)
    data += extra
    struct.pack_into("<I", data, entry + 4, size + len(extra))
    if into_length:
        struct.pack_into("<I", data, at, struct.unpack_from("<I", data, at)[0] + len(extra))
    return bytes(data)


def test_the_certificate_table_holds_one_signature_and_only_zeros_after_it(keys):
    plain = _program()
    signed = sign(keys, plain)
    assert authenticode.check_signed(plain, signed, keys.pin), "signtool's own zeros, fewer than eight, are fine"
    for extra, into in ((b"\0" * 8, True), (b"JUNKJUNK", True), (b"\x30\x00" + b"\0" * 6, True),
                        (b"JUNKJUNK", False)):
        with pytest.raises(authenticode.NotSigned):
            authenticode.read_signature(_table_grown(signed, extra, into_length=into))
    with pytest.raises(authenticode.NotSigned, match="more than one signature"):
        authenticode.read_signature(_table_grown(signed, b"JUNKJUNK", into_length=True))


def test_bytes_after_the_certificate_table_are_refused_without_the_unsigned_file(keys):
    """check_signature has only the signed file, so it alone must see that
    nothing the digest skips was added after the table."""
    plain = _program()
    signed = sign(keys, plain)
    assert authenticode.check_signature(signed, keys.pin)
    for extra in (b"\0" * 8, b"\0", b"tail", b"\0" * 4096):
        with pytest.raises(authenticode.NotSigned, match="at the end"):
            authenticode.check_signature(signed + extra, keys.pin)


def test_the_real_signer_json_pins_certums_root_key():
    pin = json.loads((REPO / "packaging" / "windows_signing" / "signer.json").read_text(encoding="utf-8"))
    assert pin["timestamp_root"].startswith("CN=Certum Trusted Network CA 2, ")
    assert re.fullmatch(r"[0-9a-f]{64}", pin["timestamp_root_spki_sha256"])


# -- what the stage run, the signing PC and the package run hand over --------------------

COMMIT = "0123456789abcdef" * 2 + "01234567"
RUN = 49546976544


def _manifest(**over):
    m = {"kind": "paperpull-windows-stage", "version": "0.78.0", "commit": COMMIT, "run_id": RUN,
         "ref": "v0.78.0", "files": [{"path": p, "sha256": hashlib.sha256(p.encode()).hexdigest()} for p in FILES],
         "stage": [{"path": p, "sha256": hashlib.sha256(p.encode()).hexdigest()} for p in FILES + ["VERSION"]]}
    m.update(over)
    return m


def _check_manifest(m):
    return windows_sign.check_manifest(m, FILES, version="0.78.0", commit=COMMIT, run=RUN, ref="v0.78.0")


def test_the_manifest_must_be_this_runs_for_this_commit():
    assert sorted(_check_manifest(_manifest())) == sorted(FILES)
    for over in ({"commit": "f" * 40}, {"run_id": RUN + 1}, {"version": "0.78.1"}, {"ref": "main"},
                 {"kind": "other"}, {"files": _manifest()["files"][1:]}, {"files": _manifest()["files"][::-1]}):
        with pytest.raises(windows_sign.Stop):
            _check_manifest(_manifest(**over))
    m = _manifest()
    m["stage"][3]["sha256"] = "0" * 64
    with pytest.raises(windows_sign.Stop, match="not the file the stage holds"):
        _check_manifest(m)


def test_the_files_to_sign_must_be_exactly_the_manifests(tmp_path):
    want = {}
    for rel in FILES:
        at = tmp_path / rel.replace("\\", "/")
        at.parent.mkdir(parents=True, exist_ok=True)
        at.write_bytes(rel.encode())
        want[rel] = hashlib.sha256(rel.encode()).hexdigest()
    windows_sign.check_unsigned(tmp_path, want)
    (tmp_path / "python" / "extra.dll").write_bytes(b"x")
    with pytest.raises(windows_sign.Stop, match="not the manifest's list"):
        windows_sign.check_unsigned(tmp_path, want)
    (tmp_path / "python" / "extra.dll").unlink()
    (tmp_path / "PaperPull.exe").write_bytes(b"changed")
    with pytest.raises(windows_sign.Stop, match="PaperPull.exe is not the file"):
        windows_sign.check_unsigned(tmp_path, want)


def _fetched(files, job=b"{}", state="signed", extra=None):
    entries = {"files/" + f.replace("\\", "/"): f.encode() for f in files}
    entries.update({"job.json": job, "status.json": json.dumps({"state": state}).encode()})
    entries.update(extra or {})
    return windows_sign.deterministic_zip(entries)


def test_the_signed_archive_must_hold_exactly_the_jobs_files():
    got = windows_sign.check_fetched(_fetched(FILES), b"{}", FILES)
    assert got["PaperPull.exe"] == b"PaperPull.exe"
    for bad, says in ((_fetched(FILES[1:]), "not the files sent"),
                      (_fetched(FILES, extra={"files/python/evil.dll": b"x"}), "not the files sent"),
                      (_fetched(FILES, job=b'{"other": 1}'), "another job.json"),
                      (_fetched(FILES, state="signing"), "says the job is signing"),
                      (b"not a zip", "did not come back as a zip")):
        with pytest.raises(windows_sign.Stop, match=says):
            windows_sign.check_fetched(bad, b"{}", FILES)


def test_every_signed_file_is_checked_and_one_bad_one_stops_all(keys):
    plain = {"PaperPull.exe": _program(b"a" * 101), "python\\python.exe": _program(b"b" * 77)}
    signed = {k: sign(keys, v) for k, v in plain.items()}
    found = windows_sign.check_signed_files(plain, signed, keys.pin)
    assert found["PaperPull.exe"]["sha256"] == hashlib.sha256(plain["PaperPull.exe"]).hexdigest()
    assert found["PaperPull.exe"]["signed_sha256"] == hashlib.sha256(signed["PaperPull.exe"]).hexdigest()
    signed["python\\python.exe"] = sign(keys, plain["python\\python.exe"], timestamp=False)
    with pytest.raises(windows_sign.Stop, match=r"python\\python.exe came back wrong"):
        windows_sign.check_signed_files(plain, signed, keys.pin)
    with pytest.raises(windows_sign.Stop, match="not the files sent"):
        windows_sign.check_signed_files(plain, {"PaperPull.exe": signed["PaperPull.exe"]}, keys.pin)


def _package(folder, version="0.78.0", signed=None, setup=None, zip_override=None):
    signed = signed or {rel: ("signed " + rel).encode() for rel in FILES}
    names = windows_sign.windows_files(version)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / names["setup"]).write_bytes(setup or _program())
    with zipfile.ZipFile(folder / names["zip"], "w") as z:
        for rel, data in signed.items():
            z.writestr("PaperPull/" + rel.replace("\\", "/"), (zip_override or {}).get(rel, data))
        z.writestr("PaperPull/VERSION", version)
    with zipfile.ZipFile(folder / names["msix"], "w") as z:
        for rel, data in signed.items():
            z.writestr(rel.replace("\\", "/"), data)
        z.writestr("AppxManifest.xml", "<Package/>")
    (folder / "package-SHA256SUMS.txt").write_text("".join(
        "%s  %s\r\n" % (windows_sign.sha256_file(folder / n), n) for n in names.values()), encoding="ascii")
    return {rel: hashlib.sha256(d).hexdigest() for rel, d in signed.items()}


def test_the_package_must_hold_the_signed_files_and_an_unsigned_installer(tmp_path, keys):
    hashes_ = _package(tmp_path / "good")
    sums = windows_sign.check_package(tmp_path / "good", "0.78.0", hashes_)
    assert sorted(sums) == sorted(windows_sign.windows_files("0.78.0").values())

    hashes_ = _package(tmp_path / "stale", zip_override={"python\\DLLs\\_ssl.pyd": b"unsigned"})
    with pytest.raises(windows_sign.Stop, match=r"_ssl.pyd in PaperPull-0.78.0.zip is not the signed file"):
        windows_sign.check_package(tmp_path / "stale", "0.78.0", hashes_)

    hashes_ = _package(tmp_path / "signed-setup", setup=sign(keys, _program()))
    with pytest.raises(windows_sign.Stop, match="already signed"):
        windows_sign.check_package(tmp_path / "signed-setup", "0.78.0", hashes_)

    hashes_ = _package(tmp_path / "changed")
    (tmp_path / "changed" / "PaperPull-0.78.0.msix").write_bytes(b"other")
    with pytest.raises(windows_sign.Stop, match="not the file the package run made"):
        windows_sign.check_package(tmp_path / "changed", "0.78.0", hashes_)


def agent_dir(at: Path) -> Path:
    """A packaging/windows_signing holding the list of files and the test
    keys' pin, for check_record."""
    at.mkdir(parents=True, exist_ok=True)
    (at / "files.txt").write_bytes((SIGNING / "files.txt").read_bytes())
    (at / "signer.json").write_text(json.dumps(shared_keys().pin), encoding="utf-8")
    return at


def _evidence(keys, unsigned, signed):
    found = authenticode.check_signed(unsigned, signed, keys.pin)
    return dict(found, sha256=hashlib.sha256(unsigned).hexdigest(), signed_sha256=hashlib.sha256(signed).hexdigest())


def _record(final, version="0.78.0", commit=COMMIT, zip_entries=None, installer_version=None, **over):
    """What windows_sign.py leaves in final, its installer signed with the
    test keys, as check_record with agent_dir's pin takes it."""
    keys = shared_keys()
    final.mkdir(parents=True, exist_ok=True)
    names = windows_sign.windows_files(version)
    plain = _program(b"installer " + version.encode(), version=installer_version or version)
    setup = sign(keys, plain)
    one = _program(b"one of the thirty")
    one_signed = sign(keys, one)
    evidence = _evidence(keys, one, one_signed)
    entries = {"PaperPull/" + name.replace("\\", "/"): one_signed for name in FILES}
    # The layout a real stage has, the launcher among the signed files.
    stage = {"VERSION": (version + "\n").encode(), "README.md": b"readme", "gui/app.py": b"the panel",
             "gui/static/panel.js": b"js", "core/paperpull_core/__init__.py": b"core",
             "apps/amazon/amazon_docs.py": b"an app", "python/Lib/os.py": b"os"}
    entries.update({"PaperPull/" + name: data for name, data in stage.items()})
    manifest = {"kind": "paperpull-windows-stage", "version": version, "commit": commit, "run_id": RUN,
                "stage": [{"path": name.replace("/", "\\"), "sha256": hashlib.sha256(data).hexdigest()}
                          for name, data in stage.items()]
                         + [{"path": name, "sha256": hashlib.sha256(one).hexdigest()} for name in FILES]}
    entries.update(zip_entries or {})
    entries = {name: data for name, data in entries.items() if data is not None}
    (final / names["setup"]).write_bytes(setup)
    (final / names["zip"]).write_bytes(windows_sign.deterministic_zip(entries))
    (final / names["msix"]).write_bytes(names["msix"].encode())
    (final / "stage-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    files = {n: windows_sign.sha256_file(final / n) for n in names.values()}
    (final / "SHA256SUMS.txt").write_text("".join("%s  %s\n" % (files[n], n) for n in sorted(files)),
                                          encoding="ascii")
    record = {"kind": "paperpull-windows-signing-record", "version": version, "ref": "v" + version,
              "rehearsal": False, "commit": commit, "files": files, "workflow_ref": "main", "stage_run": RUN,
              "signer": {k: keys.pin[k] for k in ("thumbprint", "subject", "issuer")},
              "signed": {name: dict(evidence) for name in FILES},
              "installer": _evidence(keys, plain, setup)}
    record.update(over)
    (final / "record.json").write_text(json.dumps(record), encoding="utf-8")
    return record


def _check_record(final, *args, **kw):
    return windows_sign.check_record(final, *args, agent=agent_dir(final.parent / "agent"), **kw)


def test_a_record_is_taken_only_for_its_tags_commit(tmp_path):
    _record(tmp_path / "good")
    _check_record(tmp_path / "good", "0.78.0", COMMIT)
    with pytest.raises(windows_sign.Stop, match="for commit"):
        _check_record(tmp_path / "good", "0.78.0", "f" * 40)
    with pytest.raises(windows_sign.Stop, match="not 0.78.1 at v0.78.1"):
        _check_record(tmp_path / "good", "0.78.1", COMMIT)
    _record(tmp_path / "rehearsal", rehearsal=True, ref="some-branch")
    with pytest.raises(windows_sign.Stop, match="a rehearsal"):
        _check_record(tmp_path / "rehearsal", "0.78.0", COMMIT)
    _check_record(tmp_path / "rehearsal", "0.78.0", COMMIT, "some-branch")
    _record(tmp_path / "tag-rehearsal", ref="v0.78.0", rehearsal=True)
    with pytest.raises(windows_sign.Stop, match="a rehearsal"):
        _check_record(tmp_path / "tag-rehearsal", "0.78.0", COMMIT)
    _check_record(tmp_path / "tag-rehearsal", "0.78.0", COMMIT, rehearsal=True)
    with pytest.raises(windows_sign.Stop, match="0.78.0 at v0.78.0, not"):
        _check_record(tmp_path / "good", "0.78.0", COMMIT, rehearsal=True)
    _record(tmp_path / "changed")
    (tmp_path / "changed" / "PaperPull-0.78.0.zip").write_bytes(b"another zip")
    with pytest.raises(windows_sign.Stop, match="not the file record.json names"):
        _check_record(tmp_path / "changed", "0.78.0", COMMIT)


def test_check_record_answers_release_sh_by_its_exit_code(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(windows_sign, "AGENT_SOURCE", agent_dir(tmp_path / "agent"))
    _record(tmp_path / "final")
    assert windows_sign.main(["check-record", "0.78.0", COMMIT, str(tmp_path / "final")]) == 0
    assert windows_sign.main(["check-record", "0.78.0", "f" * 40, str(tmp_path / "final")]) == 1
    assert "for commit" in capsys.readouterr().err


def test_the_hand_over_zip_is_the_same_bytes_for_the_same_files():
    a = windows_sign.deterministic_zip({"b": b"2", "a": b"1"})
    assert a == windows_sign.deterministic_zip({"a": b"1", "b": b"2"})
    assert zipfile.ZipFile(io.BytesIO(a)).namelist() == ["a", "b"]


def test_only_a_stage_run_of_this_ref_started_by_hand_on_the_workflow_ref_is_taken():
    """The run's own commit is the workflow's, main's for an earlier
    release, so which commit it built is held to the ref's by its
    manifest. The newest that has not failed is taken, or waited for."""
    def run(i, ref="v0.78.0", on="main", mode="stage", status="completed", conclusion="success",
            event="workflow_dispatch"):
        return {"databaseId": i, "headSha": "e" * 40, "headBranch": on, "event": event,
                "displayTitle": windows_sign.run_title(mode, ref, "x"), "status": status, "conclusion": conclusion}
    pick = windows_sign.pick_stage_run
    assert pick([run(5), run(7), run(8, conclusion="failure")], "v0.78.0", "main") == ("take", 7)
    assert pick([dict(run(5), displayTitle="Windows package")], "v0.78.0", "main") == ("none", None)
    assert pick([run(5, mode="package")], "v0.78.0", "main") == ("none", None)
    assert pick([run(5, ref="v0.74.0"), run(6, on="other")], "v0.78.0", "main") == ("none", None)
    assert pick([run(5, ref="v0.78.0-rc")], "v0.78.0", "main") == ("none", None), "another ref named alike"
    assert pick([run(5), run(6, status="in_progress", conclusion=None)], "v0.78.0", "main") == ("wait", 6)
    assert pick([run(5, conclusion="failure")], "v0.78.0", "main") == ("none", None)
    for event in ("pull_request", "pull_request_target", "push", "workflow_run", None):
        assert pick([run(9, event=event)], "v0.78.0", "main") == ("none", None), event


def test_the_workflow_names_its_runs_as_the_orchestrator_finds_them():
    workflow = (REPO / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    form = re.search(r"format\('(Windows package, [^']+)'", workflow).group(1)
    assert form.format("stage", "v0.74.0", "j") == windows_sign.run_title("stage", "v0.74.0", "j")


# -- waiting, failing and going on -------------------------------------------------------

class FakeWorld(windows_sign.World):
    """The signing PC as a list of answers for each verb, the last one
    given again once the list runs out."""

    def __init__(self, answers=None):
        self.answers = {k: list(v) for k, v in (answers or {}).items()}
        self.calls, self.said, self.clock = [], [], 0.0

    def gh(self, *args, timeout=600):
        raise AssertionError("no gh here: %s" % (args,))

    def ssh(self, words, data=b"", timeout=300):
        self.calls.append(words[0])
        queue = self.answers[words[0]]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, bytes):
            return 0, answer
        return (2 if "error" in answer else 0), json.dumps(answer).encode()

    def sleep(self, seconds):
        self.clock += seconds

    def now(self):
        return self.clock

    def say(self, text):
        self.said.append(text)


def _signing(world, tmp_path):
    return windows_sign.Signing(world, "0.78.0", "v0.78.0", root=tmp_path)


WORDS = ["release-0.78.0-%d-%s" % (RUN, COMMIT[:12]), "1"]


def test_waiting_for_simplysign_is_said_once_and_goes_on_by_itself(tmp_path):
    waiting = {"state": "waiting_for_simplysign", "reason": "the probe has not finished", "wait_expired": False}
    world = FakeWorld({"status": [waiting, waiting, waiting, {"state": "signing"}, {"state": "signed"}]})
    s = _signing(world, tmp_path)
    s.wait_signed(WORDS, {"state": "queued", "task": "Running"})
    assert [line for line in world.said if line.startswith("WAITING")] == [world.said[0]]
    assert "SimplySign" in world.said[0] and WORDS[0] in world.said[0]
    assert set(world.calls) == {"status"}, "waiting only reads the job's status, which raises no prompt"


def test_a_wait_that_runs_out_is_tried_once_more_then_is_not_a_failure(tmp_path):
    expired = {"state": "waiting_for_simplysign", "reason": "", "wait_expired": True}
    world = FakeWorld({"status": [expired], "retry": [expired]})
    with pytest.raises(windows_sign.StillWaiting):
        _signing(world, tmp_path).wait_signed(WORDS, {"state": "queued", "task": "Running"})
    assert world.calls == ["status", "retry"]


def test_a_cut_off_status_answer_is_read_again_and_the_wait_goes_on(tmp_path):
    world = FakeWorld({"status": [b"", b'{"state": "sig', {"state": "signed"}]})
    _signing(world, tmp_path).wait_signed(WORDS, {"state": "signing"})
    assert world.calls == ["status"] * 3
    assert world.said == ["the signing PC's status could not be read, trying again"]
    assert world.clock == 3 * windows_sign.POLL


def test_five_unreadable_status_answers_in_a_row_stop_without_the_answer(tmp_path):
    secret = b'{"state": "sig SECRET-PATH C:\\\\Users\\\\pat'
    world = FakeWorld({"status": [secret, b"[1]", b"", b"null", secret]})
    with pytest.raises(windows_sign.Stop) as stop:
        _signing(world, tmp_path).wait_signed(WORDS, {"state": "signing"})
    assert world.calls == ["status"] * 5
    assert str(stop.value) == "the signing PC's status could not be read, 5 times in a row"
    assert "SECRET" not in str(stop.value) + " ".join(world.said)
    assert world.said == ["the signing PC's status could not be read, trying again"]


def test_a_good_status_read_resets_the_count_of_unreadable_ones(tmp_path):
    bad = b'{"state": '
    signing = {"state": "signing"}
    world = FakeWorld({"status": [bad] * 4 + [signing] + [bad] * 4 + [{"state": "signed"}]})
    _signing(world, tmp_path).wait_signed(WORDS, {"state": "signing"})
    assert world.calls == ["status"] * 10


def test_unreadable_answers_do_not_carry_a_wait_past_its_limit(tmp_path):
    reads = windows_sign.WAIT_LIMIT // windows_sign.POLL  # the last of them has less than a POLL left
    world = FakeWorld({"status": [{"state": "signing"}] * (reads - 1) + [b"", ConnectionError("timed out")]})
    with pytest.raises(windows_sign.StillWaiting):
        _signing(world, tmp_path).wait_signed(WORDS, {"state": "signing"})
    assert world.calls == ["status"] * reads, "nothing is asked after the limit"
    assert world.clock <= windows_sign.WAIT_LIMIT


def test_a_status_answer_that_is_not_text_is_read_again(tmp_path):
    world = FakeWorld({"status": [b"\xff\xfe\x00", {"state": "signed"}]})
    _signing(world, tmp_path).wait_signed(WORDS, {"state": "signing"})
    assert world.calls == ["status"] * 2


def test_a_failed_job_stops_at_once(tmp_path):
    world = FakeWorld({"status": [{"state": "failed:bad_signature PaperPull.exe signed by someone else"}]})
    with pytest.raises(windows_sign.Stop, match="bad_signature"):
        _signing(world, tmp_path).wait_signed(WORDS, {"state": "signing"})
    with pytest.raises(windows_sign.Stop, match="input_changed"):
        _signing(world, tmp_path).wait_signed(WORDS, {"state": "failed:input_changed PaperPull.exe"})


def test_a_task_that_never_starts_is_a_wait_and_is_started_again(tmp_path):
    queued = {"state": "queued", "task": "Ready"}
    world = FakeWorld({"status": [queued] * 5 + [{"state": "signed"}], "start": [{"started": "started"}]})
    _signing(world, tmp_path).wait_signed(WORDS, {"state": "queued", "task": "Ready"})
    assert [line for line in world.said if line.startswith("WAITING")] == [
        "WAITING the signing task has not started. Is the maintainer signed in on the signing PC? "
        "(job %s phase 1)" % WORDS[0]]
    assert world.calls == ["status"] * 5 + ["start", "status"]


def test_a_refusal_from_the_signing_pc_stops_and_says_why(tmp_path):
    world = FakeWorld({"submit": [{"error": "a different job.json is already here"}]})
    with pytest.raises(windows_sign.Stop, match="refused submit, a different job.json"):
        _signing(world, tmp_path).call(["submit"] + WORDS)


def test_a_signing_pc_that_does_not_answer_is_tried_again(tmp_path):
    world = FakeWorld({"status": [ConnectionError("timed out"), ConnectionError("timed out"), {"state": "signed"}]})
    assert json.loads(_signing(world, tmp_path).call(["status"] + WORDS)) == {"state": "signed"}


def test_a_phase_signed_and_checked_before_is_checked_again_not_sent_again(tmp_path, keys):
    plain = {"PaperPull.exe": _program()}
    s = _signing(FakeWorld(), tmp_path)
    s.pin = keys.pin
    job = {"files": [{"path": "PaperPull.exe"}], "job_id": WORDS[0], "phase": 1}
    out = s.dir / "phase1"
    out.mkdir(parents=True)
    (out / "PaperPull.exe").write_bytes(sign(keys, plain["PaperPull.exe"]))
    state = {"phase1": {"done": True}}
    found = s.sign_phase(state, "phase1", job, plain)
    assert found["PaperPull.exe"]["thumbprint"] == keys.pin["thumbprint"]
    assert s.w.calls == [], "nothing went to the signing PC"
    (out / "PaperPull.exe").write_bytes(sign(keys, plain["PaperPull.exe"], timestamp=False))
    with pytest.raises(windows_sign.Stop, match="came back wrong"):
        s.sign_phase(state, "phase1", job, plain)


def test_a_job_is_never_carried_on_for_another_commit(tmp_path, monkeypatch):
    s = _signing(FakeWorld(), tmp_path)
    s.save({"version": "0.78.0", "ref": "v0.78.0", "commit": "f" * 40})
    monkeypatch.setattr(s, "resolve", lambda: COMMIT)
    with pytest.raises(windows_sign.Stop, match="Move it aside"):
        s.run()


def test_a_tag_built_by_another_branchs_workflow_is_a_rehearsal(tmp_path):
    """Its packaging steps were never reviewed onto main, so what it makes
    is never published, --rehearsal or not."""
    s = windows_sign.Signing(FakeWorld(), "0.78.0", "v0.78.0", root=tmp_path, workflow_ref="workflow-work")
    assert s.rehearsal and s.mode == "rehearsal" and s.dir.name == "rehearsal-0.78.0"
    assert not windows_sign.Signing(FakeWorld(), "0.78.0", "v0.78.0", root=tmp_path).rehearsal
    _record(tmp_path / "final", workflow_ref="workflow-work")
    with pytest.raises(windows_sign.Stop, match="workflow on workflow-work, not main"):
        _check_record(tmp_path / "final", "0.78.0", COMMIT)
    _record(tmp_path / "old" / "final", workflow_ref=None)
    with pytest.raises(windows_sign.Stop, match="not main"):
        _check_record(tmp_path / "old" / "final", "0.78.0", COMMIT)


def test_a_rehearsal_keeps_its_own_state_and_record():
    world = FakeWorld()
    rehearsal = windows_sign.Signing(world, "0.78.0", "some-branch", root=REPO)
    real = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=REPO)
    assert rehearsal.rehearsal and not real.rehearsal
    assert rehearsal.dir != real.dir and rehearsal.dir.name == "rehearsal-0.78.0"
    assert windows_sign.draft_name("0.78.0", RUN, True).startswith("signing-rehearsal-")
    assert not windows_sign.draft_name("0.78.0", RUN, False).startswith("v")


def test_a_rehearsal_is_never_run_on_a_version_tag(capsys):
    assert windows_sign.main(["sign", "0.78.0", "--ref", "v0.78.0"]) == 2
    assert windows_sign.main(["sign", "v0.78.0"]) == 2


def test_the_draft_release_names_the_workflow_takes_are_the_ones_made():
    workflow = (REPO / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    pattern = re.search(r"SIGNED_RELEASE -cnotmatch '([^']+)'", workflow).group(1).replace(r"\z", "$")
    for rehearsal in (True, False):
        assert re.match(pattern, windows_sign.draft_name("0.78.0", RUN, rehearsal))
    assert not re.match(pattern, "v0.78.0")


def test_a_record_without_its_signing_evidence_is_refused(tmp_path):
    """Matching names and checksums are not enough. The record must show
    who signed the 30 files and the installer, and the installer itself is
    checked again."""
    good = _record(tmp_path / "good")
    assert _check_record(tmp_path / "good", "0.78.0", COMMIT)["installer"]["signed_sha256"]
    cases = [
        ({"signer": None}, "names no signer"),
        ({"signer": dict(good["signer"], thumbprint="0" * 40)}, "names no signer"),
        ({"signed": None}, "no signing evidence for the 30"),
        ({"signed": {k: v for k, v in good["signed"].items() if k != FILES[3]}}, "no signing evidence for the 30"),
        ({"signed": dict(good["signed"], **{FILES[0]: dict(good["signed"][FILES[0]], subject="CN=Someone")})},
         "signed with subject CN=Someone"),
        ({"signed": dict(good["signed"], **{FILES[0]: dict(good["signed"][FILES[0]], timestamp="")})},
         "no timestamp for PaperPull.exe"),
        ({"installer": None}, "no signing evidence for PaperPull-0.78.0-setup.exe"),
        ({"installer": dict(good["installer"], signed_sha256="0" * 64)}, "for another file"),
        ({"installer": dict(good["installer"], timestamp="2026-01-01T00:00:00Z")}, "another timestamp"),
    ]
    for i, (over, says) in enumerate(cases):
        final = tmp_path / str(i) / "final"
        _record(final, **over)
        with pytest.raises(windows_sign.Stop, match=says):
            _check_record(final, "0.78.0", COMMIT)


def test_a_zip_that_does_not_hold_the_signed_files_is_refused(tmp_path):
    """The zip's own hash matches the record, but what is in it is not
    what the evidence says was signed, or not this version."""
    cases = [
        ({"PaperPull/PaperPull.exe": _program(b"unsigned")}, "PaperPull.exe in PaperPull-0.78.0.zip is not the file"),
        ({"PaperPull/VERSION": b"0.77.0\n"}, "VERSION in PaperPull-0.78.0.zip is not the stage's file"),
    ]
    for i, (entries, says) in enumerate(cases):
        final = tmp_path / str(i) / "final"
        _record(final, zip_entries=entries)
        with pytest.raises(windows_sign.Stop, match=says):
            _check_record(final, "0.78.0", COMMIT)
    final = tmp_path / "missing" / "final"
    _record(final)
    good = zipfile.ZipFile(final / "PaperPull-0.78.0.zip")
    kept = {n: good.read(n) for n in good.namelist() if not n.endswith("python.exe")}
    good.close()
    _rewrite(final, "PaperPull-0.78.0.zip", windows_sign.deterministic_zip(kept))
    with pytest.raises(windows_sign.Stop, match=r"lacks 1 files \(python/python.exe\)"):
        _check_record(final, "0.78.0", COMMIT)
    final = tmp_path / "text" / "final"
    _record(final)
    _rewrite(final, "PaperPull-0.78.0.zip", b"PaperPull-0.78.0.zip")
    with pytest.raises(windows_sign.Stop, match="cannot be read as a zip"):
        _check_record(final, "0.78.0", COMMIT)


def test_an_unsigned_program_in_the_zip_is_refused_when_every_hash_agrees(tmp_path):
    """The record, its evidence and SHA256SUMS.txt all made to fit an
    unsigned PaperPull.exe in the zip. Its own signature is what fails."""
    unsigned = _program(b"never signed")
    final = tmp_path / "final"
    record = _record(final, zip_entries={"PaperPull/PaperPull.exe": unsigned})
    record["signed"]["PaperPull.exe"]["signed_sha256"] = hashlib.sha256(unsigned).hexdigest()
    (final / "record.json").write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(windows_sign.Stop, match="PaperPull.exe in PaperPull-0.78.0.zip is not signed as pinned"):
        _check_record(final, "0.78.0", COMMIT)


def test_an_installer_of_another_version_is_refused_when_every_hash_agrees(tmp_path):
    """0.77.0's signed installer under 0.78.0's name, its evidence and
    hashes made to fit. Its own version resource says what it is."""
    _record(tmp_path / "final", installer_version="0.77.0")
    with pytest.raises(windows_sign.Stop, match="says it is version 0.77.0, not 0.78.0"):
        _check_record(tmp_path / "final", "0.78.0", COMMIT)
    with pytest.raises(authenticode.NotSigned, match="no resources"):
        authenticode.product_version(_program())


def test_a_zip_that_is_not_exactly_the_stage_is_refused(tmp_path):
    """A packaging step that left gui/ out, or added a file, or changed one,
    though the record and its checksums were made to fit the zip."""
    cases = [
        ({"PaperPull/gui/app.py": None, "PaperPull/gui/static/panel.js": None},
         r"not the stage. It lacks 2 files \(gui/app.py, gui/static/panel.js\) and adds 0"),
        ({"PaperPull/extra.txt": b"x"}, r"lacks 0 files and adds 1 \(extra.txt\)"),
        ({"PaperPull/core/paperpull_core/__init__.py": b"changed"}, "core/paperpull_core/__init__.py in .* is not the stage's"),
        ({"Other/x.txt": b"x"}, "files outside PaperPull/"),
    ]
    for i, (entries, says) in enumerate(cases):
        final = tmp_path / str(i) / "final"
        _record(final, zip_entries=entries)
        with pytest.raises(windows_sign.Stop, match=says):
            _check_record(final, "0.78.0", COMMIT)
    final = tmp_path / "nomanifest" / "final"
    _record(final)
    (final / "stage-manifest.json").unlink()
    with pytest.raises(windows_sign.Stop, match="no stage manifest"):
        _check_record(final, "0.78.0", COMMIT)
    final = tmp_path / "othermanifest" / "final"
    _record(final, stage_run=RUN + 1)
    with pytest.raises(windows_sign.Stop, match="not the record's"):
        _check_record(final, "0.78.0", COMMIT)


def _rewrite(final, name, data):
    """One file of final replaced, and the record and SHA256SUMS.txt made
    to agree with it, as someone covering their tracks would."""
    (final / name).write_bytes(data)
    record = json.loads((final / "record.json").read_text())
    record["files"][name] = hashlib.sha256(data).hexdigest()
    if name.endswith("setup.exe"):
        record["installer"]["signed_sha256"] = record["files"][name]
    (final / "record.json").write_text(json.dumps(record), encoding="utf-8")
    (final / "SHA256SUMS.txt").write_text("".join("%s  %s\n" % (record["files"][n], n)
                                                  for n in sorted(record["files"])), encoding="ascii")


def test_without_cryptography_no_record_passes(tmp_path, monkeypatch, capsys):
    """The installer's signature cannot be checked again, so release.sh and
    release_windows.py, which both ask check_record, publish nothing."""
    _record(tmp_path / "final")
    monkeypatch.setitem(sys.modules, "authenticode", None)
    with pytest.raises(windows_sign.Stop, match="cannot be checked without cryptography"):
        _check_record(tmp_path / "final", "0.78.0", COMMIT)
    monkeypatch.setattr(windows_sign, "AGENT_SOURCE", agent_dir(tmp_path / "agent"))
    assert windows_sign.main(["check-record", "0.78.0", COMMIT, str(tmp_path / "final")]) == 1
    assert "pip install cryptography" in capsys.readouterr().err


def test_an_installer_that_is_not_signed_as_pinned_is_refused_whatever_the_record_says(tmp_path):
    """The record's own hashes made to fit a file that is not signed."""
    final = tmp_path / "final"
    record = _record(final)
    setup = final / "PaperPull-0.78.0-setup.exe"
    setup.write_bytes(_program(b"not signed at all"))
    digest = windows_sign.sha256_file(setup)
    record["files"][setup.name] = digest
    record["installer"]["signed_sha256"] = digest
    (final / "record.json").write_text(json.dumps(record), encoding="utf-8")
    (final / "SHA256SUMS.txt").write_text("".join("%s  %s\n" % (record["files"][n], n)
                                                  for n in sorted(record["files"])), encoding="ascii")
    with pytest.raises(windows_sign.Stop, match="not signed as pinned"):
        _check_record(final, "0.78.0", COMMIT)


# -- release.sh with a signing record -----------------------------------------------------

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_release_runs_tool as rr  # noqa: E402


def _release_with_record(tmp_path, commit_for_record=None, meanwhile=None):
    root, sha = rr._checkout(tmp_path)
    for name in ("windows_sign.py", "authenticode.py"):
        (root / "tools" / name).write_bytes((REPO / "tools" / name).read_bytes())
    _record(root / ".release" / "windows-signing" / "9.9.9" / "final", version="9.9.9",
            commit=commit_for_record or sha)
    scene = rr._good(sha)
    scene.update(github_tag_sha=sha, view={}, tag_sha=sha, meanwhile=meanwhile(root) if meanwhile else {})
    (tmp_path / "scene.json").write_text(json.dumps(scene), encoding="utf-8")
    (tmp_path / "fake_gh.py").write_text(rr.FAKE_GH, encoding="utf-8")
    py = sys.executable.replace("\\", "/")
    gh = tmp_path / "gh"
    gh.write_text('#!/usr/bin/env bash\nexec "%s" "%s" "$@"\n'
                  % (py, str(tmp_path / "fake_gh.py").replace("\\", "/")), encoding="utf-8", newline="\n")
    gh.chmod(0o755)
    env = dict(os.environ, GH=str(gh).replace("\\", "/"), PY=py,
               FAKE_GH_SCENE=str(tmp_path / "scene.json"), FAKE_GH_LOG=str(tmp_path / "gh.log"))
    done = subprocess.run([rr._bash(), str(root / "tools" / "release.sh"), "9.9.9"], cwd=str(root),
                          env=env, capture_output=True, text=True, timeout=120)
    calls = [json.loads(line) for line in (tmp_path / "gh.log").read_text(encoding="utf-8").splitlines()]
    return done, calls, root


@rr.needs_bash
def test_release_sh_takes_windows_from_the_signing_record(tmp_path):
    done, calls, root = _release_with_record(tmp_path)
    lists = [c[c.index("--workflow") + 1] for c in calls if c[:2] == ["run", "list"]]
    assert lists == ["Tests", "macOS package", "Ubuntu package"], done.stderr
    assert rr._downloads(calls) == ["300", "400"]
    assert "record checked" in done.stdout
    took = root / ".release" / "9.9.9" / "Windows package" / "signed"
    assert sorted(p.name for p in took.iterdir()) == ["PaperPull-9.9.9-setup.exe", "PaperPull-9.9.9.zip",
                                                      "SHA256SUMS.txt"]
    assert not any(c[:2] == ["release", "create"] for c in calls)


@rr.needs_bash
def test_release_sh_publishes_the_signing_folder_it_checked_whatever_happens_to_it_meanwhile(tmp_path):
    """Another folder of the same version put back while Tests is waited
    for, its own checksums made to fit. What goes up is what was checked."""
    def swap(root):
        final = root / ".release" / "windows-signing" / "9.9.9" / "final"
        setup = "PaperPull-9.9.9-setup.exe"
        return {str(final / setup): "another installer",
                str(final / "SHA256SUMS.txt"): "%s  %s\n" % (hashlib.sha256(b"another installer").hexdigest(), setup)}
    done, calls, root = _release_with_record(tmp_path, meanwhile=swap)
    took = root / ".release" / "9.9.9" / "Windows package" / "signed" / "PaperPull-9.9.9-setup.exe"
    assert took.is_file(), done.stderr
    assert took.read_bytes() != b"another installer" and authenticode.check_signature(took.read_bytes(), shared_keys().pin)


@rr.needs_bash
def test_release_sh_stops_on_a_signing_record_for_another_commit(tmp_path):
    done, calls, _ = _release_with_record(tmp_path, commit_for_record="f" * 40)
    assert done.returncode == 1 and "for commit " + "f" * 40 in done.stderr
    assert "nothing was published" in done.stderr
    assert not any(c[:2] == ["run", "list"] for c in calls), "stopped before any run was taken"
    assert not any(c[0] == "release" for c in calls)


def test_a_job_the_agent_failed_on_is_tried_again_only_when_asked_and_only_once(tmp_path):
    failed = {"state": "failed:error The property cannot be found"}
    world = FakeWorld({"status": [failed], "retry": [{"state": "queued", "task": "Running"}]})
    with pytest.raises(windows_sign.Stop, match="property"):
        _signing(world, tmp_path).wait_signed(WORDS, failed)
    assert world.calls == []
    s = _signing(world, tmp_path)
    s.retry = True
    with pytest.raises(windows_sign.Stop, match="property"):
        s.wait_signed(WORDS, failed)
    assert world.calls == ["retry", "status"]
    bad = {"state": "failed:bad_signature PaperPull.exe signed by someone else"}
    world.calls.clear()
    with pytest.raises(windows_sign.Stop, match="bad_signature"):
        s.wait_signed(WORDS, bad)
    assert world.calls == [], "a wrong signature is never tried again"


# -- which runs are trusted, and a stage of a branch that moved ----------------------------

class FakeGitHub(FakeWorld):
    """GitHub's answers about runs, by path, and gh's other verbs."""

    def __init__(self, runs, me="maintainer", held=("identical", "ahead"), listed=(), built=None, expired=()):
        super().__init__()
        self.run_info, self.me, self.held, self.listed = runs, me, held, list(listed)
        self.built, self.expired = built or {}, set(expired)
        self.gh_calls, self.next_run = [], 900

    def gh(self, *args, timeout=600):
        self.gh_calls.append(list(args))
        if args[:2] == ("api", "user"):
            return json.dumps({"login": self.me})
        if args[0] == "api" and re.search(r"/actions/runs/\d+/artifacts", args[1]):
            run = int(args[1].split("/actions/runs/")[1].split("/")[0])
            return json.dumps({"artifacts": [{"name": n, "expired": run in self.expired or (run, n) in self.expired}
                                             for n in ("PaperPull-stage", "PaperPull-to-sign",
                                                       "PaperPull-signed-stage-package")]})
        if args[0] == "api" and "/actions/runs/" in args[1]:
            return json.dumps(self.run_info[int(args[1].rsplit("/", 1)[1])])
        if args[0] == "api" and "/compare/" in args[1]:
            return json.dumps({"status": self.held[0] if args[1].split("/compare/")[1].startswith("e") else "diverged"})
        if args[:2] == ("run", "list"):
            return json.dumps(self.listed)
        if args[:2] == ("workflow", "run"):
            field = lambda k: [a for a in args if a.startswith(k + "=")][0][len(k) + 1:]  # noqa: E731
            title = windows_sign.run_title(field("mode"), field("build_ref"), field("job_id"))
            self.next_run += 1
            self.run_info[self.next_run] = _api_run()
            self.listed.append({"databaseId": self.next_run, "displayTitle": title, "headBranch": "main",
                                "event": "workflow_dispatch", "status": "completed", "conclusion": "success",
                                "createdAt": "2026-12-15T12:00:00Z"})
            return ""
        if args[:2] == ("run", "download"):
            assert int(args[2]) not in self.expired and (int(args[2]), "PaperPull-to-sign") not in self.expired, \
                "an expired run's files are never asked for"
            folder = Path(args[args.index("-D") + 1])
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "manifest.json").write_text(json.dumps({"commit": self.built.get(int(args[2]), COMMIT)}))
            return ""
        raise AssertionError(args)


def _api_run(**over):
    r = {"path": windows_sign.WORKFLOW_PATH, "head_branch": "main", "head_sha": "e" * 40,
         "event": "workflow_dispatch", "status": "completed", "conclusion": "success",
         "repository": {"full_name": windows_sign.REPO}, "head_repository": {"full_name": windows_sign.REPO},
         "triggering_actor": {"login": "maintainer"}, "actor": {"login": "maintainer"}}
    r.update(over)
    return r


@pytest.mark.parametrize("over, says", [
    ({}, None),
    ({"event": "pull_request"}, "started by pull_request"),
    ({"event": "push"}, "started by push"),
    ({"head_repository": {"full_name": "someone/paperpull"}}, "head repository is someone/paperpull"),
    ({"repository": {"full_name": "someone/paperpull"}}, "repository is someone/paperpull"),
    ({"triggering_actor": {"login": "someone"}}, "started by maintainer, its attempt 1 by someone"),
    ({"actor": {"login": "someone"}, "run_attempt": 2}, "started by someone, its attempt 2 by maintainer"),
    ({"actor": {"login": "someone"}, "triggering_actor": {"login": "someone"}, "run_attempt": 2},
     "started by someone, its attempt 2 by someone"),
    ({"triggering_actor": None}, "its attempt 1 by None"),
    ({"actor": None}, "started by None"),
    ({"run_attempt": 3}, None),
    ({"head_branch": "other"}, "not this workflow on main"),
    ({"path": ".github/workflows/other.yml"}, "not this workflow"),
    ({"head_sha": "f" * 40}, "which main does not hold"),
    ({"head_sha": None}, "names no commit"),
])
def test_only_a_run_started_by_hand_here_by_this_account_from_the_branch_is_trusted(tmp_path, over, says):
    world = FakeGitHub({7: _api_run(**over)})
    s = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=tmp_path)
    if says is None:
        assert s.check_run(7)["head_sha"] == "e" * 40
    else:
        with pytest.raises(windows_sign.Stop, match=says):
            s.check_run(7)


def test_a_stage_run_that_built_the_branch_before_it_moved_is_never_kept(tmp_path):
    """Picked by its name, it built another commit. Nothing about it is
    saved, and a stage of the commit the branch holds now is started."""
    title = windows_sign.run_title("stage", "some-branch", "old")
    stale = {"databaseId": 50, "displayTitle": title, "headBranch": "main", "event": "workflow_dispatch",
             "status": "completed", "conclusion": "success"}
    world = FakeGitHub({50: _api_run()}, listed=[stale], built={50: "f" * 40})
    s = windows_sign.Signing(world, "0.78.0", "some-branch", root=tmp_path)
    state = {}
    run = s.stage_run(state, COMMIT)
    assert run == 901 and state["stage_run"] == 901
    assert any("stage run 50 built " + "f" * 40 in line for line in world.said)
    assert json.loads((s.dir / "unsigned" / "manifest.json").read_text())["commit"] == COMMIT
    starts = [c for c in world.gh_calls if c[:2] == ["workflow", "run"]]
    assert len(starts) == 1 and "build_ref=some-branch" in starts[0] and "mode=stage" in starts[0]


def test_a_stage_run_whose_files_github_expired_is_never_kept(tmp_path):
    """The newest stage of the tag, long ago. Its files are gone, so it is
    not saved and a new stage is started, and a second run of the command
    would not pick it again either."""
    title = windows_sign.run_title("stage", "refs/tags/v0.78.0", "old")
    old = {"databaseId": 50, "displayTitle": title, "headBranch": "main", "event": "workflow_dispatch",
           "status": "completed", "conclusion": "success"}
    world = FakeGitHub({50: _api_run()}, listed=[old], expired={50})
    s = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=tmp_path)
    state = {}
    assert s.stage_run(state, COMMIT) == 901 and state["stage_run"] == 901
    assert any("stage run 50 has no files to sign left" in line for line in world.said)
    assert json.loads((s.dir / "unsigned" / "manifest.json").read_text())["commit"] == COMMIT
    assert len([c for c in world.gh_calls if c[:2] == ["workflow", "run"]]) == 1


def test_a_saved_stage_whose_files_expired_stops_the_job_once(tmp_path):
    """Phase 1 signed its files, then GitHub expired the stage. Every new
    package run would fail on it, so the job says to start over."""
    world = FakeGitHub({50: _api_run()}, expired={50})
    s = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=tmp_path)
    with pytest.raises(windows_sign.Stop, match="stage run 50's files have expired.*Move .release/windows-signing/0.78.0 aside"):
        s.stage_run({"stage_run": 50}, COMMIT)
    assert not any(c[:2] == ["workflow", "run"] for c in world.gh_calls)
    assert s.stage_run({"stage_run": 50, "package_checked": True}, COMMIT) == 50, "done with it, it is not needed"
    world.expired.clear()
    assert s.stage_run({"stage_run": 50}, COMMIT) == 50


def test_a_package_run_that_finished_is_taken_though_its_stage_expired(tmp_path):
    """Stopped after the package run succeeded, before its files were
    checked here. The stage is not needed again, the package is."""
    world = FakeGitHub({50: _api_run(), 60: _api_run()}, expired={50})
    s = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=tmp_path)
    assert s.stage_run({"stage_run": 50, "package_run": 60}, COMMIT) == 50
    world.expired.add(60)
    with pytest.raises(windows_sign.Stop, match="have expired"):
        s.stage_run({"stage_run": 50, "package_run": 60}, COMMIT)
    world.expired.discard(60)
    world.run_info[60] = _api_run(conclusion="cancelled")
    with pytest.raises(windows_sign.Stop, match="have expired"):
        s.stage_run({"stage_run": 50, "package_run": 60}, COMMIT)


def test_a_stage_run_someone_else_started_is_passed_over(tmp_path):
    """The newest stage of the tag was another account's, or a rerun by
    one. The next one this account started is taken, and with none, a new
    stage is started, so the same run never stops every command."""
    title = windows_sign.run_title("stage", "refs/tags/v0.78.0", "x")

    def listed(*ids):
        return [{"databaseId": i, "displayTitle": title, "headBranch": "main", "event": "workflow_dispatch",
                 "status": "completed", "conclusion": "success"} for i in ids]
    theirs = _api_run(actor={"login": "someone"}, triggering_actor={"login": "someone"})
    rerun = _api_run(triggering_actor={"login": "someone"}, run_attempt=2)
    world = FakeGitHub({52: theirs, 51: rerun, 50: _api_run()}, listed=listed(50, 51, 52))
    s = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=tmp_path)
    state = {}
    assert s.stage_run(state, COMMIT) == 50 and state["stage_run"] == 50
    assert sum("passing over run" in line for line in world.said) == 2
    assert not any(c[:2] == ["workflow", "run"] for c in world.gh_calls)

    world = FakeGitHub({52: theirs}, listed=listed(52))
    s = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=tmp_path / "none")
    assert s.stage_run({}, COMMIT) == 901
    assert len([c for c in world.gh_calls if c[:2] == ["workflow", "run"]]) == 1


def test_a_new_stage_with_no_files_to_sign_stops_and_keeps_nothing(tmp_path):
    world = FakeGitHub({}, expired={901, 902})
    s = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=tmp_path)
    state = {}
    with pytest.raises(windows_sign.Stop, match="stage run 902 has no files to sign"):
        s.stage_run(state, COMMIT)
    assert "stage_run" not in state and not (s.dir / "unsigned").exists()


class FakeReleases(FakeGitHub):
    """FakeGitHub with the draft releases the package run is handed."""

    def gh(self, *args, timeout=600):
        if args[0] == "api" and "/releases?" in args[-1]:
            self.gh_calls.append(list(args))
            return "[]"
        if args[:2] == ("release", "create"):
            self.gh_calls.append(list(args))
            return ""
        return super().gh(*args, timeout=timeout)


def _package_scene(tmp_path, retry):
    """A saved package run, 40, that a runner cancelled."""
    world = FakeReleases({40: _api_run(conclusion="cancelled")})
    s = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=tmp_path)
    s.retry = retry
    (s.dir / "phase1").mkdir(parents=True)
    (s.dir / "phase1" / "PaperPull.exe").write_bytes(b"signed")
    state = {"package_run": 40, "signed_zip_sha256": "0" * 64}
    s.save(state)
    return world, s, state


def test_a_package_run_that_failed_is_said_and_started_again_only_on_retry(tmp_path):
    world, s, state = _package_scene(tmp_path, retry=False)
    with pytest.raises(windows_sign.Stop, match="package run 40 ended cancelled.*--retry"):
        s.package_run(state, "signing-x", COMMIT, "release-job", RUN, ["PaperPull.exe"])
    assert state["package_run"] == 40 and not any(c[:2] == ["workflow", "run"] for c in world.gh_calls)

    world, s, state = _package_scene(tmp_path / "retry", retry=True)
    ended = s.package_run(state, "signing-x", COMMIT, "release-job", RUN, ["PaperPull.exe"])
    assert ended["conclusion"] == "success" and state["package_run"] == 901
    assert json.loads((s.dir / "state.json").read_text())["package_run"] == 901, "the new run is saved"
    starts = [c for c in world.gh_calls if c[:2] == ["workflow", "run"]]
    assert len(starts) == 1 and "mode=package" in starts[0] and "stage_run=%d" % RUN in starts[0]
    assert any(c[:2] == ["release", "create"] for c in world.gh_calls), "the signed files are handed over again"
    assert any(line.startswith("package run 40 ended cancelled") and "Starting a new one" in line
               for line in world.said)


def test_a_retried_package_run_that_fails_again_stops(tmp_path):
    world, s, state = _package_scene(tmp_path, retry=True)
    world.next_run = 40 - 1
    world.run_info[40] = _api_run(conclusion="failure")
    real = world.gh

    def again(*args, timeout=600):
        out = real(*args, timeout=timeout)
        if args[:2] == ("workflow", "run"):
            world.run_info[world.next_run] = _api_run(conclusion="failure")
        return out
    world.gh = again
    with pytest.raises(windows_sign.Stop, match="ended failure"):
        s.package_run(state, "signing-x", COMMIT, "release-job", RUN, ["PaperPull.exe"])
    assert len([c for c in world.gh_calls if c[:2] == ["workflow", "run"]]) == 1, "retried once only"


def test_a_new_stage_that_still_built_another_commit_stops_and_keeps_nothing(tmp_path):
    world = FakeGitHub({}, built={901: "f" * 40, 902: "f" * 40})
    s = windows_sign.Signing(world, "0.78.0", "some-branch", root=tmp_path)
    state = {}
    with pytest.raises(windows_sign.Stop, match="built " + "f" * 40):
        s.stage_run(state, COMMIT)
    assert "stage_run" not in state and not (s.dir / "unsigned").exists()


# -- a release after a rehearsal of the same tag -------------------------------------------

class FakeAgent(FakeWorld):
    """handoff.ps1 as far as a job's name goes: one job.json a name and
    phase, the same one again resumed, another refused. It signs with the
    test keys."""

    def __init__(self, keys):
        super().__init__()
        self.keys, self.jobs = keys, {}

    def ssh(self, words, data=b"", timeout=300):
        self.calls.append(words)
        verb, key = words[0], tuple(words[1:3])
        if verb == "submit":
            z = zipfile.ZipFile(io.BytesIO(base64.b64decode(data)))
            job = z.read("job.json")
            if key in self.jobs and self.jobs[key]["job"] != job:
                return 2, json.dumps({"error": "a different job.json is already here as %s phase %s" % key}).encode()
            files = {n[len("files/"):]: z.read(n) for n in z.namelist() if n.startswith("files/")}
            self.jobs.setdefault(key, {"job": job, "files": files})
            return 0, b'{"state": "signed"}'
        if verb == "fetch":
            j = self.jobs[key]
            entries = {"files/" + n: sign(self.keys, b) for n, b in j["files"].items()}
            entries.update({"job.json": j["job"], "status.json": b'{"state": "signed"}'})
            return 0, base64.b64encode(windows_sign.deterministic_zip(entries))
        raise AssertionError(words)


def test_a_release_after_a_rehearsal_of_the_same_tag_and_stage_signs_as_its_own_jobs(tmp_path, keys):
    agent = FakeAgent(keys)
    setup = "PaperPull-0.78.0-setup.exe"
    for rehearsal, package_run in ((True, 10), (False, 11), (False, 12)):
        s = windows_sign.Signing(agent, "0.78.0", "v0.78.0", root=tmp_path / str(package_run), rehearsal=rehearsal)
        s.pin = keys.pin
        jid = windows_sign.job_id("0.78.0", RUN, COMMIT, s.mode)
        plain = {setup: _program(b"installer %d" % package_run)}
        job2 = {"kind": "paperpull-signing-job", "job_id": jid, "mode": s.mode, "version": "0.78.0",
                "commit": COMMIT, "run_id": RUN, "phase": 2, "package_run": package_run,
                "files": [{"path": setup, "sha256": hashlib.sha256(plain[setup]).hexdigest()}]}
        assert windows_sign.check_job(job2, FILES) is None
        found = s.sign_phase({}, "phase2", job2, plain)
        assert found[setup]["thumbprint"] == keys.pin["thumbprint"]
    names = sorted(agent.jobs)
    assert names == [("rehearsal-0.78.0-%d-%s" % (RUN, COMMIT[:12]), "2-10"),
                     ("release-0.78.0-%d-%s" % (RUN, COMMIT[:12]), "2-11"),
                     ("release-0.78.0-%d-%s" % (RUN, COMMIT[:12]), "2-12")]


def test_one_job_name_never_takes_another_job(tmp_path, keys):
    """What the names keep apart, the agent still refuses to mix."""
    agent = FakeAgent(keys)
    s = windows_sign.Signing(agent, "0.78.0", "v0.78.0", root=tmp_path)
    s.pin = keys.pin
    setup = "PaperPull-0.78.0-setup.exe"
    job = {"kind": "paperpull-signing-job", "job_id": windows_sign.job_id("0.78.0", RUN, COMMIT), "mode": "release",
           "version": "0.78.0", "commit": COMMIT, "run_id": RUN, "phase": 2, "package_run": 11,
           "files": [{"path": setup, "sha256": hashlib.sha256(_program()).hexdigest()}]}
    s.sign_phase({}, "phase2", job, {setup: _program()})
    other = dict(job, files=[{"path": setup, "sha256": hashlib.sha256(_program(b"x")).hexdigest()}])
    with pytest.raises(windows_sign.Stop, match="a different job.json"):
        s.sign_phase({}, "phase2", other, {setup: _program(b"x")})


def test_pages_of_releases_are_read_as_one_list():
    """gh api --paginate writes one JSON array a page, one after another."""
    two = json.dumps([{"tag_name": "a"}, {"tag_name": "b"}]) + json.dumps([{"tag_name": "c"}]) + "\n"
    assert [r["tag_name"] for r in windows_sign.json_pages(two)] == ["a", "b", "c"]
    assert windows_sign.json_pages("[]\n[]\n") == []

    class Pages(FakeWorld):
        def gh(self, *args, timeout=600):
            return json.dumps([{"tag_name": "x", "id": 1}] * 100) + json.dumps([{"tag_name": "signing-rehearsal-0.78.0-5",
                                                                             "id": 2, "draft": True}])
    s = windows_sign.Signing(Pages(), "0.78.0", "some-branch", root=REPO)
    assert [r["id"] for r in s.drafts("signing-rehearsal-0.78.0-5")] == [2]


def test_a_start_finds_its_own_run_never_an_earlier_one_of_the_same_job(tmp_path):
    """GitHub lists the new run late. Until it does, an earlier run of the
    same job, a failed one say, with the name it had, is not taken."""
    world = FakeGitHub({})
    world.clock = 1_800_000_000.0
    s = windows_sign.Signing(world, "0.78.0", "some-branch", root=tmp_path)
    old = {"databaseId": 40, "headBranch": "main", "event": "workflow_dispatch", "status": "completed",
           "conclusion": "failure", "createdAt": "2026-01-01T00:00:00Z"}
    world.listed = [dict(old, displayTitle=windows_sign.run_title("package", "some-branch", "job-1"))]
    calls = {"n": 0}
    real_gh = world.gh

    def late(*args, timeout=600):
        if args[:2] == ("workflow", "run"):
            calls["start"] = args
            return ""
        if args[:2] == ("run", "list"):
            calls["n"] += 1
            if calls["n"] == 3:
                job = [a for a in calls["start"] if a.startswith("job_id=")][0][7:]
                # The old run under the very name this start chose, as if a
                # name could come round again, and then the new one.
                world.listed.append(dict(old, databaseId=41, displayTitle=windows_sign.run_title(
                    "package", "some-branch", job)))
            if calls["n"] == 5:
                job = [a for a in calls["start"] if a.startswith("job_id=")][0][7:]
                world.listed.append({"databaseId": 42, "headBranch": "main", "event": "workflow_dispatch",
                                     "status": "queued", "conclusion": None, "createdAt": "2027-01-15T08:00:05Z",
                                     "displayTitle": windows_sign.run_title("package", "some-branch", job)})
        return real_gh(*args, timeout=timeout)
    world.gh = late
    assert s.dispatch("package", "job-1") == 42
    job = [a for a in calls["start"] if a.startswith("job_id=")][0][7:]
    assert job.startswith("job-1.") and job != "job-1"
    other = windows_sign.Signing(world, "0.78.0", "some-branch", root=tmp_path)
    world.clock += 1
    calls["n"] = 99
    del world.listed[:]
    try:
        other.dispatch("package", "job-1")
    except windows_sign.Stop:
        pass
    assert [a for a in calls["start"] if a.startswith("job_id=")][0][7:] != job, "each start its own name"


def test_the_notify_command_hears_of_a_wait_once_and_of_a_stop(tmp_path, monkeypatch):
    heard = []

    class Heard(FakeWorld):
        def notify(self, command, message):
            heard.append((command, message))
    waiting = {"state": "waiting_for_simplysign", "reason": "probe_timeout", "wait_expired": False}
    world = Heard({"status": [waiting, waiting, {"state": "signed"}]})
    s = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=tmp_path)
    s.notify_command = "notify-me --to phone"
    s.wait_signed(WORDS, {"state": "queued", "task": "Running"})
    assert len(heard) == 1 and heard[0][0] == "notify-me --to phone"
    assert heard[0][1].startswith("PaperPull Windows signing 0.78.0: WAITING SimplySign")
    s.tell("stopped, no")
    assert heard[-1][1].endswith("stopped, no")
    quiet = windows_sign.Signing(Heard(), "0.78.0", "v0.78.0", root=tmp_path)
    quiet.tell("x")
    assert len(heard) == 2, "no command, no notice"


def test_the_notify_command_gets_the_message_as_one_argument_through_no_shell(tmp_path):
    out = tmp_path / "said.txt"
    script = tmp_path / "notify.py"
    script.write_text("import sys; open(sys.argv[1], 'w').write(repr(sys.argv[2:]))", encoding="utf-8")
    msg = "WAITING it's $(touch %s) ; `x` \"q\"" % (tmp_path / "pwned")
    quoted = "%s %s %s" % tuple(('"%s"' if os.name == "nt" else "%s") % shlex_quote(str(p))
                                for p in (sys.executable, script, out))
    for command in (quoted, json.dumps([sys.executable, str(script), str(out)])):
        out.unlink(missing_ok=True)
        windows_sign.World().notify(command, msg)
        assert out.read_text() == repr([msg]), command
    assert not (tmp_path / "pwned").exists()


def shlex_quote(path):
    """A path as the notify command would be typed here."""
    return path if os.name == "nt" else shlex.quote(path)


def test_a_notify_command_on_windows_keeps_its_backslashes():
    """What a Windows maintainer types, split as cmd would, on any system."""
    typed = r'"C:\Program Files\Python\python.exe" C:\Users\me\notify.py "two words"'
    assert windows_sign.command_words(typed, windows=True) == [
        r"C:\Program Files\Python\python.exe", r"C:\Users\me\notify.py", "two words"]
    assert windows_sign.command_words("notify-send 'Paper Pull'", windows=False) == ["notify-send", "Paper Pull"]
    assert windows_sign.command_words(r'["C:\\a b\\n.exe", "x"]', windows=False) == [r"C:\a b\n.exe", "x"]
    # A quoted value inside a word is not split as cmd's programs would read
    # it, which is why the docs send such a command to the JSON form.
    embedded = r'notify.exe --title="two words"'
    assert windows_sign.command_words(embedded, windows=True) != ["notify.exe", "--title=two words"]
    assert windows_sign.command_words('["notify.exe", "--title=two words"]', windows=True) == [
        "notify.exe", "--title=two words"]
    assert "must be given as a JSON list" in (REPO / "docs" / "code-signing.md").read_text(encoding="utf-8")
    for bad in ("[]", '["a", 1]', "[1"):
        with pytest.raises(ValueError):
            windows_sign.command_words(bad)


def test_main_tells_the_notify_command_when_the_job_stops(tmp_path, monkeypatch):
    heard = []
    monkeypatch.setattr(windows_sign.World, "notify", lambda self, c, m: heard.append(m))

    def stop(self):
        raise windows_sign.Stop("the stage failed")
    monkeypatch.setattr(windows_sign.Signing, "run", stop)
    monkeypatch.setenv("PAPERPULL_SIGN_NOTIFY", "notify-me")
    assert windows_sign.main(["sign", "0.78.0", "--ref", "some-branch"]) == 1
    assert heard == ["PaperPull Windows signing 0.78.0: stopped, the stage failed"]


def test_what_the_signing_pc_says_is_shown_without_its_folders_or_names(monkeypatch, capsys):
    monkeypatch.setattr(windows_sign, "_SSH_NAMES", [{"alias": "dell-signing"}])
    private = {"USERPROFILE": r"C:\Users\pat", "LOCALAPPDATA": r"C:\Users\pat\AppData\Local",
               "USERNAME": "pat", "COMPUTERNAME": "PAT-LAPTOP", "USERDOMAIN": "PAT-LAPTOP"}
    said = (r"At C:\Users\pat\AppData\Local\PaperPull-Signing\agent-incoming\install.ps1:12 char:3"
            "\nRegister-ScheduledTask, access denied for PAT-LAPTOP\\pat, also c:/users/pat/x and "
            r"C:\Users\someone\y and %s/src" % Path.home())
    shown = windows_sign.redact(said, private)
    assert "pat" not in shown.lower() and "someone" not in shown and str(Path.home()) not in shown
    assert r"%LOCALAPPDATA%\PaperPull-Signing\agent-incoming\install.ps1:12" in shown
    assert r"<computer>\<account>" in shown and "~/src" in shown
    done = subprocess.CompletedProcess([], 1, stdout="", stderr=said)
    windows_sign._show(done, private)
    assert "pat" not in capsys.readouterr().out.lower()
    windows_sign._show(done, {})
    out = capsys.readouterr().out
    assert "exited 1" in out and "Users" not in out


def _workflow_jobs() -> dict:
    """build-windows.yml's jobs, each as its own text."""
    text = (REPO / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([a-z][\w-]*):\n", body, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


def test_only_the_job_that_runs_no_code_may_write_releases():
    """The package job builds with the built ref's own packaging, which a
    rehearsal of an unreviewed branch controls. It reads only, and no
    checkout leaves a credential behind for that code to find."""
    jobs = _workflow_jobs()
    writers = [name for name, job in jobs.items() if re.search(r"^\s+contents: write", job, re.M)]
    assert writers == ["handoff"]
    assert "actions/checkout@" not in jobs["handoff"] and "run: python" not in jobs["handoff"]
    assert "needs: handoff" in jobs["package"]
    for name in ("stage", "package"):
        checkouts = jobs[name].count("actions/checkout@")
        assert checkouts == 2 and jobs[name].count("persist-credentials: false") == checkouts, name
    assert "gh release download" not in jobs["package"], "the package job never reads the draft itself"


def test_a_profile_named_with_a_space_is_put_whole(monkeypatch):
    monkeypatch.setattr(windows_sign, "_SSH_NAMES", [{"alias": "dell-signing"}])
    said = r"Access to C:\Users\Jane Q Public\AppData\Local\x.ps1 denied, and to C:/Users/Ann Lee/y"
    shown = windows_sign.redact(said, {})
    assert "Jane" not in shown and "Public" not in shown and "Ann" not in shown and "Lee" not in shown
    assert r"%USERPROFILE%\AppData\Local\x.ps1 denied" in shown and "%USERPROFILE%/y" in shown


def test_ssh_s_own_words_never_carry_the_account_host_or_address(monkeypatch):
    """What a failed connection says goes to the screen and to the
    notifier, so the account and the signing PC's name and address are
    put as placeholders where it is caught."""
    names = {"alias": "dell-signing", "user": "pat", "hostname": "100.101.102.103"}
    monkeypatch.setattr(windows_sign, "_SSH_NAMES", [names])
    stderr = (b"pat@100.101.102.103: Permission denied (publickey,password).\r\n"
              b"ssh: connect to host dell-signing port 22: timed out, via pats-pc.tail1234.ts.net "
              b"and fd7a:115c:a1e0::1 at 15:35:08")

    def failed(*args, **kw):
        return subprocess.CompletedProcess(args, 255, stdout=b"", stderr=stderr)
    monkeypatch.setattr(windows_sign.subprocess, "run", failed)
    with pytest.raises(ConnectionError) as caught:
        windows_sign.World().ssh(["status", "x", "1"])
    said = str(caught.value)
    for private in ("pat", "100.101", "dell-signing", "tail1234", "fd7a"):
        assert private not in said, said
    assert said == "ssh to the signing PC failed, exit 255", "only fixed words and the exit code"
    world = FakeWorld({"status": [ConnectionError(said)] * 10})
    s = _signing(world, Path("/nonexistent"))
    with pytest.raises(windows_sign.Stop) as stop:
        s.call(["status", "x", "1"])
    assert "pat@" not in str(stop.value) and all("pat@" not in line for line in world.said)


def test_an_ssh_timeout_says_fixed_words_never_its_command_line(monkeypatch):
    """The timeout's own text is the command line, with the destination,
    an identity file and the agent's path in it."""
    monkeypatch.setattr(windows_sign, "_SSH_NAMES", [{"alias": "dell-signing"}])

    def run(cmd, *a, **kw):
        raise subprocess.TimeoutExpired(["ssh", "-i", "/home/pat/.ssh/id_dell", "pat@100.64.0.9"] + cmd[1:],
                                        kw.get("timeout"))
    monkeypatch.setattr(windows_sign.subprocess, "run", run)
    with pytest.raises(ConnectionError) as caught:
        windows_sign.World().ssh(["status", "x", "1"], timeout=45)
    said = str(caught.value)
    assert said == "ssh to the signing PC timed out after 45 s"
    with pytest.raises(windows_sign.Stop) as stop:
        windows_sign.World().gh("release", "upload", "v1", "/home/pat/src/paperpull/x.exe#Windows", timeout=30)
    assert str(stop.value) == "gh release upload timed out after 30 s"
    with pytest.raises(windows_sign.Stop) as stop:
        windows_sign._scp(Path("/home/pat/agent-incoming"), "AppData/Local/PaperPull-Signing/")
    assert str(stop.value) == "copying agent-incoming to the signing PC timed out after 300 s"


def test_ssh_s_words_never_carry_an_identity_file_or_a_home(monkeypatch):
    names = {"alias": "dell-signing", "user": "pat", "hostname": "100.64.0.9",
             "identities": ["/home/pat/.ssh/id_dell"]}
    said = windows_sign.ssh_redact(
        'Warning: Identity file /home/pat/.ssh/id_dell not accessible: No such file or directory.\n'
        'Load key "C:\\keys\\other": invalid format\nWarning: /home/pat/.ssh/known_hosts is unreadable\n'
        'pat@100.64.0.9: Permission denied (publickey).', names)
    for private in ("/home/pat", "id_dell", "other", "pat@", "100.64"):
        assert private not in said, said
    assert said.count("<identity file>") == 2 and "<account>@<host>: Permission denied" in said


def test_a_stage_run_missing_either_of_its_files_is_not_taken(tmp_path):
    """Its files to sign are there but its stage is gone, so no package run
    could build from it. It is never signed from, and a new one starts."""
    title = windows_sign.run_title("stage", "refs/tags/v0.78.0", "old")
    old = {"databaseId": 50, "displayTitle": title, "headBranch": "main", "event": "workflow_dispatch",
           "status": "completed", "conclusion": "success"}
    world = FakeGitHub({50: _api_run()}, listed=[old], expired={(50, "PaperPull-stage")})
    s = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=tmp_path)
    state = {}
    assert s.stage_run(state, COMMIT) == 901 and state["stage_run"] == 901
    assert not any(c[:2] == ["run", "download"] and c[2] == "50" for c in world.gh_calls)


def test_the_notifier_s_failures_never_say_its_command(monkeypatch):
    """A webhook token in the notify command, or the path of a script."""
    command = "/home/pat/bin/notify --token=s3cret"
    for error, says in ((subprocess.TimeoutExpired(["/home/pat/bin/notify", "--token=s3cret", "m"], 60),
                         "the notify command timed out after 60 s"),
                        (FileNotFoundError(2, "No such file", "/home/pat/bin/notify"),
                         "the notify command could not be run")):
        world = FakeWorld()

        def run(*a, error=error, **kw):
            raise error
        monkeypatch.setattr(windows_sign.subprocess, "run", run)
        windows_sign.World.notify(world, command, "WAITING")
        assert world.said == [says]


def test_gh_s_own_words_are_never_said(monkeypatch):
    """They can name any path, as a configuration error under /srv does."""
    def run(cmd, *a, **kw):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="open /srv/pat/gh/hosts.yml: denied")
    monkeypatch.setattr(windows_sign.subprocess, "run", run)
    with pytest.raises(windows_sign.Stop) as stop:
        windows_sign.World().gh("api", "user")
    assert str(stop.value) == "gh api user failed, exit 1"
    import release_windows
    monkeypatch.setattr(release_windows.subprocess, "run", run)
    with pytest.raises(release_windows.Refused) as refused:
        release_windows.gh("release", "upload", "v1", "/srv/pat/x.exe#Windows")
    assert str(refused.value) == "gh release upload failed, exit 1"


def test_a_record_with_a_file_missing_is_said_by_the_file_s_name(tmp_path, monkeypatch, capsys):
    """An interrupted copy of the signing folder. No path, no traceback."""
    _record(tmp_path / "final")
    (tmp_path / "final" / "SHA256SUMS.txt").unlink()
    with pytest.raises(windows_sign.Stop) as stop:
        _check_record(tmp_path / "final", "0.78.0", COMMIT)
    assert str(stop.value) == "SHA256SUMS.txt is missing or cannot be read"
    monkeypatch.setattr(windows_sign, "AGENT_SOURCE", agent_dir(tmp_path / "agent"))
    assert windows_sign.main(["check-record", "0.78.0", COMMIT, str(tmp_path / "final")]) == 1
    err = capsys.readouterr().err
    assert err.strip() == "SHA256SUMS.txt is missing or cannot be read" and str(tmp_path) not in err
    (tmp_path / "final" / "SHA256SUMS.txt").write_text("not a line of checksums\n", encoding="ascii")
    with pytest.raises(windows_sign.Stop, match="not in the shape it should be"):
        _check_record(tmp_path / "final", "0.78.0", COMMIT)


def test_the_stage_and_the_record_must_agree_on_each_file_before_it_was_signed(tmp_path):
    """A manifest from one attempt of the stage run, a record from another."""
    final = tmp_path / "final"
    _record(final)
    manifest = json.loads((final / "stage-manifest.json").read_text())
    for f in manifest["stage"]:
        if f["path"] == "PaperPull.exe":
            f["sha256"] = "0" * 64
    (final / "stage-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(windows_sign.Stop, match="disagree on PaperPull.exe before it was signed"):
        _check_record(final, "0.78.0", COMMIT)


def test_only_a_ref_named_like_a_tag_is_taken_for_one(monkeypatch, capsys):
    assert windows_sign.TAG_LIKE.match("v0.78.0") and not windows_sign.TAG_LIKE.match("validate-signing")
    assert windows_sign.main(["sign", "0.78.0", "--ref", "v0.78.0"]) == 2

    def stop(self):
        raise windows_sign.Stop("reached the run")
    monkeypatch.setattr(windows_sign.Signing, "run", stop)
    monkeypatch.setenv("PAPERPULL_SIGN_NOTIFY", "")
    assert windows_sign.main(["sign", "0.78.0", "--ref", "validate-signing"]) == 1
    assert "reached the run" in capsys.readouterr().err


class FakeTags(FakeWorld):
    """GitHub's answers to resolve: tags, commits and VERSION."""

    def __init__(self, tags, branches):
        super().__init__()
        self.tags, self.branches, self.asked = tags, branches, []

    def gh(self, *args, timeout=600):
        path = args[1].split("/", 3)[3]
        self.asked.append(path)
        if path.startswith("git/ref/tags/"):
            name = path[len("git/ref/tags/"):]
            if name not in self.tags:
                raise windows_sign.Stop("gh api failed, exit 1")
            return json.dumps({"object": {"type": "tag", "sha": "a" * 40}})
        if path.startswith("git/tags/"):
            return json.dumps({"object": {"type": "commit", "sha": COMMIT}})
        if path.startswith("commits/"):
            return json.dumps({"sha": self.branches[urllib.parse.unquote(path[len("commits/"):])]})
        if path.startswith("contents/VERSION"):
            return json.dumps({"content": base64.b64encode(b"0.78.0\n").decode()})
        raise AssertionError(path)


def test_a_release_signs_a_tag_never_a_branch_named_like_one(tmp_path):
    """A branch v0.78.0 with the right VERSION, and no tag yet."""
    s = windows_sign.Signing(FakeTags({}, {"v0.78.0": COMMIT}), "0.78.0", "v0.78.0", root=tmp_path)
    assert s.build_ref == "refs/tags/v0.78.0"
    with pytest.raises(windows_sign.Stop, match="GitHub has no tag v0.78.0"):
        s.resolve()
    assert not any(p.startswith("commits/") for p in s.w.asked)
    tagged = windows_sign.Signing(FakeTags({"v0.78.0"}, {}), "0.78.0", "v0.78.0", root=tmp_path)
    assert tagged.resolve() == COMMIT, "an annotated tag, followed to its commit"
    branch = windows_sign.Signing(FakeTags({}, {"validate-signing": COMMIT}), "0.78.0", "validate-signing",
                                  root=tmp_path)
    assert branch.build_ref == "validate-signing" and branch.resolve() == COMMIT


def test_the_workflow_takes_the_tag_by_its_full_name():
    workflow = (REPO / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    assert workflow.count("ref: ${{ inputs.build_ref || github.sha }}") == 2
    world = FakeGitHub({})
    s = windows_sign.Signing(world, "0.78.0", "v0.78.0", root=REPO)
    s.dispatch("stage", "label")
    start = [c for c in world.gh_calls if c[:2] == ["workflow", "run"]][0]
    assert "build_ref=refs/tags/v0.78.0" in start


def test_a_file_the_job_kept_that_is_gone_is_said_by_name_never_a_traceback(tmp_path, monkeypatch, capsys):
    """Resumed after a signed file of phase 1 was removed, a state that
    could not be saved, and errors on files that are not the job's own."""
    defaults = windows_sign.Signing.__init__.__defaults__
    monkeypatch.setattr(windows_sign.Signing.__init__, "__defaults__", (tmp_path,) + defaults[1:])
    heard = []
    monkeypatch.setattr(windows_sign.Signing, "tell", lambda self, m: heard.append(m))

    def stops(raise_it, *more):
        monkeypatch.setattr(windows_sign.Signing, "run", raise_it)
        assert windows_sign.main(["sign", "0.78.0", *more]) == 1
        err = capsys.readouterr().err.strip()
        assert str(tmp_path) not in err and str(REPO) not in err
        return err

    def gone(self):
        (self.dir / "phase1" / "python" / "pythonw.exe").read_bytes()
    assert stops(gone) == ("stopped, pythonw.exe, kept from an earlier run of this job, is missing. Move "
                           ".release/windows-signing/0.78.0 aside to start over")
    assert heard[-1] == "stopped, pythonw.exe, kept from an earlier run of this job, is missing. Move " \
                        ".release/windows-signing/0.78.0 aside to start over"

    for error, temp in ((PermissionError, "state.json.k2x_9q.tmp"), (FileNotFoundError, "state.json.k2x_9q.tmp"),
                        (PermissionError, "state.json.Pat Private Name.tmp"),
                        (FileNotFoundError, "record.json.Pat Private Name.tmp")):
        def unsaved(self):
            raise error(13, "No", str(self.dir / temp))
        said = stops(unsaved, "--rehearsal")
        assert said.startswith("stopped, %s could not be saved, %s. Check that .release/windows-signing/"
                               "rehearsal-0.78.0 can be written" % (temp.split(".")[0] + ".json", error.__name__))
        assert "aside" not in said and "missing" not in said and "k2x" not in said and "Pat" not in said

    def unreadable(self):
        raise PermissionError(13, "Permission denied", str(self.dir / "package" / "pat-private-notes.txt"))
    assert stops(unreadable) == "stopped, an unexpected PermissionError"

    def elsewhere(self):
        raise FileNotFoundError(2, "No such file", "/home/pat/PaperPull.exe")
    assert stops(elsewhere) == "stopped, an unexpected FileNotFoundError"

    def broken(self):
        raise KeyError("/home/pat/x")
    assert stops(broken, "--ref", "some-branch") == "stopped, an unexpected KeyError"


def test_ctrl_c_in_any_command_is_said_in_fixed_words(monkeypatch, capsys):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr(windows_sign.Signing, "run", interrupted)
    monkeypatch.setattr(windows_sign, "install_agent", interrupted)
    monkeypatch.setattr(windows_sign, "test_agent", interrupted)
    monkeypatch.setattr(windows_sign, "check_record", interrupted)
    for argv in (["sign", "0.78.0"], ["install-agent"], ["test-agent"], ["check-record", "0.78.0", COMMIT, "x"]):
        assert windows_sign.main(argv) == 130
        assert capsys.readouterr().err.strip() == "stopped by Ctrl-C"


def test_the_agent_commands_never_show_a_traceback(monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise OSError(5, "Input/output error", "/home/pat/.ssh/id_ed25519")
    monkeypatch.setattr(windows_sign, "install_agent", broken)
    monkeypatch.setattr(windows_sign, "test_agent", broken)
    for argv in (["install-agent"], ["test-agent"]):
        assert windows_sign.main(argv) == 1
        assert capsys.readouterr().err.strip() == "stopped, an unexpected OSError"


def test_a_stage_from_before_the_tag_went_by_its_full_name_still_resumes():
    files = ["PaperPull.exe"]
    manifest = {"kind": "paperpull-windows-stage", "version": "0.78.0", "commit": COMMIT, "run_id": 50,
                "ref": "v0.78.0", "files": [{"path": "PaperPull.exe", "sha256": "0" * 64}],
                "stage": [{"path": "PaperPull.exe", "sha256": "0" * 64}]}
    kwargs = dict(version="0.78.0", commit=COMMIT, run=50)
    assert windows_sign.check_manifest(manifest, files, ref="refs/tags/v0.78.0", **kwargs)
    with pytest.raises(windows_sign.Stop):
        windows_sign.check_manifest(dict(manifest, ref="v0.79.0"), files, ref="refs/tags/v0.78.0", **kwargs)
    with pytest.raises(windows_sign.Stop):
        windows_sign.check_manifest(dict(manifest, ref="refs/tags/v0.78.0"), files, ref="v0.78.0", **kwargs)
    workflow = (REPO / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    assert "$sameRef = ($m.ref -replace '^refs/tags/', '') -ceq ($ref -replace '^refs/tags/', '')" in workflow


def test_a_tag_of_a_tag_is_followed_five_deep_and_no_further(tmp_path):
    class Nested(FakeTags):
        def __init__(self, depth):
            super().__init__({"v0.78.0"}, {})
            self.depth = depth

        def gh(self, *args, timeout=600):
            path = args[1].split("/", 3)[3]
            if path.startswith("git/ref/tags/"):
                return json.dumps({"object": {"type": "tag", "sha": "%040d" % 1}})
            if path.startswith("git/tags/"):
                n = int(path[len("git/tags/"):])
                last = n == self.depth
                return json.dumps({"object": {"type": "commit" if last else "tag",
                                              "sha": COMMIT if last else "%040d" % (n + 1)}})
            return super().gh(*args, timeout=timeout)
    assert windows_sign.Signing(Nested(5), "0.78.0", "v0.78.0", root=tmp_path).resolve() == COMMIT
    with pytest.raises(windows_sign.Stop, match="GitHub has no tag"):
        windows_sign.Signing(Nested(6), "0.78.0", "v0.78.0", root=tmp_path).resolve()


def test_two_saves_at_once_never_take_each_others_file(tmp_path, monkeypatch):
    """A save that starts while another is between writing and renaming
    its file, which with one shared name renamed it from under the first."""
    path = tmp_path / "state.json"
    real, nested = os.replace, []

    def replace(src, dst):
        if not nested:
            nested.append(src)
            windows_sign.write_json(path, {"saved": "second"})
        real(src, dst)
    monkeypatch.setattr(windows_sign.os, "replace", replace)
    windows_sign.write_json(path, {"saved": "first"})
    assert json.loads(path.read_text()) == {"saved": "first"}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["state.json"]
    assert Path(nested[0]).name.startswith("state.json.") and nested[0].endswith(".tmp")
