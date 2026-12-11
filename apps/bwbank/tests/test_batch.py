"""Offline regression for a two-page BW-Bank Sammeldownload."""
from io import BytesIO
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit
from zipfile import ZIP_BZIP2, ZIP_DEFLATED, ZipFile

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
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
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
