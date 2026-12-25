const assert = require("node:assert/strict");
const fs = require("fs");
const bridge = eval("(" + fs.readFileSync(process.argv[2],"utf8") + ")");
const scenario = process.argv[3];
const origin = "https://example-bank.de", portal="/services_cloud/portal";
global.location = {origin, pathname:portal+"/webcomp/epostfach/postfach"};
global.document = {title:"Postfach",body:{innerText:""},querySelector:()=>null};
const domScenario = scenario.startsWith("dom_");
const holderId = i => domScenario ? "100"+i : "holder"+i;
const ownerNames = ["Owner One","Owner Two","Owner Three","Owner Four"];
if (domScenario) {
  const marker = '[data-automation-id$="_MAILBOX_BANK"]';
  const base = {getClientRects:()=>[{}],getAttribute:()=>null,parentElement:null};
  global.getComputedStyle=()=>({visibility:"visible",display:"block"});
  function mailbox(i) {
    const name={...base,innerText:ownerNames[i]};
    let shown="Kunden-Nr. "+holderId(i), label="Kundennummer "+holderId(i);
    if(scenario==="dom_mismatch" && i===1) label="Kundennummer 999";
    if(scenario==="dom_leading_zero" && i===1) shown=label="Kunden-Nr. 0"+holderId(i);
    if(scenario==="dom_unknown" && i===1) shown=label="Kunden-Nr. 999";
    if(scenario==="dom_duplicate" && i===1) shown=label="Kunden-Nr. "+holderId(0);
    const number={...base,innerText:shown,getAttribute:k=>k==="aria-label"?label:null};
    const container={querySelectorAll:s=>s.includes("description")?[name]:s.includes("subline")?[number]:[]};
    return {...base,getClientRects:()=>scenario==="dom_hidden" && i===1?[]:[{}],
      querySelectorAll:s=>s===marker?(scenario==="dom_nested_marker"&&i===1?[{}]:[]):
        (scenario==="dom_bad_structure"&&i===1?[container,container]:[container])};
  }
  document.querySelectorAll=s=>s===marker?(scenario==="dom_missing"?[3,0,1]:[3,2,0,1]).map(mailbox):[];
}
global.window={okpGlobal:{portalContext:{getSecurityService:()=>({
  getSessionExpiry:()=>Date.now()+1000000,ensureTokenForApiCall:()=>Promise.resolve()
})}}};
let actual = setTimeout;
global.setTimeout=(fn,ms)=>actual(fn,ms===300?0:ms);
// Invented pagination fixtures, independent of any live account counts.
const counts=[[7,218],[11,104],[17,132],[5,106]];
const calls=[];
let downloaded=null, failure=false;
function json(x,status=200){return new Response(JSON.stringify(x),{status,headers:{"content-type":"application/json"}})}
const msg=(id,attachments=[],parts=1)=>({docId:id,receivedTimestamp:"2024-06-01T22:30:00Z",betreff:"Test",attachments,attachmentCount:attachments.length,anzahlNachrichtenAusKorrespondenz:parts});
global.fetch=async (path,opts)=>{
  assert(opts.mode==="same-origin" && opts.credentials==="same-origin" && opts.redirect==="error");
  const url=new URL(path,origin), suffix=url.pathname.split("/").pop();
  assert.equal(url.origin,origin);
  const body=opts.body?JSON.parse(opts.body):null;
  calls.push({path,body,method:opts.method});
  if(scenario==="rate")return json({},429);
  if(scenario==="unauthorized")return json({},401);
  if(scenario==="cross_origin"){location.origin="https://other.invalid";return json({})}
  if(suffix==="liefereBerechtigteKunden"){
    assert.equal(url.search,"?institut=BANK");
    return json({jwtKundeListe:"PRIVATE-CUSTOMERS",jwtNextVersion:"PRIVATE-NEXT",kundeMitHauptKategorieZaehlerListe:counts.map((_,i)=>({kunde:{kundenId:holderId(i),name:domScenario?undefined:"Owner "+i,nachrichtenBerechtigt:scenario==="missing_permission"?undefined:true}}))});
  }
  if(suffix==="liefereDokumenteZuKunden"){
    assert.equal(body.datumVon,null);assert.equal(body.datumBis,null);assert.equal(body.nurUngeleseneDokumente,false);
    const i=+body.dokumenteZuKundenListe[0].slice(-1), j=body.hauptKategorie==="ARCHIV"?1:0;
    const total=counts[i][j], offset=+body.offset;
    const docs=Array.from({length:Math.min(100,total-offset)},(_,k)=>({
      dokumentId:scenario==="duplicate"?"same":(scenario==="holder_overlap"?"shared":i)+"-"+j+"-"+(offset+k),
      dokumentTitel:"Kontoauszug",erstellDatum:"2024-01-02",zugehoerigesObjekt:{id:"account"+i}
    }));
    if(scenario==="missing_title")delete docs[0].dokumentTitel;
    return json({dokumentListe:docs,jwtDokumentListe:"PRIVATE-DOC-"+i+"-"+j+"-"+offset,
      dokumentenZaehler:{anzahlArchivGesamt:counts[i][1]+(scenario==="count_changed"&&offset?1:0),anzahlPosteingangGesamt:counts[i][0]},
      aufsetzpunkt:scenario==="cursor_missing"?"":String(offset+100)});
  }
  if(url.pathname.includes("/messageCount/")){
    return json({count:["messages","thread_attachment","thread_union","thread_conflict"].includes(scenario)&&suffix==="holder0"&&body.nachrichtenFilter==="EINGANG"?1:0});
  }
  if(url.pathname.includes("/messages/")){
    const attachments = scenario === "thread_attachment" ? [] : [{filename:"file.pdf",binaryDataId:"attachment1",extension:"application/pdf"},{filename:"photo.jpg",extension:"jpg"}];
    return json({jwt:"PRIVATE-MESSAGE",korrespondenznachrichten:[msg("m1",attachments,2)]});
  }
  if(url.pathname.includes("/messageThread/")){
    const first = {filename:scenario==="thread_conflict"?"wrong.pdf":"file.pdf",binaryDataId:"attachment1"};
    const attachments = ["thread_attachment","thread_union"].includes(scenario) ? [first,{filename:"second.pdf",binaryDataId:"attachment2"}] : [first,{filename:"photo.jpg",extension:"jpg"}];
    return json({jwt:"PRIVATE-THREAD",korrespondenznachrichten:[msg("m1",attachments,2),msg("m2")]});
  }
  if(suffix==="documentUpload"){
    downloaded=body;return json({uploadId:"file-1",downloadTicketId:"PRIVATE-TICKET"});
  }
  if(url.pathname.includes("/messageAttachmentDownload/")){
    const expected = scenario==="thread_attachment" || decodeURIComponent(suffix)===btoa("attachment2") ? "PRIVATE-THREAD" : "PRIVATE-MESSAGE";
    assert.equal(opts.headers.jwtDocId,expected);return json({uploadId:"file-2"});
  }
  if(suffix==="downloadTicket")return json({ticketId:"PRIVATE-TICKET"});
  if(url.pathname.includes("/ticket/download/")){
    assert.equal(url.searchParams.get("downloadticket"),"PRIVATE-TICKET");
    return new Response(scenario==="bad_pdf"?"<html>sign in</html>":"%PDF-1.7\nFake");
  }
  throw Error("Unexpected request PRIVATE-SECRET");
};
(async()=>{
  if(scenario==="prompt")document.body.innerText="Bitte geben Sie die TAN ein";
  if(scenario==="wrong_route")location.pathname="/services_auth/login";
  const args={origin,nonce:"test-nonce",op:"collect"};
  const r=await bridge(args);
  if(["thread_conflict","duplicate","missing_title","cursor_missing","count_changed","missing_permission","rate","unauthorized","cross_origin","prompt","wrong_route"].includes(scenario)){
    assert.equal(r.ok,false);assert(!JSON.stringify(r).includes("PRIVATE"));
    assert(!window.__paperpullAtruviaDocumentsV040);
    if(["prompt","wrong_route"].includes(scenario))assert.equal(calls.length,0);
    if(scenario==="rate")assert.equal(r.fatal,true);
    if(scenario==="unauthorized")assert.equal(r.expired,true);
    return;
  }
  assert.equal(r.ok,true,JSON.stringify(r));assert.equal(r.summary.customers,4);
  assert.equal(calls.filter(c=>c.path.includes("liefereBerechtigteKunden")||c.path.includes("liefereDokumenteZuKunden")).length,14);
  assert.equal(r.summary.documents,600);assert.equal(r.rows.length,["thread_attachment","thread_union"].includes(scenario)?602:scenario==="messages"?601:600);
  assert.equal(new Set(r.rows.map(x=>x.item_id)).size,r.rows.length);
  assert(!JSON.stringify(r).includes("PRIVATE"));
  if(["messages","thread_attachment","thread_union"].includes(scenario)){
    assert.equal(r.summary.messages,2);
    assert.equal(r.summary.attachments,["thread_attachment","thread_union"].includes(scenario)?2:1);
    assert.equal(r.summary.other_attachments,scenario==="thread_attachment"?0:1);
    assert.equal(r.summary.text_only_messages,1);
    for (const att of r.rows.filter(x=>x.source==="Nachrichten")) {
      const a=await bridge({...args,op:"download",id:att.item_id});assert(a.ok);
    }
  }
  if(domScenario){
    const expected=scenario==="dom_exact";
    assert.equal(r.summary.dom_named_customers,expected?4:0);
    for(const row of r.rows){
      assert.equal(row.holder_name,expected?ownerNames[Number(row.holder.slice(-1))]:"");
      assert.equal(JSON.parse(row.item_id)[1],row.holder);
    }
    // Same native IDs after the DOM disappears, with no different download targets.
    const original=r.rows.map(row=>row.item_id).sort();
    document.querySelectorAll=()=>[];
    const fallback=await bridge(args);
    assert(fallback.ok);assert.equal(fallback.summary.dom_named_customers,0);
    assert.deepEqual(fallback.rows.map(row=>row.item_id).sort(),original);
  }
  const doc=r.rows.find(x=>x.holder===holderId(1)&&x.source==="ARCHIV");
  const start=calls.length;
  const wrong=await bridge({...args,op:"download",nonce:"wrong",id:doc.item_id});
  assert(!wrong.ok);assert.equal(calls.length,start);
  const result=await bridge({...args,op:"download",id:doc.item_id});
  if(scenario==="bad_pdf")assert(!result.ok);else assert(Buffer.from(result.data,"base64").toString().startsWith("%PDF-"));
  assert.equal(downloaded.jwtDokumentListe,"PRIVATE-DOC-1-1-0");
  assert(!JSON.stringify(result).includes("PRIVATE"));
})().catch(e=>{console.error(e);process.exitCode=1});
