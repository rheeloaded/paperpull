"""Atruvia API bridge adapted from Renault Bank direkt by @MelleD and PaperPull contributors.
Upstream e5423dc547f0b0a7ac4b860671474c801f8cf633, AGPL-3.0.
No browser UI controls or status-changing API calls. Tokens/tickets stay in the page.
"""
from __future__ import annotations
import hashlib
import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from paperpull_core import delivery, intake
from paperpull_core.storage import account_folder_name

class MailboxError(RuntimeError):
    """Fixed diagnostic words only."""

def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()

_API_JS = r"""// Executed inside the signed-in page. Session JWTs and download tickets
// stay here; only document metadata and requested PDF bytes leave the page.
async (args) => {
  const origin = args.origin;
  const proxy = "/services_cloud/portal/proxy-gateway/serviceproxy/";
  const core = proxy + "epostfach-core-v1/rest/de.fiduciagad.epostfach.core.api.v1.CoreApi/";
  const messages = proxy + "epostfach-kkm-nachricht-v1/rest/de.fiduciagad.epostfach.kkm.nachricht.api.v1.KKMNachrichtApi/";
  const fileRoot = "/services_cloud/portal/datasharing/ticket/download/";
  const stateKey = "__paperpullAtruviaDocumentsV040";
  const fail = (reason) => { throw new Error(reason); };
  const portal = "/services_cloud/portal";
  const deadline = Date.now() + 180000;
  let requests = 0, stage = "initial";
  const check = () => {
    if (location.origin !== origin || !(location.pathname === portal || location.pathname.startsWith(portal + "/")) ||
        /\/(?:portal-oauth|login|logout)(?:\/|$)/i.test(location.pathname)) fail("SESSION_EXPIRED");
    const text = (document.title + "\n" + (document.body?.innerText || "").slice(0,2000)).toLowerCase();
    if (document.querySelector("input[type=password]") || /tan eingeben|geben sie die tan ein|bestätigungscode|sicherheitscode|anmeldung bestätigen|freigabe in der app erforderlich|captcha|sitzung (ist )?abgelaufen|session timed out|session has expired|access denied|rate limit|zu viele anfragen|too many requests/.test(text)) fail("SECURITY_STOP");
    if (Date.now() >= deadline || requests >= 200) fail("LIMIT_STOP");
  };
  const idValid = (v) => (typeof v === "string" && v.length > 0 && v.length <= 2048) ||
    (Number.isSafeInteger(v) && v >= 0);
  const token = (v) => typeof v === "string" && v.length > 0;
  const segment = (id) => {
    if (typeof id !== "string" || !id || id.length > 2048 || id === "." || id === "..") fail("invalid identifier");
    return encodeURIComponent(id);
  };
  const allowed = (path, method) => {
    const p = new URL(path, origin);
    if (p.origin !== origin || p.username || p.password || p.hash) return false;
    if (method === "GET") {
      if (p.pathname === core + "liefereBerechtigteKunden") return p.search === "?institut=BANK";
      if (p.pathname === core + "datasharing/downloadTicket") return !p.search;
      if (p.pathname.startsWith(fileRoot)) return p.pathname.slice(fileRoot.length).length > 0 &&
        !p.pathname.slice(fileRoot.length).includes("/") &&
        [...p.searchParams.keys()].every(k => ["downloadticket", "directDownload", "requester"].includes(k));
      if (p.pathname.startsWith(messages) && !p.search) return /^(messageThread\/[^/]+|messageAttachmentDownload\/[^/]+\/[^/]+)$/.test(p.pathname.slice(messages.length));
    }
    return method === "POST" && !p.search && (p.pathname === core + "liefereDokumenteZuKunden" ||
      p.pathname === core + "datasharing/documentUpload" ||
      (p.pathname.startsWith(messages) && /^(messages|messageCount)\/[^/]+$/.test(p.pathname.slice(messages.length))));
  };
  const ask = async (path, body, extra = {}, pdf = false) => {
    const method = body === undefined ? "GET" : "POST";
    check();
    if (!allowed(path, method)) fail("refused request outside the document API");
    // Use the same public PortalContext service as the Postfach's own
    // HTTP interceptor. It refreshes an expiring access cookie within the
    // existing session, without exposing a token or attempting a login.
    const security = window.okpGlobal?.portalContext?.getSecurityService?.();
    if (!security?.ensureTokenForApiCall) fail("document session service is unavailable");
    const expiry = security.getSessionExpiry?.();
    if (typeof expiry === "number" && expiry > 0 && expiry <= Date.now()) fail("SESSION_EXPIRED");
    await new Promise((resolve, reject) => {
      let subscription;
      const clean = () => { clearTimeout(wait); try { subscription?.unsubscribe?.(); } catch {} };
      const wait = setTimeout(() => failed(), 15000);
      const ready = () => { clean(); resolve(); };
      const failed = () => { clean(); reject(new Error("SESSION_EXPIRED")); };
      try {
        const result = security.ensureTokenForApiCall();
        if (result?.subscribe) subscription = result.subscribe({complete: ready, error: failed});
        else if (result?.then) result.then(ready, failed);
        else failed();
      } catch { failed(); }
    });
    check();
    if (requests) await new Promise(resolve => setTimeout(resolve,300));
    check();
    requests++;
    const headers = {"Accept": pdf ? "application/pdf" : "application/json", "X-VP-App-Locale": "de-DE", ...extra};
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const timer = new AbortController();
    const limit = setTimeout(() => timer.abort(), 30000);
    let response;
    try {
      response = await fetch(path, {method, headers, credentials: "same-origin",
        mode: "same-origin", redirect: "error", signal: timer.signal,
        ...(body === undefined ? {} : {body: JSON.stringify(body)})});
      check();
      if (response.status === 429) fail("SECURITY_STOP");
      if ([401, 403].includes(response.status)) fail("SESSION_EXPIRED");
      if (!response.ok) fail("document API returned HTTP " + response.status);
      if (pdf) {
        const bytes = await ppRead(response);
        if (bytes.length > 100 * 1024 * 1024) fail("PDF exceeds size limit");
        if (String.fromCharCode(...bytes.slice(0, 5)) !== "%PDF-") fail("download did not return a PDF");
        let binary = "";
        for (let n = 0; n < bytes.length; n += 32768) binary += String.fromCharCode(...bytes.subarray(n, n + 32768));
        check(); return btoa(binary);
      }
      if (!(response.headers.get("content-type") || "").includes("json")) fail("document API did not return JSON");
      if (Number(response.headers.get("content-length")) > 8*1024*1024) fail("LIMIT_STOP");
      const parsed = await ppJson(response); check(); return parsed;
    } finally { clearTimeout(limit); }
  };
  const array = (value, what) => {
    if (!Array.isArray(value)) fail(what + " is not a list");
    return value;
  };
  const count = (value) => {
    if (!Number.isSafeInteger(value) || value < 0) fail("missing or invalid document count");
    return value;
  };
  try {
    check();
    if (args.op === "download") {
      stage = "download";
      const state = window[stateKey];
      const doc = state?.origin === origin && state?.nonce === args.nonce ? state.items.get(args.id) : null;
      if (!doc) fail("document session must be listed again");
      let info;
      if (doc.kind === "document") {
        info = await ask(core + "datasharing/documentUpload", {
          dokumentId: doc.id, jwtDokumentListe: doc.jwt});
      } else {
        info = await ask(messages + "messageAttachmentDownload/" + segment(doc.messageId) + "/" +
          segment(btoa(doc.binaryId)), undefined, {jwtDocId: doc.jwt});
        const ticket = await ask(core + "datasharing/downloadTicket");
        info.downloadTicketId = ticket.ticketId;
      }
      if (!token(info?.uploadId) || !token(info.downloadTicketId)) fail("document download ticket is missing");
      const query = new URLSearchParams({downloadticket: info.downloadTicketId,
        directDownload: "true", requester: "epostfach-document-download"});
      const data = await ask(fileRoot + segment(info.uploadId) + "?" + query, undefined, {}, true);
      return {ok: true, data};
    }
    if (args.op !== "collect") fail("unknown operation");
    delete window[stateKey];
    // Commit the in-page token map only when every list has been read.
    const items = new Map(), rows = [], rowIds = new Set();
    const summary = {documents: 0, messages: 0, attachments: 0, text_only_messages: 0,
                     other_attachments: 0, customers: 0, pages: 0};
    // An attachment is left out, and counted, only when what it says of
    // itself names another type and nothing it says names a PDF (a photo or
    // a Word file, whose download is never a PDF). Either its extension
    // field ("pdf", ".pdf", "application/pdf") or its file name saying PDF
    // takes it, and so does one that says nothing either way. A file taken
    // that is not a PDF fails alone at download, while a PDF left out would
    // be missing from a list called whole.
    const isPdf = (file) => {
      const extension = typeof file.extension === "string" ? file.extension.trim() : "";
      const name = String(file.filename).trim();
      const suffix = (name.match(/\.([a-z][a-z0-9]{1,4})$/i) || [])[1] || "";
      if (/pdf/i.test(extension) || /^pdf$/i.test(suffix)) return true;
      return !extension && !suffix;
    };
    stage = "customers";
    const eligible = await ask(core + "liefereBerechtigteKunden?institut=BANK");
    const customers = array(eligible.kundeMitHauptKategorieZaehlerListe, "customers");
    if (!customers.length || customers.length > 100 || !token(eligible.jwtKundeListe)) fail("no accessible bank postbox was returned");
    const jwtCustomer = eligible.jwtKundeListe;
    const seenCustomers = new Set();
    // The verified bank layout had direct name and number fields in its
    // mailbox markers, but no mat-tree/role=navigation ancestor.
    // Only the verified layout is used; no guessing, order matching,
    // zero normalization, frame traversal, or extra API request.
    const marker = '[data-automation-id$="_MAILBOX_BANK"]';
    const ownerNumber = s => (typeof s === "string" ? s.replace(/\s+/gu," ").trim() : "")
      .match(/^Kunden\s*[-\u2010-\u2015\u2212]?\s*(?:Nr\.?|nummer)\s*[:.]?\s*([0-9]+)$/iu)?.[1] || "";
    const visible = el => {
      if (!el.getClientRects().length || getComputedStyle(el).visibility !== "visible") return false;
      for (let n=el; n; n=n.parentElement) {
        const style=getComputedStyle(n);
        if (n.getAttribute("aria-hidden")==="true" || style.display==="none" ||
            style.visibility==="hidden" || style.visibility==="collapse") return false;
      }
      return true;
    };
    const displayedOwners = new Map();
    const markers = Array.from(document.querySelectorAll?.(marker) || []);
    let validOwners = markers.length <= 100;
    const visibleMarkers = validOwners ? markers.filter(visible) : [];
    validOwners = validOwners && visibleMarkers.length === customers.length;
    for (const el of visibleMarkers) {
      const containers = el.querySelectorAll(':scope > .kf-side-navigation-tree-node-text-container');
      if (el.querySelectorAll(marker).length || containers.length !== 1) {validOwners=false; break;}
      const names = containers[0].querySelectorAll(':scope > p.kf-side-navigation-tree-node-text-description');
      const numbers = containers[0].querySelectorAll(':scope > p.kf-side-navigation-tree-node-text-subline');
      if (names.length!==1 || numbers.length!==1 || !visible(names[0]) || !visible(numbers[0])) {validOwners=false; break;}
      const number = ownerNumber(numbers[0].innerText);
      const label = ownerNumber(numbers[0].getAttribute("aria-label"));
      const name = (names[0].innerText || "").replace(/\s+/gu," ").trim();
      if (!number || number!==label || !name || name.length>160 || displayedOwners.has(number)) {validOwners=false; break;}
      displayedOwners.set(number,name);
    }
    const apiCustomerIds = new Set(customers.map(entry=>String(entry?.kunde?.kundenId)));
    if (!validOwners || apiCustomerIds.size!==customers.length ||
        displayedOwners.size!==customers.length ||
        [...apiCustomerIds].some(id=>!displayedOwners.has(id))) displayedOwners.clear();
    summary.dom_named_customers = displayedOwners.size;
    const add = (id, row, source) => {
      if (rowIds.has(id)) {
        const previous = items.get(id);
        if (previous.title !== row.title || previous.date !== row.date || previous.account !== row.account)
          fail("conflicting document identity");
        return false;
      }
      if (rows.length >= 20000) fail("LIMIT_STOP");
      source.title = row.title; source.date = row.date; source.account = row.account;
      rowIds.add(id); rows.push({...row, item_id: id}); items.set(id, source); return true;
    };
    for (const entry of customers) {
      const customer = entry.kunde;
      if (!idValid(customer?.kundenId) || customer.verbundkunde) fail("unsupported customer or linked-provider postbox");
      // Read as false when missing, it left every message of this customer
      // out of a list still called whole.
      if (typeof customer.nachrichtenBerechtigt !== "boolean") fail("incomplete customer metadata");
      const customerId = String(customer.kundenId);
      if (seenCustomers.has(customerId)) fail("incomplete customer metadata");
      seenCustomers.add(customerId);
      // A holder identity comes from the authenticated customer list, never the associated account.
      // A name is optional; the folder identifier is stable even when names are absent.
      const ownerName = displayedOwners.has(customerId) ? displayedOwners.get(customerId) :
        typeof customer.name === "string" && customer.name.trim().length <= 160 ? customer.name.trim() : "";
      summary.customers++;
      if (ownerName) summary.named_customers = (summary.named_customers || 0) + 1;
      for (const category of ["POSTEINGANG", "ARCHIV"]) {
        stage = category === "ARCHIV" ? "archive" : "inbox";
        let offset = "", expected, finished = false;
        const cursors = new Set(), ids = new Set();
        for (let page = 0; page < 200; page++) {
          const result = await ask(core + "liefereDokumenteZuKunden", {
            anzahlDokumente: 100, dokumenteZuKundenListe: [customerId], offset,
            liefereDokumente: true, liefereUnterKategorienMitZaehler: true,
            datumVon: null, datumBis: null, dokumenteZurUnterKategorie: null,
            nurUngeleseneDokumente: false, dokTypCodeListe: null, hauptKategorie: category,
            jwtNextVersion: eligible.jwtNextVersion, jwtKundeListe: jwtCustomer});
          summary.pages++;
          const docs = array(result.dokumentListe, "documents");
          const total = count(result.dokumentenZaehler?.[category === "ARCHIV" ? "anzahlArchivGesamt" : "anzahlPosteingangGesamt"]);
          if (expected !== undefined && expected !== total) fail("document count changed while reading the list");
          expected = total;
          for (const d of docs) {
            if (!idValid(d?.dokumentId) || typeof d.dokumentTitel !== "string" || !d.dokumentTitel.trim() || typeof d.erstellDatum !== "string" || !d.erstellDatum.trim() || !token(result.jwtDokumentListe)) fail("incomplete document metadata");
            if (d.zugehoerigesObjekt?.id != null && !idValid(d.zugehoerigesObjekt.id)) fail("incomplete document metadata");
            const id = String(d.dokumentId);
            if (ids.has(id)) fail("document page repeated an entry");
            ids.add(id);
            if (add(JSON.stringify(["document",customerId,id]), {holder: customerId, holder_name: ownerName, title: d.dokumentTitel, date: d.erstellDatum,
              kind: d.roUnterKategorie?.unterKategorieName || "", account: String(d.zugehoerigesObjekt?.id ?? customerId),
              account_type: d.zugehoerigesObjekt?.typ || "Kunde", source: category},
              {kind: "document", id, jwt: result.jwtDokumentListe})) summary.documents++;
          }
          if (ids.size > expected) fail("document count is smaller than its list");
          if (ids.size === expected) { finished = true; break; }
          const next = result.aufsetzpunkt;
          if (!docs.length || typeof next !== "string" || !next || next.length > 8192 || cursors.has(next)) fail("document history stopped before its total");
          cursors.add(next); offset = next;
        }
        if (!finished) fail("document history reached the page limit");
      }
      if (!customer.nachrichtenBerechtigt) continue;
      const visitedMessages = new Map();
      const addMessage = (m, jwt) => {
        if (!idValid(m?.docId) || typeof m.receivedTimestamp !== "string" || !m.receivedTimestamp.trim()) fail("incomplete message metadata");
        const id = String(m.docId);
        const attachments = array(m.attachments, "message attachments");
        if (m.attachmentCount !== undefined && m.attachmentCount !== attachments.length) fail("message attachment list is incomplete");
        // A list entry and its thread can each carry attachments the other
        // does not. Count messages once, but read every copy's attachments.
        let seen = visitedMessages.get(id);
        if (!seen) {
          seen = {hasAttachments: false, other: new Set()};
          visitedMessages.set(id, seen);
          summary.messages++;
          summary.text_only_messages++;
        }
        if (attachments.length && !seen.hasAttachments) {
          seen.hasAttachments = true;
          summary.text_only_messages--;
        }
        for (const file of attachments) {
          if (typeof file?.filename !== "string" || !file.filename.trim()) fail("incomplete attachment metadata");
          if (!isPdf(file)) {
            const other = idValid(file.binaryDataId) ? String(file.binaryDataId) : file.filename;
            if (!seen.other.has(other)) {
              seen.other.add(other); summary.other_attachments++;
            }
            continue;
          }
          if (!idValid(file.binaryDataId) || !token(jwt)) fail("incomplete attachment metadata");
          const binaryId = String(file.binaryDataId);
          if (add(JSON.stringify(["attachment",customerId,id,binaryId]), {holder: customerId, holder_name: ownerName,
            title: (m.betreff || "Mitteilung") + " - " + file.filename, date: m.receivedTimestamp,
            kind: "Mitteilung", account: customerId, account_type: "Kunde", source: "Nachrichten"},
            {kind: "attachment", messageId: id, binaryId, jwt})) summary.attachments++;
        }
      };
      for (const filter of ["EINGANG", "GESENDET"]) {
        stage = filter === "EINGANG" ? "messages_inbox" : "messages_sent";
        const base = {jwtPerson: jwtCustomer, nachrichtenFilter: filter, datumVon: null, datumBis: null};
        const total = count((await ask(messages + "messageCount/" + segment(customerId), base)).count);
        const ids = new Set();
        let offset = 0;
        while (ids.size < total) {
          if (offset >= 20000) fail("message history reached its limit");
          const result = await ask(messages + "messages/" + segment(customerId), {
            ...base, offset, anzahl: 100, sortierung: "ABSTEIGEND"});
          summary.pages++;
          const listed = array(result.korrespondenznachrichten, "messages");
          if (!listed.length || !token(result.jwt)) fail("message history stopped before its total");
          for (const m of listed) {
            const id = idValid(m?.docId) ? String(m.docId) : "";
            if (!id || ids.has(id)) fail("message page repeated an entry");
            // Read as one when missing, a thread's older messages were never
            // asked for while the list was still called whole.
            const parts = m.anzahlNachrichtenAusKorrespondenz;
            if (!Number.isSafeInteger(parts) || parts < 0) fail("incomplete message metadata");
            ids.add(id); addMessage(m, result.jwt);
            if (parts > 1) {
              const thread = await ask(messages + "messageThread/" + segment(id), undefined, {jwtDocId: result.jwt});
              const chain = array(thread.korrespondenznachrichten, "message thread");
              if (new Set(chain.filter(m => idValid(m?.docId)).map(m => String(m.docId))).size < parts) fail("message thread is incomplete");
              for (const part of chain) addMessage(part, thread.jwt);
            }
          }
          offset += listed.length;
          if (ids.size > total) fail("message count is smaller than its list");
        }
        if (count((await ask(messages + "messageCount/" + segment(customerId), base)).count) !== total) fail("message count changed while reading");
      }
    }
    check();
    window[stateKey] = {items, origin, nonce: args.nonce};
    return {ok: true, rows, summary};
  } catch (error) {
    if (ppRefused(error)) throw error;
    // Return only our fixed messages, never a URL, a payload or a token.
    const message = String(error?.message || "");
    const http = /^document API returned HTTP (\d{3})$/.exec(message);
    const stop = ["SESSION_EXPIRED","SECURITY_STOP","LIMIT_STOP"].includes(message);
    return {ok:false, expired: message === "SESSION_EXPIRED", fatal: stop, stage,
      error: stop ? message : http ? "HTTP " + http[1] : "document request or schema failed"};
  }
}
"""

def classify(kind, title=""):
    patterns = (
        ("Tax Document", r"steuer|tax|freistellung|verlustbescheinigung|ertr[aä]gnis"),
        ("Credit Card Statement", r"kreditkarte|credit.?card|\bvisa\b"),
        ("Securities Document", r"depot|wertpapier|dividend|fonds|securit"),
        ("Statement", r"kontoausz|statement|tagesgeld|festgeld|zinsabrechnung|rechnungsabschluss"),
        ("Contract Information", r"vertrag|bedingung|vereinbarung|kontoer[öo]ffnung|contract"),
        ("Message", r"mitteilung|nachricht|information|message"),
    )
    # A recognized bank category is authoritative; only an unknown kind
    # falls back to the title.
    for text in (kind, title):
        for category, pattern in patterns:
            if re.search(pattern, str(text or ""), re.I):
                return category
    return "Other Document"


def filed_category(row):
    """The category a listed row's document is recorded under. The row's
    own, or the one its kind and title name, except that an Other Document
    whose title says it is a statement is recorded as one
    (renaultbank_docs._record_statement_doc), as DKB's is. Discover numbers
    the rows by it and a download finds its row by it, so the two read a
    row as the record holds it. classify reads such a title as a Statement
    already, so only a row that arrives as an Other Document needs this."""
    category = row.get("category") or classify(row.get("kind"), row.get("title"))
    title = re.sub(r"\s+", " ", str(row.get("title") or "")).strip() or "Statement"
    if category == "Other Document" and re.search(r"statement|kontoauszug", title, re.I):
        return "Statement"
    return category


def _last_sunday(year: int, month: int) -> int:
    day = 31
    while datetime(year, month, day).weekday() != 6:
        day -= 1
    return day


def _berlin(when):
    """A moment in Berlin time, by the EU rule, summer time from 01:00 UTC
    on the last Sunday of March to 01:00 UTC on the last Sunday of October.
    Worked out here because Windows' Python has no time zone data without
    an extra package (DKB's own)."""
    u = when.astimezone(timezone.utc)
    start = datetime(u.year, 3, _last_sunday(u.year, 3), 1, tzinfo=timezone.utc)
    end = datetime(u.year, 10, _last_sunday(u.year, 10), 1, tzinfo=timezone.utc)
    return u + timedelta(hours=2 if start <= u < end else 1)


_STAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[Tt ](\d{2}:\d{2}(?::\d{2})?)(\.\d+)?([Zz]|[+-]\d{2}:?\d{2})$")


def parse_date(value):
    """A day as the bank means it, YYYY-MM-DD, or "" when it names none.

    A message's receivedTimestamp is a UTC moment, and one received after
    midnight in Berlin is the day before in UTC, so a timestamp with a zone
    is read in Berlin time. A plain day is taken as it is."""
    value = str(value or "").strip()
    stamp = _STAMP_RE.match(value)
    if stamp:
        zone = stamp.group(4)
        if zone in ("Z", "z"):
            zone = "+00:00"
        elif ":" not in zone:
            zone = zone[:3] + ":" + zone[3:]
        try:
            when = datetime.fromisoformat(stamp.group(1) + "T" + stamp.group(2) + zone)
            return _berlin(when).strftime("%Y-%m-%d")
        except (ValueError, OverflowError):
            return ""
    for fmt, pattern in (("%Y-%m-%d", r"^\d{4}-\d{2}-\d{2}(?!\d)"),
                         ("%d.%m.%Y", r"^\d{2}\.\d{2}\.\d{4}(?!\d)"),
                         ("%Y%m%d", r"^\d{8}(?!\d)")):
        match = re.match(pattern, value)
        if not match:
            continue
        try:
            return datetime.strptime(match.group(), fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def holder_aliases(config):
    aliases = config.get("mailbox_names", {})
    if not isinstance(aliases, dict):
        raise MailboxError("mailbox_names must be a mapping of mailbox tags to names.")
    clean = {}
    for tag, name in aliases.items():
        if (not isinstance(tag, str) or not re.fullmatch(r"[0-9a-f]{16}", tag)
                or not isinstance(name, str) or not name.strip() or len(name) > 160
                or any(ord(c) < 32 or ord(c) == 127 for c in name)):
            raise MailboxError("Invalid mailbox_names entry: use a 16-character mailbox tag and a name.")
        clean[tag] = " ".join(name.split())
    return clean


def selector_diagnostics(page):
    # No raw metadata, DOM text, tokens or download URLs.
    return {"api_adapter": True}

class Mailbox:
    def __init__(self, page, site, config=None):
        self.page, self.site, self.config = page, site, config or {}
        self.rows = None
        self.listed_at = 0
        self.nonce = uuid.uuid4().hex

    def execute(self, op, **values):
        site = self.site
        if not site.is_safe_url(self.page.url or "") or site.looks_signed_out(self.page):
            raise site.SessionExpired("Open the signed-in bank Postfach again.")
        route=urlsplit(self.page.url).path
        if not (route == site.PORTAL_PATH or route.startswith(site.PORTAL_PATH + "/")):
            raise MailboxError("Open the Postfach manually before running Discover.")
        if site.detect_security_challenge(self.page):
            raise MailboxError("Security prompt or rate limit; stopping.")
        try:
            result = intake.evaluate(self.page, _API_JS, {"origin":site.BASE,"op":op,"nonce":self.nonce,**values},
                                     limit=8*1024*1024 if op=="collect" else None)
        except intake.TooLarge:
            if op == "download":
                return {"ok":False}
            raise MailboxError("List response exceeded the size limit.") from None
        except Exception:
            raise MailboxError("In-page request interrupted; run Discover again.") from None
        if not isinstance(result, dict):
            raise MailboxError("Unexpected API response.")
        if result.get("expired"):
            raise site.SessionExpired("Sign in again before continuing.")
        if result.get("fatal"):
            raise MailboxError("Security prompt, rate limit or scan limit; stopping.")
        if not result.get("ok") and op == "collect":
            error=result.get("error")
            if not isinstance(error,str) or not re.fullmatch(r"HTTP [0-9]{3}",error):
                error="document request or schema failed"
            stage=result.get("stage")
            if stage not in ("customers","inbox","archive","messages_inbox","messages_sent"):
                stage="initial"
            raise MailboxError("Incomplete API listing (" + stage + "): " + error)
        return result

    def fresh(self):
        self.rows = None
        self.aliases = holder_aliases(self.config)
        result = self.execute("collect")
        raw = result.get("rows")
        if not isinstance(raw,list):
            raise MailboxError("Invalid API listing.")
        rows = {}
        for row in raw:
            if not isinstance(row,dict):
                raise MailboxError("Invalid listed metadata.")
            day = parse_date(row.get("date"))
            holder, item = row.get("holder"), row.get("item_id")
            title = re.sub(r"\s+", " ", str(row.get("title") or "")).strip()
            if not day or not title or not isinstance(holder,str) or not holder or not isinstance(item,str) or not item:
                raise MailboxError("Listed document has no readable date, title or identity.")
            # Full, unambiguous bank/holder/native-ID tuple. No content hash.
            key = json.dumps([self.site.ALLOWED_HOSTS[0],item],ensure_ascii=False,separators=(",",":"))
            if key in rows:
                raise MailboxError("Listing repeats a document identity.")
            # Stable, distinct holder folder even if the API omits a display name.
            tag = digest(self.site.ALLOWED_HOSTS[0],holder)[:16]
            display = row.get("holder_name")
            display = " ".join(display.split()) if isinstance(display, str) else ""
            name = self.aliases.get(tag) or display or f"Postfach [{tag}]"
            # Keep the entire stable tag even for long names, and never
            # combine separate mailboxes that happen to have the same name.
            prefix = account_folder_name(name)[:24] if name != f"Postfach [{tag}]" else "Postfach"
            folder = account_folder_name(f"{prefix or 'Postfach'} [{tag}] - {self.site.ALLOWED_HOSTS[0][:30]}")
            rows[key] = dict(title=title,date=day,bank=self.site.ALLOWED_HOSTS[0],mailbox=holder,
                account=name,account_folder=folder,document_account=str(row.get("account","")),
                section=row.get("source",""), year=int(day[:4]), document_id=key, item_id=item,
                api_identity=True, api_category=filed_category(row), href=self.site.BASE + self.site.PORTAL_PATH)
        self.rows, self.listed_at = rows, time.monotonic()
        summary=result.get("summary") or {}
        for field in ("customers","documents","attachments","messages","text_only_messages","other_attachments","pages"):
            if type(summary.get(field)) is not int or summary[field] < 0:
                self.rows=None
                raise MailboxError("Incomplete API summary.")
        print(f"Found {summary['customers']} mailbox(es).",flush=True)
        print(f"Documents: {summary['documents']}; PDF/unknown attachments: {summary['attachments']}; "
              f"messages: {summary['messages']} (text-only: {summary['text_only_messages']}, other attachments: {summary['other_attachments']}); "
              f"list pages: {summary['pages']}.",flush=True)
        named = summary.get("named_customers", 0)
        if type(named) is int and 0 <= named <= summary["customers"]:
            print(f"Bank display names available: {named}/{summary['customers']}; "
                  f"local mailbox aliases configured: {len(self.aliases)}.", flush=True)
        verified = summary.get("dom_named_customers", 0)
        if type(verified) is int and 0 <= verified <= summary["customers"]:
            print(f"DOM-verified mailbox names: {verified}/{summary['customers']}.",flush=True)
        return rows

    def collect(self, keep=None):
        return [r for r in self.fresh().values() if keep is None or keep(r["date"][:4])]

    def download(self, doc, path):
        if not doc.api_identity or doc.bank != self.site.ALLOWED_HOSTS[0]:
            raise MailboxError("Old or foreign identity; run Discover again.")
        if self.rows is None or time.monotonic()-self.listed_at > 120:
            self.fresh()
        def match():
            row=self.rows.get(doc.document_id)
            if row is not None and any(row[k]!=getattr(doc,k) for k in ("title","date","mailbox","document_account")):
                raise MailboxError("Document or holder changed; run Discover again.")
            return row
        row=match()
        if row is None:
            # A complete, successful list no longer contains this identity.
            # Do not download another row with similar metadata.
            return False
        result=self.execute("download",id=row["item_id"])
        try:
            data=intake.decode(result.get("data"),validate=True) if result.get("ok") else b""
        except (ValueError,TypeError,intake.TooLarge):
            data=b""
        if not data.startswith(b"%PDF-"):
            # Maintainer policy: prove the session/list still works before failing only this file.
            self.fresh()
            match()
            return False
        # Delivery holds and creates the parent itself, then places the
        # checked PDF without replacing a file that arrived meanwhile.
        return delivery.place(data, path).ok
