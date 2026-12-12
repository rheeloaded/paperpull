"""Offline regression for a two-page BW-Bank Sammeldownload."""
from io import BytesIO
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit
from zipfile import ZIP_BZIP2, ZIP_DEFLATED, ZipFile, ZipInfo

import pytest
from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP.parents[1] / "core"))

import bwbank_batch as site
from paperpull_core import intake, receipt_pdf


def inbox(number):
    pages = "".join(
        f'<input type="submit" name="page" value="{n}" {"disabled" if n == number else ""}>'
        for n in (1, 2)
    )
    return f"""
    <form class="postfach" method="post" action="{site.INBOX}">
      <label for="select">Seite auswählen</label>
      <input id="select" type="checkbox" class="is-indeterminate-able"
        onclick="document.getElementById('row').checked = this.checked">
      <button type="submit" aria-label="Auswahl: Herunterladen" name="download" value="zip">
        Herunterladen
      </button>
      <table><tr class="postbox-message-row"><td>
        <input id="row" type="checkbox" name="selected" value="{number}">Document
      </td></tr></table>
      <div class="bpager"><div class="pagerbuttons">{pages}</div></div>
    </form>
    <script>
      document.querySelector('form').addEventListener('submit', event => {{
        if (event.submitter.name === 'download') {{
          event.preventDefault();
          if (document.getElementById('row').checked) location.href = '{site.BATCH}';
        }}
      }});
    </script>
    """


def test_all_closes_each_result_and_downloads_both_pages(tmp_path):
    saved = []
    current = 1

    def serve(route):
        nonlocal current
        path = urlsplit(route.request.url).path
        if path == site.INBOX:
            form = parse_qs(route.request.post_data or "")
            current = int(form.get("page", [current])[0])
            return route.fulfill(content_type="text/html; charset=utf-8", body=inbox(current))
        if path == site.BATCH:
            return route.fulfill(content_type="text/html; charset=utf-8", body=f"""
              <a class="nav-back nbf-guided-tour-navigation_close" title="Schließen"
                 href="{site.INBOX}">X</a>
              <script>setTimeout(() => location.href = '/documents.zip', 200)</script>
            """)
        if path == "/documents.zip":
            saved.append(current)
            data = BytesIO()
            with ZipFile(data, "w") as archive:
                archive.writestr(f"document-{current}.pdf", b"%PDF-1.7")
            return route.fulfill(body=data.getvalue(), headers={
                "Content-Type": "application/zip",
                "Content-Disposition": "attachment; filename=documents.zip",
            })
        return route.abort()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
        ])
        try:
            page = browser.new_page(accept_downloads=True)
            page.route("**/*", serve)
            page.goto(site.BASE + site.INBOX)
            site.run(page, "all", tmp_path)
            assert page.url == site.BASE + site.INBOX
        finally:
            browser.close()

    assert saved == [1, 2]
    assert len(list(tmp_path.glob("*.zip"))) == 2


def _zip(tmp_path, names):
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(name, b"%PDF-1.7")
    return path


def test_a_zip_is_counted_by_its_pdfs_and_other_files(tmp_path):
    assert site.check_zip(_zip(tmp_path, ["a.pdf", "sub/b.PDF", "note.txt"])) == (2, 1)


@pytest.mark.parametrize("names", [
    ["../a.pdf"], ["/a.pdf"], ["sub/../../a.pdf"], ["C:/a.pdf"], ["..\\a.pdf"],
    ["note.txt"], [],
])
def test_a_zip_that_could_write_elsewhere_or_holds_no_pdf_is_not_kept(tmp_path, names):
    with pytest.raises(site.PostboxError):
        site.check_zip(_zip(tmp_path, names))


def test_a_file_that_is_not_a_zip_is_not_kept(tmp_path):
    path = tmp_path / "batch.zip"
    path.write_bytes(b"PK\x03\x04 not really")
    with pytest.raises(site.PostboxError):
        site.check_zip(path)


def test_a_zip_listing_more_files_than_paperpull_opens_is_not_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(intake, "ZIP_MEMBERS", 3)
    with pytest.raises(site.PostboxError, match="more than PaperPull opens"):
        site.check_zip(_zip(tmp_path, [f"{n}.pdf" for n in range(4)]))
    assert site.check_zip(_zip(tmp_path, [f"{n}.pdf" for n in range(3)])) == (3, 0)


def test_a_zip_with_a_file_over_the_size_limit_is_not_kept(tmp_path, monkeypatch):
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("a.pdf", b"\0" * 5000)
    assert path.stat().st_size < 1000
    monkeypatch.setattr(intake, "DOCUMENT_BYTES", 1000)
    with pytest.raises(site.PostboxError, match="larger than a document"):
        site.check_zip(path)


def test_a_zip_larger_than_a_document_may_be_is_not_kept(tmp_path, monkeypatch):
    path = _zip(tmp_path, ["a.pdf"])
    monkeypatch.setattr(intake, "DOCUMENT_BYTES", path.stat().st_size - 1)
    with pytest.raises(site.PostboxError, match="larger than a document"):
        site.check_zip(path)


def test_a_zip_that_unpacks_far_past_its_size_is_not_kept(tmp_path):
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("a.pdf", b"\0" * (intake.ZIP_RATIO_FROM + 1024 * 1024))
    assert path.stat().st_size * intake.ZIP_RATIO < intake.ZIP_RATIO_FROM
    with pytest.raises(site.PostboxError, match="times its packed size"):
        site.check_zip(path)


def _understated(tmp_path, said=100, true=5000, name="a.pdf"):
    """A deflated file whose list says it is `said` bytes, with the sum made
    over those, though it unpacks to `true`."""
    import struct
    import zlib
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr(name, b"\0" * true)
    raw = bytearray(path.read_bytes())
    at = raw.index(b"PK\x01\x02")
    struct.pack_into("<I", raw, at + 16, zlib.crc32(b"\0" * said))
    struct.pack_into("<I", raw, at + 24, said)
    # The file's own header says the same, or the two would not agree.
    struct.pack_into("<I", raw, raw.index(b"PK\x03\x04") + 14, zlib.crc32(b"\0" * said))
    struct.pack_into("<I", raw, raw.index(b"PK\x03\x04") + 22, said)
    path.write_bytes(bytes(raw))
    return path


def test_a_file_that_unpacks_to_more_than_its_list_says_is_not_kept(tmp_path):
    path = _understated(tmp_path)
    # Read as it says, zipfile stops at the size and finds the sum right.
    with ZipFile(path) as archive:
        assert archive.read("a.pdf") == b"\0" * 100
    with pytest.raises(site.PostboxError, match="more than it said"):
        site.check_zip(path)


def test_a_stored_file_with_a_wrong_sum_is_not_kept(tmp_path):
    import struct
    path = _zip(tmp_path, ["a.pdf"])
    raw = bytearray(path.read_bytes())
    struct.pack_into("<I", raw, raw.index(b"PK\x01\x02") + 16, 12345)
    struct.pack_into("<I", raw, raw.index(b"PK\x03\x04") + 14, 12345)
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def test_a_file_that_unpacks_to_less_than_its_list_says_is_not_kept(tmp_path):
    import struct
    import zlib
    path = _understated(tmp_path, said=100, true=100)
    raw = bytearray(path.read_bytes())
    at = raw.index(b"PK\x01\x02")
    struct.pack_into("<I", raw, at + 24, 5000)
    struct.pack_into("<I", raw, raw.index(b"PK\x03\x04") + 22, 5000)
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="less than it said"):
        site.check_zip(path)


def test_an_end_record_that_counts_more_files_than_the_list_holds_is_not_kept(tmp_path):
    import struct
    path = _zip(tmp_path, ["a.pdf"])
    raw = bytearray(path.read_bytes())
    at = raw.rindex(b"PK\x05\x06")
    struct.pack_into("<HH", raw, at + 8, 2, 2)
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="own count"):
        site.check_zip(path)


def test_a_deflate_stream_cut_before_its_end_is_not_kept(tmp_path):
    import struct
    import zlib
    body = b"%PDF-1.7 " * 20
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    cut = packer.compress(body) + packer.flush(zlib.Z_SYNC_FLUSH)
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("a.pdf", cut)
    raw = bytearray(path.read_bytes())
    crc = zlib.crc32(body)
    for head, kind, crc_at, size_at in ((b"PK\x03\x04", 8, 14, 22), (b"PK\x01\x02", 10, 16, 24)):
        at = raw.index(head)
        struct.pack_into("<H", raw, at + kind, 8)
        struct.pack_into("<I", raw, at + crc_at, crc)
        struct.pack_into("<I", raw, at + size_at, len(body))
    path.write_bytes(bytes(raw))
    with ZipFile(path) as archive:
        assert archive.read("a.pdf") == body
    with pytest.raises(site.PostboxError, match="does not end"):
        site.check_zip(path)


@pytest.mark.parametrize("where", ["end", "member"])
def test_an_archive_in_more_than_one_part_is_not_kept(tmp_path, where):
    import struct
    path = _zip(tmp_path, ["a.pdf"])
    raw = bytearray(path.read_bytes())
    if where == "end":
        struct.pack_into("<H", raw, raw.rindex(b"PK\x05\x06") + 4, 1)
    else:
        struct.pack_into("<H", raw, raw.index(b"PK\x01\x02") + 34, 1)
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="more than one part"):
        site.check_zip(path)


def test_a_folder_entry_with_no_header_where_the_list_says_is_not_kept(tmp_path):
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("folder/", b"")
        archive.writestr("a.pdf", b"%PDF-1.7")
    raw = bytearray(path.read_bytes())
    at = raw.index(b"PK\x03\x04")
    raw[at:at + 4] = b"XXXX"
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def test_a_folder_entry_that_points_at_another_files_header_is_not_kept(tmp_path):
    import struct
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("folder/", b"")
        archive.writestr("a.pdf", b"%PDF-1.7")
    raw = bytearray(path.read_bytes())
    first = raw.index(b"PK\x01\x02")
    second = raw.index(b"PK\x01\x02", first + 4)
    struct.pack_into("<I", raw, first + 42, struct.unpack_from("<I", raw, second + 42)[0])
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def test_a_file_stored_in_the_list_and_deflated_in_its_header_is_not_kept(tmp_path):
    import struct
    path = _zip(tmp_path, ["a.pdf"])
    raw = bytearray(path.read_bytes())
    struct.pack_into("<H", raw, raw.index(b"PK\x03\x04") + 8, 8)
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def test_two_files_whose_bytes_overlap_are_not_kept(tmp_path):
    import struct
    path = _zip(tmp_path, ["a.pdf", "b.pdf"])
    raw = bytearray(path.read_bytes())
    first = raw.index(b"PK\x01\x02")
    second = raw.index(b"PK\x01\x02", first + 4)
    # The second file's header placed inside the first's packed bytes, the
    # first's own length run on past it, though both names and sums agree.
    struct.pack_into("<I", raw, first + 20, 80)
    struct.pack_into("<I", raw, raw.index(b"PK\x03\x04") + 18, 80)
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def _patched(tmp_path, names, edit):
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(name, b"%PDF-1.7")
    raw = bytearray(path.read_bytes())
    edit(raw)
    path.write_bytes(bytes(raw))
    return path


def test_two_entries_that_share_one_header_are_not_kept(tmp_path):
    import struct
    import warnings

    def share(raw):
        first = raw.index(b"PK\x01\x02")
        second = raw.index(b"PK\x01\x02", first + 4)
        struct.pack_into("<I", raw, second + 42, 0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        path = _patched(tmp_path, ["a.pdf", "a.pdf"], share)
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def test_a_file_whose_bytes_run_into_the_list_is_not_kept(tmp_path):
    import struct

    def run_on(raw):
        struct.pack_into("<I", raw, raw.index(b"PK\x03\x04") + 18, 40)
        struct.pack_into("<I", raw, raw.index(b"PK\x01\x02") + 20, 40)
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(_patched(tmp_path, ["a.pdf"], run_on))


@pytest.mark.parametrize("edit", [
    lambda raw: raw.__setitem__(raw.index(b"PK\x03\x04") + 30, ord("b")),
    lambda raw: raw.__setitem__(raw.index(b"PK\x03\x04") + 6, 2),
    lambda raw: raw.__setitem__(raw.index(b"PK\x03\x04") + 14, 7),
    lambda raw: raw.__setitem__(raw.index(b"PK\x03\x04") + 22, 7),
], ids=["name", "flags", "sum", "size"])
def test_a_header_that_disagrees_with_the_list_is_not_kept(tmp_path, edit):
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(_patched(tmp_path, ["a.pdf"], edit))


def _agree(path):
    with open(path, "rb") as f, ZipFile(f) as z:
        return receipt_pdf._entries_agree(z, z.infolist())


def test_the_rule_for_entries_alone_refuses_a_shared_header_and_a_run_into_the_list(tmp_path):
    import struct
    import warnings

    def share(raw):
        first = raw.index(b"PK\x01\x02")
        second = raw.index(b"PK\x01\x02", first + 4)
        struct.pack_into("<I", raw, second + 42, 0)

    def run_on(raw):
        struct.pack_into("<I", raw, raw.index(b"PK\x03\x04") + 18, 40)
        struct.pack_into("<I", raw, raw.index(b"PK\x01\x02") + 20, 40)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        shared = _patched(tmp_path, ["a.pdf", "a.pdf"], share)
    assert not _agree(shared)
    (tmp_path / "batch.zip").unlink()
    assert not _agree(_patched(tmp_path, ["a.pdf"], run_on))
    (tmp_path / "batch.zip").unlink()
    assert _agree(_patched(tmp_path, ["a.pdf", "b.pdf"], lambda raw: None))


def test_a_folder_entry_named_differently_in_its_header_is_not_kept(tmp_path):
    path = _patched(tmp_path, ["folder/", "a.pdf"],
                    lambda raw: raw.__setitem__(raw.index(b"PK\x03\x04") + 30, ord("g")))
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def test_a_name_that_reads_two_ways_is_not_kept(tmp_path):
    def cut(raw):
        for head, at in ((b"PK\x03\x04", 30), (b"PK\x01\x02", 46)):
            i = raw.index(head) + at
            raw[i + 1:i + 2] = b"\x00"
    with pytest.raises(site.PostboxError, match="named in a way"):
        site.check_zip(_patched(tmp_path, ["a.pdf"], cut))


def test_a_second_name_in_a_unicode_path_field_is_not_kept(tmp_path):
    import struct
    path = tmp_path / "batch.zip"
    info = ZipInfo("a.pdf")
    body = b"\x01" + b"\0\0\0\0" + b"../x.pdf"
    info.extra = struct.pack("<HH", 0x7075, len(body)) + body
    with ZipFile(path, "w") as archive:
        archive.writestr(info, b"%PDF-1.7")
    with pytest.raises(site.PostboxError, match="named in a way"):
        site.check_zip(path)


def test_an_empty_deflated_file_is_whole(tmp_path):
    import struct
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("a.pdf", b"%PDF-1.7")
        archive.writestr("note.txt", b"")
    raw = bytearray(path.read_bytes())
    # The second file, packed as deflated with nothing packed and nothing said.
    first = raw.index(b"PK\x03\x04")
    second = raw.index(b"PK\x03\x04", first + 4)
    struct.pack_into("<H", raw, second + 8, 8)
    at = raw.index(b"PK\x01\x02")
    at = raw.index(b"PK\x01\x02", at + 4)
    struct.pack_into("<H", raw, at + 10, 8)
    path.write_bytes(bytes(raw))
    with ZipFile(path) as archive:
        assert archive.read("note.txt") == b""
    assert site.check_zip(path) == (1, 1)


def test_bytes_after_the_end_of_a_packed_stream_are_not_kept(tmp_path):
    import struct
    import zlib
    body = b"%PDF-1.7 " * 20
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = packer.compress(body) + packer.flush() + b"junk"
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("a.pdf", packed)
    raw = bytearray(path.read_bytes())
    for head, kind, crc_at, size_at in ((b"PK\x03\x04", 8, 14, 22), (b"PK\x01\x02", 10, 16, 24)):
        at = raw.index(head)
        struct.pack_into("<H", raw, at + kind, 8)
        struct.pack_into("<I", raw, at + crc_at, zlib.crc32(body))
        struct.pack_into("<I", raw, at + size_at, len(body))
    path.write_bytes(bytes(raw))
    with ZipFile(path) as archive:
        assert archive.read("a.pdf") == body
    with pytest.raises(site.PostboxError, match="after the end"):
        site.check_zip(path)


def test_a_locked_file_is_refused_in_fixed_words_that_never_name_it(tmp_path, capsys, caplog):
    import struct
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("KONTO4711.pdf", b"%PDF-1.7")
    raw = bytearray(path.read_bytes())
    for head, flags in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        struct.pack_into("<H", raw, raw.index(head) + flags, 1)
    path.write_bytes(bytes(raw))
    caplog.set_level("DEBUG")
    with pytest.raises(site.PostboxError, match="password") as why:
        site.check_zip(path)
    seen = str(why.value) + capsys.readouterr().out + caplog.text
    assert "KONTO4711" not in seen


def test_a_zip_zipfile_cannot_read_says_nothing_of_its_files(tmp_path, monkeypatch, caplog):
    import zipfile
    def boom(self, *args, **kwargs):
        raise RuntimeError("File 'KONTO4711.pdf' is encrypted")
    path = tmp_path / "batch.zip"
    # Stored, which zipfile reads through ZipFile.open (a deflated file is
    # unpacked from its packed bytes in one pass here).
    with ZipFile(path, "w") as archive:
        archive.writestr("KONTO4711.pdf", b"%PDF-1.7")
    monkeypatch.setattr(zipfile.ZipFile, "open", boom)
    caplog.set_level("DEBUG")
    with pytest.raises(site.PostboxError) as why:
        site.check_zip(path)
    assert "KONTO4711" not in str(why.value) + caplog.text


def test_a_zip_packed_a_way_paperpull_does_not_read_is_not_kept(tmp_path):
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w", ZIP_BZIP2) as archive:
        archive.writestr("a.pdf", b"%PDF-1.7")
    with pytest.raises(site.PostboxError, match="stored or deflated"):
        site.check_zip(path)


def test_a_zip_of_many_small_files_that_unpack_far_together_is_not_kept(tmp_path):
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for n in range(3):
            archive.writestr(f"{n}.pdf", b"\0" * (4 * 1024 * 1024))
    with pytest.raises(site.PostboxError, match="times its packed size"):
        site.check_zip(path)


class _Stream:
    """A file that cannot seek, so zipfile streams and writes a data
    descriptor after each file's packed bytes."""

    def __init__(self):
        self.data = bytearray()

    def write(self, piece):
        self.data += piece
        return len(piece)

    def flush(self):
        pass


def _streamed(tmp_path, method=ZIP_DEFLATED, names=("a.pdf",)):
    stream = _Stream()
    with ZipFile(stream, "w", method) as archive:
        for name in names:
            archive.writestr(name, b"%PDF-1.7 " * 20)
    path = tmp_path / "batch.zip"
    path.write_bytes(bytes(stream.data))
    with ZipFile(path) as archive:
        assert all(i.flag_bits & 0x8 for i in archive.infolist())
    return path


@pytest.mark.parametrize("method", [ZIP_DEFLATED, 0], ids=["deflated", "stored"])
def test_a_streamed_file_with_its_data_descriptor_is_kept(tmp_path, method):
    assert site.check_zip(_streamed(tmp_path, method, ("a.pdf", "b.txt"))) == (1, 1)


def test_a_streamed_file_whose_descriptor_has_no_signature_is_kept(tmp_path):
    path = _streamed(tmp_path)
    raw = bytearray(path.read_bytes())
    at = raw.index(b"PK\x07\x08")
    del raw[at:at + 4]
    # The list begins four bytes earlier.
    import struct
    end = raw.rindex(b"PK\x05\x06")
    struct.pack_into("<I", raw, end + 16, struct.unpack_from("<I", raw, end + 16)[0] - 4)
    path.write_bytes(bytes(raw))
    assert site.check_zip(path) == (1, 0)


def _forged(prefix: bytes, target: int) -> bytes:
    """Four bytes that, after `prefix`, make a CRC-32 of `target`."""
    import zlib
    table = []
    for n in range(256):
        c = n
        for _ in range(8):
            c = (c >> 1) ^ 0xEDB88320 if c & 1 else c >> 1
        table.append(c)
    top = {entry >> 24: n for n, entry in enumerate(table)}
    want = target ^ 0xFFFFFFFF
    steps = []
    for _ in range(4):
        n = top[want >> 24]
        steps.append(n)
        want = ((want ^ table[n]) << 8) & 0xFFFFFFFF
    state = zlib.crc32(prefix) ^ 0xFFFFFFFF
    out = bytearray()
    for n in reversed(steps):
        out.append((state ^ n) & 0xFF)
        state = (state >> 8) ^ table[n]
    assert zlib.crc32(prefix + bytes(out)) == target
    return bytes(out)


def _end_moved(raw, by):
    import struct
    end = raw.rindex(b"PK\x05\x06")
    struct.pack_into("<I", raw, end + 16, struct.unpack_from("<I", raw, end + 16)[0] + by)


@pytest.mark.parametrize("method", [ZIP_DEFLATED, 0], ids=["deflated", "stored"])
def test_a_streamed_file_whose_sum_looks_like_the_signature_is_kept(tmp_path, method):
    body = b"%PDF-1.7 "
    body += _forged(body, 0x08074B50)
    stream = _Stream()
    with ZipFile(stream, "w", method) as archive:
        archive.writestr("a.pdf", body)
    raw = bytearray(stream.data)
    at = raw.index(b"PK\x07\x08")
    assert raw[at + 4:at + 8] == b"PK\x07\x08"
    # The descriptor written without its signature, its sum then first.
    del raw[at:at + 4]
    _end_moved(raw, -4)
    path = tmp_path / "batch.zip"
    path.write_bytes(bytes(raw))
    assert site.check_zip(path) == (1, 0)


def test_a_sixty_four_bit_descriptor_is_not_read_as_two_halves(tmp_path):
    import struct
    stream = _Stream()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        archive.writestr("a.pdf", b"")
    raw = bytearray(stream.data)
    at = raw.index(b"PK\x07\x08")
    assert raw[at + 4:at + 16] == struct.pack("<3L", 0, 2, 0)
    path = tmp_path / "batch.zip"
    path.write_bytes(bytes(raw))
    assert site.check_zip(path) == (1, 0)
    # The same file with the sizes as eight bytes each, low halves 2 and 0.
    raw[at + 8:at + 16] = struct.pack("<QQ", 2, 0)
    _end_moved(raw, 8)
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def test_an_entry_with_a_zip64_extra_field_is_not_kept(tmp_path):
    import struct
    path = tmp_path / "batch.zip"
    info = ZipInfo("a.pdf")
    info.extra = struct.pack("<HH", 1, 0)
    with ZipFile(path, "w") as archive:
        archive.writestr(info, b"%PDF-1.7")
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


@pytest.mark.parametrize("where", ["local", "list"])
def test_a_zip64_extra_field_in_only_one_header_is_not_kept(tmp_path, where):
    import struct
    path = tmp_path / "batch.zip"
    info = ZipInfo("a.pdf")
    info.extra = struct.pack("<HH", 1, 0)
    with ZipFile(path, "w") as archive:
        archive.writestr(info, b"%PDF-1.7")
    raw = bytearray(path.read_bytes())
    # The other header's field is made another kind.
    head = b"PK\x01\x02" if where == "local" else b"PK\x03\x04"
    at = raw.index(head) + (46 if head == b"PK\x01\x02" else 30) + len("a.pdf")
    assert raw[at:at + 2] == b"\x01\x00"
    raw[at:at + 2] = b"\x99\x99"
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def test_an_archive_with_a_zip64_end_record_is_not_kept(tmp_path):
    import struct
    path = _patched(tmp_path, ["a.pdf"], lambda raw: None)
    assert site.check_zip(path) == (1, 0)
    raw = bytearray(path.read_bytes())
    end = raw.rindex(b"PK\x05\x06")
    size, offset = struct.unpack_from("<LL", raw, end + 12)
    record = struct.pack("<4sQHHLLQQQQ", b"PK\x06\x06", 44, 45, 45, 0, 0, 1, 1, size, offset)
    locator = struct.pack("<4sLQL", b"PK\x06\x07", 0, end, 1)
    raw[end:end] = record + locator
    path.write_bytes(bytes(raw))
    with ZipFile(path) as archive:
        assert archive.namelist() == ["a.pdf"]
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


@pytest.mark.parametrize("junk", [b"junk", b"\0" * 4])
@pytest.mark.parametrize("signed", [True, False])
def test_bytes_between_a_descriptor_and_what_follows_it_are_not_kept(tmp_path, junk, signed):
    stream = _Stream()
    with ZipFile(stream, "w") as archive:
        archive.writestr("a.pdf", b"%PDF-1.7")
    raw = bytearray(stream.data)
    at = raw.index(b"PK\x07\x08")
    if not signed:
        del raw[at:at + 4]
        _end_moved(raw, -4)
    at = raw.index(b"PK\x01\x02")
    raw[at:at] = junk
    _end_moved(raw, len(junk))
    path = tmp_path / "batch.zip"
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def _folder_packed(tmp_path, packed):
    """A folder entry that says it is empty and deflated, with `packed`
    in the place of its packed bytes."""
    import struct
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("folder/", packed)
        archive.writestr("a.pdf", b"%PDF-1.7")
    raw = bytearray(path.read_bytes())
    for head, kind, crc_at, size_at in ((b"PK\x03\x04", 8, 14, 22), (b"PK\x01\x02", 10, 16, 24)):
        at = raw.index(head)
        struct.pack_into("<H", raw, at + kind, 8)
        struct.pack_into("<I", raw, at + crc_at, 0)
        struct.pack_into("<I", raw, at + size_at, 0)
    path.write_bytes(bytes(raw))
    return path


def test_a_deflated_folder_with_bytes_after_its_empty_stream_is_not_kept(tmp_path):
    with pytest.raises(site.PostboxError, match="folder in the ZIP held data"):
        site.check_zip(_folder_packed(tmp_path, b"\x03\x00junk"))
    assert site.check_zip(_folder_packed(tmp_path, b"\x03\x00")) == (1, 0)


def test_a_folders_packed_bytes_are_read_a_piece_at_a_time(tmp_path, monkeypatch):
    import zlib
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = packer.compress(b"x") + packer.flush() + b"j" * 100000
    path = _folder_packed(tmp_path, packed)
    sizes = []
    real = intake.inflate_raw_count

    def spy(chunks, limit, seen=None):
        def record():
            for chunk in chunks:
                sizes.append(len(chunk))
                yield chunk
        return real(record(), limit, seen)
    monkeypatch.setattr(intake, "inflate_raw_count", spy)
    with pytest.raises(site.PostboxError, match="folder in the ZIP held data"):
        site.check_zip(path)
    # Stopped at the first byte that came out, not read to the end.
    assert sizes and max(sizes) <= 4096 and sum(sizes) <= 4096


@pytest.mark.parametrize("what", ["sum", "packed", "size", "missing"])
def test_a_streamed_file_whose_descriptor_disagrees_or_is_missing_is_not_kept(tmp_path, what):
    import struct
    path = _streamed(tmp_path)
    raw = bytearray(path.read_bytes())
    at = raw.index(b"PK\x07\x08")
    if what == "missing":
        raw[at:at + 16] = b"\0" * 16
    else:
        struct.pack_into("<I", raw, at + {"sum": 4, "packed": 8, "size": 12}[what], 7)
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def test_an_empty_deflated_folder_beside_a_pdf_is_kept(tmp_path):
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("folder/", b"")
        archive.writestr("a.pdf", b"%PDF-1.7")
    with ZipFile(path) as archive:
        folder = archive.getinfo("folder/")
        assert (folder.file_size, folder.compress_size) == (0, 2)
    assert site.check_zip(path) == (1, 0)


def test_a_deflated_folder_that_inflates_to_data_is_not_kept(tmp_path):
    import struct
    import zlib
    body = b"%PDF-1.7"
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = packer.compress(body) + packer.flush()
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("folder/", packed)
        archive.writestr("a.pdf", b"%PDF-1.7")
    raw = bytearray(path.read_bytes())
    # The folder says it is empty, with the packed bytes of a file.
    for head, crc_at, size_at in ((b"PK\x03\x04", 14, 22), (b"PK\x01\x02", 16, 24)):
        at = raw.index(head)
        struct.pack_into("<I", raw, at + crc_at, 0)
        struct.pack_into("<I", raw, at + size_at, 0)
        struct.pack_into("<H", raw, at + (8 if head == b"PK\x03\x04" else 10), 8)
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="folder in the ZIP held data"):
        site.check_zip(path)


@pytest.mark.parametrize("flag", [0x20, 0x40], ids=["patched", "strong"])
def test_a_file_flagged_patched_or_strongly_locked_is_not_kept(tmp_path, flag):
    def flagged(raw):
        for head, at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            raw[raw.index(head) + at] |= flag
    path = _patched(tmp_path, ["a.pdf"], flagged)
    with pytest.raises(site.PostboxError, match="patched or strongly locked"):
        site.check_zip(path)


@pytest.mark.parametrize("which", ["packed", "size"])
def test_a_file_whose_own_header_says_a_zip64_size_is_not_kept(tmp_path, which):
    import struct
    at = {"packed": 18, "size": 22}[which]

    def big(raw):
        struct.pack_into("<I", raw, raw.index(b"PK\x03\x04") + at, 0xFFFFFFFF)
        # The list says the same, as a ZIP64 entry's would.
        struct.pack_into("<I", raw, raw.index(b"PK\x01\x02") + at + 2, 0xFFFFFFFF)
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(_patched(tmp_path, ["a.pdf"], big))


def test_a_folder_entry_that_carries_data_is_not_kept(tmp_path):
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("folder/", b"%PDF-1.7")
        archive.writestr("a.pdf", b"%PDF-1.7")
    with pytest.raises(site.PostboxError, match="folder in the ZIP held data"):
        site.check_zip(path)


def test_a_deflated_file_with_a_wrong_sum_is_not_kept(tmp_path):
    import struct
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("a.pdf", b"%PDF-1.7 " * 40)
    raw = bytearray(path.read_bytes())
    struct.pack_into("<I", raw, raw.index(b"PK\x01\x02") + 16, 12345)
    struct.pack_into("<I", raw, raw.index(b"PK\x03\x04") + 14, 12345)
    path.write_bytes(bytes(raw))
    with pytest.raises(site.PostboxError, match="its own check"):
        site.check_zip(path)


def test_a_deflated_file_is_unpacked_once_to_be_counted(tmp_path, monkeypatch):
    import zlib
    path = tmp_path / "batch.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("a.pdf", b"%PDF-1.7 " * 40)
    made = []
    real = zlib.decompressobj

    def counting(*args, **kwargs):
        made.append(1)
        return real(*args, **kwargs)
    monkeypatch.setattr(zlib, "decompressobj", counting)
    assert site.check_zip(path) == (1, 0)
    assert len(made) == 1
