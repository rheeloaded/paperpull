"""Offline v7 tests: actual App/main, original numbering, PDF and history.
Browser and session responses are synthetic.
"""
import io, json, os, re, sys, tempfile, unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch, MagicMock
from urllib.parse import urlsplit
HERE=Path(__file__).resolve().parent
# Also runs as apps/ing/tests/test_manual_period.py in a repository.
if HERE.name=="tests":
    HERE=HERE.parent
    CORE=HERE.parents[1]/"core"
else:
    CORE=HERE.parent/"paperpull/core"
sys.path[:0]=[str(HERE),str(CORE)]
import ing_site as site
import ing_docs as docs
from supervised_page import Element, SupervisedPage
from paperpull_core.run_reporting import ListNotRead
from pypdf import PdfWriter, PdfReader

CONF={"include_unread":True,"read_archive":True}
def pdf(name):
    w=PdfWriter(); w.add_blank_page(width=200,height=200); w.add_metadata({"/Subject":"document "+name})
    buf=io.BytesIO(); w.write(buf); return buf.getvalue().ljust(4000,b" ")
def candidate(name, date="2026-01-28", subject=None):
    return {"name":name,"kind":"Kontoauszug","subject":subject or "Kontoauszug "+name,
            "date":date,"unread":False}
def raw_area(rows):
    return {"table_present":True,"settled":True,"truncated":False,"pagination":0,
            "empty":not rows,"rows":rows}

class Bank(SupervisedPage):
    def __init__(self):
        # two indistinguishable metadata in Postbox/archive on purpose;
        # globally numbered as two occurrences, not one each.
        self.lists={
            ("postbox",""):[candidate("p1",subject="Kontoauszug alike"),candidate("p2","2026-02-28")],
            ("postbox","Child"):[candidate("c1","2026-03-28")],
            ("archive",""):[candidate("a1",subject="Kontoauszug alike"),candidate("a2","2020-03-17")],
            ("archive","Child"):[candidate("c2","2020-04-17")],
        }
        self.active=("postbox",""); self.origin=1; self.url=site.URLS["documents"]
        self.filters=[]; self.fetches=[]; self.history=[]; self.fail_activate=None; self.changed=None
        self.fail_fetch=None; self.read_effect=None
        self.init_supervised()
    @property
    def version(self):
        return self.origin
    @version.setter
    def version(self, value):
        self.origin = value
    def goto(self, url, **_):
        return self.list_session.navigate(url)
    def wait_for_timeout(self, _ms):
        pass
    def evaluate(self, js, arg=None):
        return self.supervised_evaluate(js, arg)
    def move(self,source,tab):
        self.active=(source,tab); self.origin+=1; self.url=site._AREAS[source]+f"?{self.origin}"
        self.reset_period()
    def accounts(self,page,source,*,require_readable=False):
        self.move(source,""); return ["","Child"]
    def open(self,page,source,again=False):
        self.move(source,""); return True
    def enter(self,page,source,tab,*,require_readable=False):
        self.move(source,tab); return ["Own","Child"]
    def identity(self,page,tab,source):
        if self.active!=(source,tab): raise site.ListStopped("wrong synthetic account")
        return (("Own","Child"),int(bool(tab)))
    def matches(self,page,tab,source):
        return self.active==(source,tab)
    def refresh(self,page,tab,source,*,required,scroll):
        self.identity(page,tab,source)
        self.filters.append(self.active); self.history.append(("filter",self.active))
        if self.fail_activate==self.active and self.filters.count(self.active)>1:
            raise site.ListStopped("simulated filter confirmation failure")
        self.origin+=1; self.url=site._AREAS[source]+f"?{self.origin}"
        self.maximum_address = self.url
        self.apply_maximum()
        if self.changed==self.active and self.filters.count(self.active)>1:
            self.lists[self.active].append(candidate("unexpected"))
        element = MagicMock()
        element.evaluate.return_value = False
        return dict(identity=self.identity(page,tab,source), origin=self.origin,
                    page_url=self.url, element=element, filtered=True), self.look(page, scroll)
    def look(self,page,scroll):
        rows=[]
        for r in self.lists[self.active]:
            rows.append(dict(kind=r["kind"],subject=r["subject"],date=r["date"],
                             unread=r["unread"],hrefs=[self.url+f"-{self.origin}-{r['name']}-download"]))
        return raw_area(rows)
    def fetch(self,page,href):
        found=re.search(r"-(\d+)-(\w+)-download$",href)
        assert found and int(found[1])==self.origin
        name=found[2]
        assert name in [r["name"] for r in self.lists[self.active]]
        self.fetches.append(name); self.history.append(("fetch",self.active))
        if name==self.fail_fetch: raise KeyboardInterrupt
        rows=self.lists[self.active]
        if self.read_effect=="own":
            next(r for r in rows if r["name"]==name)["unread"]=False
        elif self.read_effect=="neighbor":
            next(r for r in rows if r["name"]!=name)["unread"]=False
        elif self.read_effect=="multiple":
            for r in rows: r["unread"]=False
        elif self.read_effect=="reorder":
            r=next(r for r in rows if r["name"]==name)
            r["unread"]=False; rows.remove(r); rows.append(r)
        return pdf(name)

class Flow(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); self.out=self.root/"out"; self.cfg=self.root/"config.json"
        cfg=json.loads((HERE/"config.example.json").read_text())
        cfg.update(owner="Test User",output_dir=str(self.out),profile_dir=str(self.root/"profile"),
                   cdp_url="http://127.0.0.1:9",delay_min_seconds=0,delay_max_seconds=0,default_start_date="",
                   read_marked_account_row=True,read_archive=True,include_unread=True)
        self.cfg.write_text(json.dumps(cfg))
        self.bank=Bank(); self.stack=ExitStack(); self.addCleanup(self.stack.close)
        for name,value in {
            "_accounts":self.bank.accounts,"_open_area":self.bank.open,
            "_enter_account":self.bank.enter,"_manual_identity":self.bank.identity,
            "_manual_view_matches":self.bank.matches,"_manual_refresh":self.bank.refresh,
            "_look":self.bank.look,"_fetch":self.bank.fetch,
            "_document_origin":lambda p:self.bank.origin,
            "_filter_is_max":lambda p:p.maximum_address == p.url,
            "_list_element":Element,
            "looks_signed_out":lambda p:False,"detect_security_challenge":lambda p:None,
            "ensure_statements":lambda p:True,
        }.items(): self.stack.enter_context(patch.object(site,name,value))
        self.stack.enter_context(patch.object(docs.App,"page",lambda app:self.bank))
        self.stack.enter_context(patch.object(docs.App,"_on_its_site",lambda app:self.bank))
        self.stack.enter_context(patch.object(docs.App,"close",lambda app:None))
        self.stack.enter_context(patch.object(docs.App,"_delay",lambda app:None))
        self.stack.enter_context(patch.object(docs.App,"_setup_logging",lambda app:None))
        site._listing.clear()
    def run_app(self,*args):
        site._listing.clear()
        return docs.main(["--config",str(self.cfg),*args])
    def test_real_app_all_across_groups_and_history(self):
        self.assertEqual(self.run_app("--all","--yes"),0)
        self.assertEqual(set(self.bank.fetches),{"p1","p2","a1","a2","c1","c2"})
        self.assertEqual(len(self.bank.fetches),6)
        self.assertEqual(len(list(self.out.rglob("*.pdf"))),6)
        self.assertEqual({PdfReader(p).metadata.subject for p in self.out.rglob("*.pdf")},
                         {"document "+x for x in ("p1","p2","a1","a2","c1","c2")})
        self.assertEqual(len(self.bank.filters),8)
        self.bank.fetches.clear()
        self.assertEqual(self.run_app("--all","--yes"),0)
        self.assertFalse(self.bank.fetches)
        self.assertEqual(len(list(self.out.rglob("*.pdf"))),6)
    def test_filtered_downloads_keep_the_named_home_and_child_apart(self):
        cfg = json.loads(self.cfg.read_text())
        cfg["home_account_folder"] = "Home"
        self.cfg.write_text(json.dumps(cfg))

        self.assertEqual(self.run_app("--all", "--yes"), 0)

        files = {}
        for path in self.out.rglob("*.pdf"):
            account = path.relative_to(self.out).parts[1]
            files.setdefault(account, set()).add(PdfReader(path).metadata.subject)
        self.assertEqual(files, {
            "Home": {"document p1", "document p2", "document a1", "document a2"},
            "Child": {"document c1", "document c2"},
        })
        self.assertEqual(len(self.bank.filters), 8)

    def test_switching_holder_or_view_confirms_the_new_filter(self):
        self.assertEqual(self.run_app("--all", "--yes"), 0)

        self.assertEqual(self.bank.history[4:], [
            ("filter", ("postbox", "Child")), ("fetch", ("postbox", "Child")),
            ("filter", ("postbox", "")), ("fetch", ("postbox", "")), ("fetch", ("postbox", "")),
            ("filter", ("archive", "")), ("fetch", ("archive", "")), ("fetch", ("archive", "")),
            ("filter", ("archive", "Child")), ("fetch", ("archive", "Child")),
        ])

    def test_a_refused_refresh_leaves_the_listing_incomplete(self):
        self.bank.refresh_status = 403
        with self.assertRaises(ListNotRead):
            self.run_app("--all", "--yes")
        self.assertEqual(self.bank.fetches, ["c1", "p2"])
        self.assertEqual(len(list(self.out.rglob("*.pdf"))), 2)
        self.assertFalse(json.loads((self.out / "last-listing.json").read_text())["complete"])
        self.assertIsNone(site._guarded_batch)

    def test_a_frame_embedded_in_the_list_does_not_stop_the_downloads(self):
        self.bank.refresh_frame = "https://elsewhere.example/frame"
        self.assertEqual(self.run_app("--all", "--yes"), 0)
        self.assertEqual(len(list(self.out.rglob("*.pdf"))), 6)
        self.assertTrue(self.bank.frame_decisions)
        self.assertEqual(set(self.bank.frame_decisions), {"Fetch.failRequest"})

    def test_filtered_group_stops_if_the_holder_leaves_ing(self):
        activate = site.activate_guarded_download_area

        def leave_ing(*args):
            activate(*args)
            self.bank.url = "https://elsewhere.example/inbox"

        with (patch.object(site, "activate_guarded_download_area", leave_ing),
              patch.object(docs.App, "download_one") as download_one):
            with self.assertRaises(ListNotRead):
                self.run_app("--all", "--yes")
        download_one.assert_not_called()
        self.assertFalse(self.bank.fetches)
    def test_max_docs_and_resume(self):
        self.assertEqual(self.run_app("--all","--yes","--max-docs","2"),0)
        first=set(self.bank.fetches); self.assertEqual(len(first),2)
        self.bank.fetches.clear()
        self.assertEqual(self.run_app("--resume"),0)
        self.assertEqual(set(self.bank.fetches)&first,set())
        self.assertEqual(len(self.bank.fetches),4)
    def test_resume_when_everything_is_complete_reads_only_the_period(self):
        self.assertEqual(self.run_app("--all", "--yes"), 0)
        before = list(self.bank.history), self.bank.origin
        with patch.object(docs.App, "cmd_discover", side_effect=AssertionError("read the lists")), \
                patch.object(site, "_look", side_effect=AssertionError("read a list")):
            self.assertEqual(self.run_app("--resume"), 0)
        self.assertEqual((self.bank.history, self.bank.origin), before)
        with patch.object(docs.App, "page", side_effect=AssertionError("opened ING")):
            self.assertEqual(self.run_app("--resume", "--dry-run"), 0)
    def test_changed_view_stops_before_fetch(self):
        # First batch contains newest document in child postbox.
        self.bank.changed=("postbox","Child")
        with self.assertRaises(ListNotRead): self.run_app("--all","--yes")
        self.assertFalse(self.bank.fetches)
        self.assertEqual(json.loads((self.out/"last-listing.json").read_text())["complete"],False)
        self.assertIsNone(site._guarded_batch)
    def test_interruption_resume_keeps_first_pdf(self):
        # Newest child document first, own February second.
        self.bank.fail_fetch="p2"
        self.assertEqual(self.run_app("--all","--yes"),130)
        self.assertEqual(len(list(self.out.rglob("*.pdf"))),1)
        self.bank.fail_fetch=None; self.bank.fetches.clear()
        self.assertEqual(self.run_app("--resume"),0)
        self.assertNotIn("c1",self.bank.fetches)
        self.assertEqual(len(list(self.out.rglob("*.pdf"))),6)
    def test_filter_confirmation_failure_keeps_first_group(self):
        self.bank.fail_activate=("postbox","")
        with self.assertRaises(ListNotRead): self.run_app("--all","--yes")
        self.assertEqual(self.bank.fetches,["c1"])
        self.assertEqual(len(list(self.out.rglob("*.pdf"))),1)
        self.assertIsNone(site._guarded_batch)
    def test_default_archive_checks_session_after_filtered_postbox(self):
        def refresh(page, tab, source, *, required, scroll):
            if source == "postbox":
                return self.bank.refresh(page, tab, source, required=required, scroll=scroll)
            assert not required
            return dict(identity=self.bank.identity(page, tab, source), origin=self.bank.origin,
                        page_url=self.bank.url, element=None, filtered=False), self.bank.look(page, scroll)

        def challenge(page):
            if set(page.fetches) == {"c1", "p2", "p1"}:
                return "Possible rate limiting detected"
            return None

        with patch.object(site, "_manual_refresh", refresh), \
                patch.object(site, "detect_security_challenge", challenge), \
                patch.object(docs.browser_launcher, "ask_or_none", return_value=None) as ask:
            with self.assertRaises(SystemExit) as stop:
                self.run_app("--all", "--yes")
        self.assertEqual(stop.exception.code, 0)
        ask.assert_called_once()
        self.assertEqual(self.bank.fetches, ["c1", "p2", "p1"])
        self.assertEqual(self.bank.active, ("postbox", ""))
        self.assertEqual(len(list(self.out.rglob("*.pdf"))), 3)

    def test_discover_only_no_downloads(self):
        self.assertEqual(self.run_app("--discover"),0)
        self.assertEqual(len(self.bank.filters),4)
        self.assertFalse(self.bank.fetches)
    def test_legacy_config_setting_does_not_disable_fix(self):
        cfg=json.loads(self.cfg.read_text()); cfg["manual_postbox_period"]=False
        self.cfg.write_text(json.dumps(cfg))
        self.assertEqual(self.run_app("--all","--yes"),0)
        self.assertEqual(set(self.bank.fetches),{"p1","p2","a1","a2","c1","c2"})
        self.assertEqual(len(self.bank.filters),8)
    def test_native_exact_range(self):
        self.assertEqual(self.run_app("--all","--yes","--start-date","2026-02-01","--end-date","2026-02-28"),0)
        self.assertEqual(self.bank.fetches,["p2"])
    def test_native_default_start_date(self):
        cfg=json.loads(self.cfg.read_text()); cfg["default_start_date"]="2026-03-01"
        self.cfg.write_text(json.dumps(cfg))
        self.assertEqual(self.run_app("--all","--yes"),0)
        self.assertEqual(self.bank.fetches,["c1"])
    def test_missing_account_tabs_not_complete(self):
        with patch.object(site, "tabs_not_read",
                          side_effect=[[]] * 4 + [["synthetic incomplete tabs"]]):
            with self.assertRaises(ListNotRead): self.run_app("--all","--yes")
        self.assertFalse(self.bank.fetches)
        self.assertFalse(json.loads((self.out/"last-listing.json").read_text())["complete"])
    def test_unverified_filter_stops_discovery_before_any_get(self):
        with patch.object(site,"_filter_is_max",return_value=False):
            with self.assertRaises(SystemExit): self.run_app("--discover")
        self.assertFalse(self.bank.fetches)
    def _new_unread_twins(self,effect):
        self.bank.lists[("postbox","Child")]=[
            dict(candidate(x,"2026-12-22","Kontoauszug alike"),unread=True)
            for x in ("t1","t2","t3")]
        self.bank.read_effect=effect
    def test_unread_identical_rows_download_once_each(self):
        self._new_unread_twins("own")
        self.assertEqual(self.run_app("--all","--yes","--year","2026","--max-docs","3"),0)
        self.assertEqual(self.bank.fetches,["t1","t2","t3"])
        saved={p:p.read_bytes() for p in self.out.rglob("*.pdf")}
        self.assertEqual({PdfReader(p).metadata.subject for p in saved},
                         {"document t1","document t2","document t3"})
        self.bank.fetches.clear()
        self.assertEqual(self.run_app("--all","--yes","--year","2026","--max-docs","3"),0)
        self.assertFalse(self.bank.fetches)
        self.assertEqual({p:p.read_bytes() for p in self.out.rglob("*.pdf")},saved)
    def test_partial_identical_history_is_not_guessed_after_new_listing(self):
        self._new_unread_twins("own")
        self.assertEqual(self.run_app("--all","--yes","--year","2026","--max-docs","1"),0)
        self.assertEqual(self.bank.fetches,["t1"])
        saved={p:p.read_bytes() for p in self.out.rglob("*.pdf")}
        self.bank.fetches.clear()
        # Upstream cannot identify old transient ids after a new discovery;
        # do not weaken that safeguard to make a partial twin group resume.
        self.run_app("--all","--yes","--year","2026","--max-docs","3")
        self.assertFalse(self.bank.fetches)
        self.assertEqual({p:p.read_bytes() for p in self.out.rglob("*.pdf")},saved)
        progress=json.loads((self.out/"progress.json").read_text())
        self.assertEqual(sum(r.get("notes")=="The list does not say which of the documents alike this is"
                             for r in progress.values()),2)
    def test_neighbor_read_change_stops(self):
        self._new_unread_twins("neighbor")
        with self.assertRaises(ListNotRead): self.run_app("--all","--yes","--year","2026","--max-docs","3")
        self.assertEqual(self.bank.fetches,["t1"])
    def test_multiple_read_changes_stop(self):
        self._new_unread_twins("multiple")
        with self.assertRaises(ListNotRead): self.run_app("--all","--yes","--year","2026","--max-docs","3")
        self.assertEqual(self.bank.fetches,["t1"])
    def test_reordered_read_row_stops(self):
        self._new_unread_twins("reorder")
        with self.assertRaises(ListNotRead): self.run_app("--all","--yes","--year","2026","--max-docs","3")
        self.assertEqual(self.bank.fetches,["t1"])
    def test_unread_excluded_never_downloaded(self):
        self._new_unread_twins("own")
        cfg=json.loads(self.cfg.read_text()); cfg["include_unread"]=False
        self.cfg.write_text(json.dumps(cfg))
        self.assertEqual(self.run_app("--all","--yes","--year","2026","--max-docs","3"),0)
        self.assertFalse(set(self.bank.fetches)&{"t1","t2","t3"})
    def test_scope_and_type(self):
        self.assertEqual(self.run_app("--all","--yes","--year","2020"),0)
        self.assertEqual(set(self.bank.fetches),{"a2","c2"})

class SiteTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(site._listing.clear)
        self.page=MagicMock()
        key=site._view_key(self.page,"archive","",CONF)
        self.row={"source":"archive","tab":""}
        site._listing.update(page=self.page,rows=[self.row],key=site._listing_key(CONF),at=-999999)
        site._listing["manual_views"]={key:(("metadata",),)}
    def test_expired_global_cache_pinned_without_navigation(self):
        with site.guarded_download_batch(self.page,CONF):
            self.assertEqual(site._all_rows(self.page,CONF),[self.row])
            with self.assertRaises(site.ListStopped): site._all_rows(self.page,CONF,fresh=True)
            with self.assertRaises(site.ListStopped): site._all_rows(object(),CONF)
        self.assertIsNone(site._guarded_batch)
        self.assertNotIn("rows",site._listing)
    def test_cross_view_forbidden(self):
        with site.guarded_download_batch(self.page,CONF):
            site._guarded_batch["active"]=site._view_key(self.page,"archive","",CONF)
            with self.assertRaises(site.ListStopped): site._read_area(self.page,"postbox",CONF)
    def test_missing_current_approval_forbidden(self):
        with site.guarded_download_batch(self.page,CONF):
            site._guarded_batch["active"]=site._view_key(self.page,"archive","",CONF)
            with self.assertRaises(site.ListStopped): site._read_area(self.page,"archive",CONF)
    def test_unknown_view_cannot_activate(self):
        with site.guarded_download_batch(self.page,CONF):
            with self.assertRaises(site.ListStopped): site.activate_guarded_download_area(self.page,"postbox","",CONF)
    def test_incomplete_listing_refused(self):
        site._listing.pop("rows")
        with self.assertRaises(site.ListStopped):
            with site.guarded_download_batch(self.page,CONF): pass


class ViewTests(unittest.TestCase):
    def test_only_exact_read_transition_between_filtered_views(self):
        row=("kind","subject","22.12.2026","2026-12-22",True,"","sig",0,1,1)
        read=row[:4]+(False,)+row[5:]
        before=((row,), {("sig",0):"old"})
        after=((read,), {("sig",0):"new"})
        site._check_new_view(before,after,0)
        for old,new,allowed in (
                (before,after,None),
                (after,((row,), before[1]),0),
                (before,((read[:5]+("unread",)+read[6:],), after[1]),0),
                (before,((read[:1]+("other",)+read[2:],), after[1]),0),
                (before,((read,row), after[1]),0)):
            with self.assertRaises(site.ListStopped): site._check_new_view(old,new,allowed)
    def test_pending_permission_not_set_for_excluded_or_other_view(self):
        page=MagicMock(); key=site._view_key(page,"postbox","",CONF)
        row={"source":"postbox","tab":"","sig":"sig","rank":0,"group":1}
        meta=("kind","subject","22.12.2026","2026-12-22",True,"","sig",0,1,1)
        view={"sample":((meta,), {("sig",0):"link"}), "downloaded":set()}
        with patch.object(site,"_guarded_batch",{"active":key,"view":view}):
            site._note_downloaded_row(page,row,dict(CONF,include_unread=False))
            site._note_downloaded_row(page,dict(row,tab="Child"),CONF)
            self.assertNotIn("read_row",view)
            site._note_downloaded_row(page,row,CONF)
            self.assertEqual(view["read_row"],0)
    def test_no_extra_period_config(self):
        self.assertNotIn("manual_postbox_period", json.loads((HERE/"config.example.json").read_text()))
        self.assertFalse(hasattr(site,"manual_period"))

if __name__=="__main__": unittest.main()
