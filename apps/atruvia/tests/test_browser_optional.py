"""Optional actual Chromium evaluation. No real bank data/network."""
import pytest
from playwright.sync_api import sync_playwright
from paperpull_core.testkit import sample_pdf
from atruvia_mailbox import Mailbox
import atruvia_site as site

def test_chromium_discovery_and_download(tmp_path):
    pdf = sample_pdf()
    with sync_playwright() as pw:
        try:
            browser=pw.chromium.launch(headless=True)
        except Exception as exc:
            pytest.skip("Playwright Chromium unavailable: "+type(exc).__name__)
        try:
            page=browser.new_page()
            def route(r):
                u=r.request.url
                if "liefereBerechtigteKunden" in u:
                    r.fulfill(json={"kundeMitHauptKategorieZaehlerListe":[{"kunde":{"kundenId":"1","nachrichtenBerechtigt":False}}],
                                   "jwtKundeListe":"synthetic"})
                elif "liefereDokumenteZuKunden" in u:
                    archived=r.request.post_data_json["hauptKategorie"]=="ARCHIV"
                    r.fulfill(json={"dokumentListe":[] if archived else [{"dokumentId":"one","dokumentTitel":"Kontoauszug",
                        "erstellDatum":"2024-01-01","zugehoerigesObjekt":{"id":"a"}}],"jwtDokumentListe":"synthetic",
                        "dokumentenZaehler":{"anzahlPosteingangGesamt":1,"anzahlArchivGesamt":0}})
                elif "documentUpload" in u:
                    r.fulfill(json={"uploadId":"file","downloadTicketId":"synthetic"})
                elif "/ticket/download/" in u:
                    r.fulfill(body=pdf,content_type="application/pdf")
                elif u == site.BASE+site.PORTAL_PATH+"/webcomp/epostfach/postfach":
                    r.fulfill(content_type="text/html",body="<html><title>Postfach</title><body>Postfach<script>window.okpGlobal={portalContext:{getSecurityService:()=>({ensureTokenForApiCall:()=>Promise.resolve()})}}</script></body></html>")
                else:
                    r.abort()
            page.route("**/*",route)
            page.goto(site.BASE+site.PORTAL_PATH+"/webcomp/epostfach/postfach")
            m=Mailbox(page,site)
            from atruvia_docs import Document
            docs=m.collect()
            assert len(docs)==1
            path=tmp_path/"download.pdf"
            assert m.download(Document(**docs[0]),path)
            assert path.read_bytes() == pdf
        finally:
            browser.close()
