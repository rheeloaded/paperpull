"""Offline v7 tests: actual App/main, original numbering, PDF and history.
Browser/session responses are synthetic; the CDP event policy is tested separately.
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
from paperpull_core.run_reporting import ListNotRead
from pypdf import PdfWriter, PdfReader

CONF={"include_unread":True,"read_archive":True}
REAL_RELOAD=site._reload_confirmed_view
def pdf(name):
    w=PdfWriter(); w.add_blank_page(width=200,height=200); w.add_metadata({"/Subject":"document "+name})
    buf=io.BytesIO(); w.write(buf); return buf.getvalue().ljust(4000,b" ")
def candidate(name, date="2026-01-28", subject=None):
    return {"name":name,"kind":"Kontoauszug","subject":subject or "Kontoauszug "+name,
            "date":date,"unread":False}
def raw_area(rows):
    return {"table_present":True,"settled":True,"truncated":False,"pagination":0,
            "empty":not rows,"rows":rows}

class Bank:
    def __init__(self):
        # two indistinguishable metadata in Postbox/archive on purpose;
        # globally numbered as two occurrences, not one each.
        self.lists={
            ("postbox",""):[candidate("p1",subject="Kontoauszug alike"),candidate("p2","2026-02-28")],
            ("postbox","Child"):[candidate("c1","2026-03-28")],
            ("archive",""):[candidate("a1",subject="Kontoauszug alike"),candidate("a2","2020-03-17")],
            ("archive","Child"):[candidate("c2","2020-04-17")],
        }
        self.active=("postbox",""); self.origin=1; self.url=site.URLS["documents"]; self.approved={}
        self.filters=[]; self.confirmations=[]; self.fetches=[]; self.history=[]; self.fail_activate=None; self.changed=None
        self.fail_fetch=None; self.read_effect=None
    def move(self,source,tab):
        self.active=(source,tab); self.origin+=1; self.url=site._AREAS[source]+f"?{self.origin}"
    def accounts(self,page,source,config=None):
        self.move(source,""); return ["","Child"]
    def open(self,page,source,again=False):
        self.move(source,""); return True
    def enter(self,page,source,tab):
        self.move(source,tab); return ["Own","Child"]
    def identity(self,page,tab,source):
        if self.active!=(source,tab): raise site.ListStopped("wrong synthetic account")
        return (("Own","Child"),int(bool(tab)))
    def matches(self,page,tab,source):
        return self.active==(source,tab)
    def refresh(self,page,tab,source):
        self.identity(page,tab,source)
        self.filters.append(self.active); self.history.append(("filter",self.active))
        if self.fail_activate==self.active and self.filters.count(self.active)>1:
            raise site.ListStopped("simulated reauthorization failure")
        self.origin+=1; self.url=site._AREAS[source]+f"?{self.origin}"
        if self.changed==self.active and self.filters.count(self.active)>1:
            self.lists[self.active].append(candidate("unexpected"))
        return self.identity(page,tab,source)
    def look(self,page,scroll):
        rows=[]
        for r in self.lists[self.active]:
            rows.append(dict(kind=r["kind"],subject=r["subject"],date=r["date"],
                             unread=r["unread"],hrefs=[self.url+f"-{self.origin}-{r['name']}-download"]))
        return raw_area(rows)
    def confirm(self,page,source,tab,config,area,identity):
        self.confirmations.append(self.active)
        self.origin+=1
        self.url=site._AREAS[source]+f"?{self.origin}"
        new=site._checked_area(self.look(page,True),source,config,True)
        site._check_new_view(site._view_sample(area),site._view_sample(new))
        view={"address":self.url,
            "identity":identity,"sample":site._view_sample(new),"origin":self.origin,"page_url":self.url}
        return new,view
    def reload(self,page,source,tab,config,view):
        self.identity(page,tab,source)
        if self.url!=view["address"]: raise site.ListStopped("stale URL")
        # Simulate fresh DOM and fresh links, same exact GET address.
        self.origin+=1
        new=site._checked_area(self.look(page,True),source,config,True)
        sample=site._view_sample(new)
        site._check_new_view(view["sample"],sample,view.get("read_row"))
        view.update(sample=sample,origin=self.origin,page_url=self.url)
        view.pop("read_row",None)
        self.history.append(("reload",self.active))
        return new
    def goto(self,address,**kwargs):
        assert address==self.url
        self.origin+=1
        self.history.append(("reload",self.active))
        return object()
    def wait_for_timeout(self,ms): pass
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
            "_look":self.bank.look,"_confirm_manual_get":self.bank.confirm,
            "_reload_confirmed_view":self.bank.reload,"_fetch":self.bank.fetch,
            "_document_origin":lambda p:self.bank.origin,"_filter_is_max":lambda p:True,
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
        self.assertEqual(len(self.bank.confirmations),4)
        # Reopening each group happens once after complete discovery.
        self.assertEqual(len([x for x in self.bank.history if x[0]=="reload"]),6)
        self.bank.fetches.clear(); self.bank.confirmations.clear()
        self.assertEqual(self.run_app("--all","--yes"),0)
        self.assertFalse(self.bank.fetches)
        self.assertFalse(self.bank.confirmations)
        self.assertEqual(len(list(self.out.rglob("*.pdf"))),6)
    def test_max_docs_and_resume(self):
        self.assertEqual(self.run_app("--all","--yes","--max-docs","2"),0)
        first=set(self.bank.fetches); self.assertEqual(len(first),2)
        self.bank.fetches.clear()
        self.assertEqual(self.run_app("--resume"),0)
        self.assertEqual(set(self.bank.fetches)&first,set())
        self.assertEqual(len(self.bank.fetches),4)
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
    def test_reauthorization_failure_keeps_first_group(self):
        self.bank.fail_activate=("postbox","")
        with self.assertRaises(ListNotRead): self.run_app("--all","--yes")
        self.assertEqual(self.bank.fetches,["c1"])
        self.assertEqual(len(list(self.out.rglob("*.pdf"))),1)
        self.assertIsNone(site._guarded_batch)
    def test_discover_only_no_downloads(self):
        self.assertEqual(self.run_app("--discover"),0)
        self.assertEqual(len(self.bank.filters),4)
        self.assertFalse(self.bank.confirmations)
        self.assertFalse(self.bank.fetches)
    def test_legacy_config_setting_does_not_disable_fix(self):
        cfg=json.loads(self.cfg.read_text()); cfg["manual_postbox_period"]=False
        self.cfg.write_text(json.dumps(cfg))
        self.assertEqual(self.run_app("--all","--yes"),0)
        self.assertEqual(set(self.bank.fetches),{"p1","p2","a1","a2","c1","c2"})
        self.assertEqual(len(self.bank.filters),8)
        self.assertEqual(len(self.bank.confirmations),4)
    def test_native_exact_range(self):
        self.assertEqual(self.run_app("--all","--yes","--start-date","2026-02-01","--end-date","2026-02-28"),0)
        self.assertEqual(self.bank.fetches,["p2"])
    def test_native_default_start_date(self):
        cfg=json.loads(self.cfg.read_text()); cfg["default_start_date"]="2026-03-01"
        self.cfg.write_text(json.dumps(cfg))
        self.assertEqual(self.run_app("--all","--yes"),0)
        self.assertEqual(self.bank.fetches,["c1"])
    def test_missing_account_tabs_not_complete(self):
        with patch.object(site,"tabs_not_read",return_value=["synthetic incomplete tabs"]):
            with self.assertRaises(ListNotRead): self.run_app("--all","--yes")
        self.assertFalse(self.bank.fetches)
        self.assertFalse(json.loads((self.out/"last-listing.json").read_text())["complete"])
    def test_unverified_filter_stops_discovery_before_any_get(self):
        with patch.object(site,"_filter_is_max",return_value=False):
            with self.assertRaises(SystemExit): self.run_app("--discover")
        self.assertFalse(self.bank.fetches)
        self.assertFalse(self.bank.confirmations)
    def _new_unread_twins(self,effect):
        self.bank.lists[("postbox","Child")]=[
            dict(candidate(x,"2026-12-22","Kontoauszug alike"),unread=True)
            for x in ("t1","t2","t3")]
        self.bank.read_effect=effect
        # Real v7 refresh, identity and metadata checks; only browser transport
        # and CDP response are synthetic. Network policy tested separately.
        guard=MagicMock()
        guard.__enter__.return_value=guard
        guard.verified.return_value=True
        self.stack.enter_context(patch.object(site,"_ExactListGet",return_value=guard))
        self.stack.enter_context(patch.object(site,"_confirmed_get_response",return_value=True))
        self.stack.enter_context(patch.object(site,"_reload_confirmed_view",REAL_RELOAD))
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
        site._listing["manual_views"].clear()
        with self.assertRaises(site.ListStopped):
            with site.guarded_download_batch(self.page,CONF): pass


class GuardTests(unittest.TestCase):
    URL="https://banking.ing.de/app/postbox/postbox?synthetic=1"
    def setUp(self):
        self.guard=site._ExactListGet(MagicMock(),self.URL,"postbox")
        self.guard.frame="main"; self.guard.session=MagicMock()
        self.req={"frameId":"main","resourceType":"Document","requestId":"r","networkId":"n",
                  "request":{"method":"GET","url":self.URL}}
    def test_exact_get_only(self):
        for changed in ({"method":"POST"},{"hasPostData":True},{"postData":"abc"},{"url":self.URL+"2"}):
            self.assertFalse(self.guard._permit(dict(self.req,request=dict(self.req["request"],**changed))))
        self.assertTrue(self.guard._permit(self.req))
        self.assertFalse(self.guard._permit(self.req))
    def test_redirect_refused(self):
        self.assertTrue(self.guard._permit(self.req))
        self.assertFalse(self.guard._permit(dict(self.req,responseStatusCode=302)))
        self.assertFalse(self.guard._permit(dict(self.req,responseStatusCode=200,redirectedRequestId="previous")))
    def test_wrong_response_id_or_status(self):
        self.assertTrue(self.guard._permit(self.req))
        for changed in ({"responseStatusCode":403},{"responseStatusCode":200,"networkId":"other"},
                        {"responseStatusCode":200,"requestId":"other"}):
            self.assertFalse(self.guard._permit(dict(self.req,**changed)))
    def test_network_freshness(self):
        self.assertTrue(self.guard._permit(self.req))
        self.assertTrue(self.guard._permit(dict(self.req,responseStatusCode=200)))
        event={"requestId":"n","type":"Document","response":{"url":self.URL,"status":200}}
        self.guard._network_response(event)
        self.assertTrue(self.guard.verified())
        self.guard._cached({"requestId":"n"})
        self.assertFalse(self.guard.verified())
        for flag in ("fromDiskCache","fromServiceWorker","fromPrefetchCache"):
            self.guard.cached.clear()
            self.guard._network_response(dict(event,response=dict(event["response"],**{flag:True})))
            self.assertFalse(self.guard.verified())
    def test_failed_interception_does_not_release_paused_request(self):
        def blocked(command,*args):
            if command=="Fetch.failRequest": raise RuntimeError("synthetic CDP failure")
        self.guard.session.send.side_effect=blocked
        self.guard._paused(dict(self.req,request=dict(self.req["request"],method="POST")))
        self.assertFalse(self.guard.verified())
        with self.assertRaises(site.ListStopped): self.guard.__exit__()
        self.assertNotIn("Fetch.disable",[c.args[0] for c in self.guard.session.send.call_args_list])
        self.guard.session.detach.assert_not_called()
    def test_failed_stop_does_not_release_interception(self):
        self.guard.waiting=True
        self.guard.session.send.side_effect=RuntimeError("synthetic connection failure")
        with self.assertRaises(site.ListStopped): self.guard.__exit__()
        self.guard.session.send.assert_called_once_with("Page.stopLoading")
        self.guard.session.detach.assert_not_called()
    def test_successful_cleanup(self):
        self.guard.__exit__()
        self.assertEqual([c.args for c in self.guard.session.send.call_args_list], [
            ("Fetch.disable",), ("Network.setCacheDisabled", {"cacheDisabled": False}),
            ("Network.disable",),
        ])
        self.guard.session.detach.assert_called_once()
    def test_cleanup_failure_still_attempts_remaining_commands_and_detach(self):
        def blocked(command,*args):
            if command=="Network.setCacheDisabled": raise RuntimeError("synthetic CDP failure")
        self.guard.session.send.side_effect=blocked
        with self.assertRaises(site.ListStopped): self.guard.__exit__()
        self.assertEqual([c.args[0] for c in self.guard.session.send.call_args_list],
                         ["Fetch.disable", "Network.setCacheDisabled", "Network.disable"])
        self.guard.session.detach.assert_called_once()
    def test_strict_metadata_and_changed_links_preserved(self):
        before=((("same","unread"),),(("link-a",),))
        with self.assertRaises(site.ListStopped): site._check_new_view(before,before)
        with self.assertRaises(site.ListStopped): site._check_new_view(before,((("same","read"),),(("link-b",),)))
        site._check_new_view(before,(before[0],(("link-b",),)))
    def test_only_exact_read_transition_with_fresh_links(self):
        row=("kind","subject","22.12.2026","2026-12-22",True,"","sig",0,1,1)
        read=row[:4]+(False,)+row[5:]
        before=((row,), (("old",),))
        after=((read,), (("new",),))
        site._check_new_view(before,after,0)
        for old,new,allowed in (
                (before,after,None),
                (after,((row,), (("newer",),)),0),
                (before,((read,), (("old",),)),0),
                (before,((read[:5]+("unread",)+read[6:],), (("new",),)),0),
                (before,((read[:1]+("other",)+read[2:],), (("new",),)),0),
                (before,((read,row), (("new",),("new2",))),0)):
            with self.assertRaises(site.ListStopped): site._check_new_view(old,new,allowed)
    def test_pending_permission_not_set_for_excluded_or_other_view(self):
        page=MagicMock(); key=site._view_key(page,"postbox","",CONF)
        row={"source":"postbox","tab":"","sig":"sig","rank":0,"group":1}
        meta=("kind","subject","22.12.2026","2026-12-22",True,"","sig",0,1,1)
        view={"sample":((meta,), (("link",),))}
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
