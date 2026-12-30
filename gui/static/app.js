// PaperPull's panel. One page and no build step. Each view has an address
// after the #, so Back and a bookmark work, and every action is a request to
// the panel's own API, which checks it again whatever the page says.
'use strict';
// PaperPull Server, where the panel is in a browser on another computer.
const SERVER = __SERVER__;
const UBUNTU = '__UBUNTU__' === 'true';
// Whether the terms of use are still to be accepted, and which version
// (gui/app.py). Read as text, so a page served with the placeholders left
// as they are does not ask.
const TERMS_DUE = '__TERMS_DUE__' === 'true';
const TERMS_VERSION = '__TERMS_VERSION__';
const $ = id => document.getElementById(id);

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g,
    c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
}
// Remembered in this browser only, and a browser that keeps nothing, a
// private window say, just keeps nothing.
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* nothing kept */ } },
};

// -- icons, drawn with the text's own color ---------------------------------------
function sv(d, size, width) {
  return '<svg width="' + (size || 18) + '" height="' + (size || 18) + '" viewBox="0 0 24 24" fill="none" ' +
    'stroke="currentColor" stroke-width="' + (width || 2) + '" stroke-linecap="round" stroke-linejoin="round" ' +
    'aria-hidden="true">' + d + '</svg>';
}
function svFill(d, size) {
  return '<svg width="' + (size || 18) + '" height="' + (size || 18) + '" viewBox="0 0 24 24" fill="currentColor" ' +
    'aria-hidden="true">' + d + '</svg>';
}
const P = {
  chevron: '<path d="M9 6l6 6-6 6"/>', left: '<path d="M15 6l-6 6 6 6"/>',
  download: '<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>', check: '<path d="M5 12l5 5L19 7"/>',
  alert: '<path d="M12 3l9 16H3z"/><path d="M12 10v4M12 17h.01"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  restore: '<path d="M4 12a8 8 0 1 0 2.3-5.7"/><path d="M4 4v5h5"/>',
  pencil: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  tag: '<path d="M3 12V4h8l10 10-8 8z"/><path d="M7.5 7.5h.01"/>',
  shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
  report: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M8 13h8M8 17h5"/>',
  file: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/>',
  person: '<circle cx="10" cy="8" r="4"/><path d="M3 21a7 7 0 0 1 14 0M19 8v6M16 11h6"/>',
  box: '<path d="M3 7h18v4H3zM5 11v8h14v-8M10 15h4"/>', plus: '<path d="M12 5v14M5 12h14"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>', x: '<path d="M6 6l12 12M18 6L6 18"/>',
  monitor: '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
};
const DOTS = svFill('<circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/>', 20);
const PLAY = svFill('<path d="M7 5l12 7-12 7z"/>', 16);
const STOP = svFill('<rect x="6" y="6" width="12" height="12" rx="2"/>', 16);
const PAUSE = svFill('<rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/>', 26);

// -- what the panel holds ------------------------------------------------------------
let META = null;        // /api/apps
let ROWS = null;        // /api/accounts, one per provider and person
let PROVIDERS = null;   // /api/providers, for choosing providers
let PROVIDERS_BEFORE = [];   // the list a setup was chosen from, to name what it found already there
let VIEW = '';
// The wait for a sign-in to finish, waitForSignIn below.
let SIGNIN_WAIT = null;
let NOTICE_ON_THIS_PAGE = false;
const ROUTE = {view: '', app: '', account: ''};

// PaperPull Server signs a session out after hours without use, and the
// page then meets 401 on its next request, so it goes to the sign-in.
function signedOut(r) {
  if (SERVER && r.status === 401) location.href = '/login';
}
async function getJSON(url) {
  const r = await fetch(url);
  signedOut(r);
  let d = {};
  try { d = await r.json(); } catch (e) { /* not JSON */ }
  if (!r.ok) throw new Error((d && typeof d.detail === 'string' && d.detail) || 'error ' + r.status);
  return d;
}
async function postJSON(url, body) {
  const r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'},
                              body: JSON.stringify(body || {})});
  signedOut(r);
  let d = {};
  try { d = await r.json(); } catch (e) { /* not JSON */ }
  if (!r.ok) throw new Error((d && typeof d.detail === 'string' && d.detail) || 'That did not work. Reload the page and try again.');
  return d;
}
const inSample = () => Boolean(META && META.root_source === 'sample');
const keyOf = r => r.app + '\n' + r.account;
const rowByKey = key => (ROWS || []).find(r => keyOf(r) === key) || null;
const rowFor = (app, account) => (ROWS || []).find(r => r.app === app && r.account === account) || null;

// -- words -----------------------------------------------------------------------
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
function when(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
  if (!m) return '';
  const year = +m[1], same = year === new Date().getFullYear();
  return MONTHS[+m[2] - 1] + ' ' + (+m[3]) + (same ? '' : ', ' + year);
}
function many(n, one, more) { return n + ' ' + (n === 1 ? one : (more || one + 's')); }
function noun(r) { return r && r.kind === 'RECEIPT' ? 'receipt' : 'document'; }
// A provider's name as an owner, Lowe's for Lowe's, never Lowe's's, as the
// core says it (paperpull_core.listing).
function whose(name) { return /'s$/.test(name) ? name : name + "'s"; }
const CADENCE = {'weekly': 'every week', '2x month': 'twice a month', 'monthly': 'every month',
                 'quarterly': 'every three months', '2x year': 'twice a year', 'yearly': 'once a year'};
function whoOf(r) { return r.owner || (r.account !== 'primary' ? r.account : ''); }
// Under an account's name, whose it is, the store of a provider with a
// store per country (amazon.de), and what it gets.
function whoStoreOf(r) { return [whoOf(r), r.store].filter(Boolean); }
function subOf(r) {
  return whoStoreOf(r).concat(r.gets || (r.kind === 'RECEIPT' ? 'Receipts' : 'Statements')).filter(Boolean).join(' · ');
}
// Each provider's symbol is its kind's, from its group in providers.json, so
// the symbol says something true about the row. A provider with no card has
// a plain document.
const GLYPHS = {
  banks: '<path d="M3 10h18M12 3l9 5H3z"/><path d="M5.5 10v8M10 10v8M14 10v8M18.5 10v8M3 21h18"/>',
  shopping: '<path d="M5 8h14l-1.2 12H6.2z"/><path d="M9 8V6.5a3 3 0 0 1 6 0V8"/>',
  bills: '<path d="M13 2.5L4.5 13.5H11l-1 8 8.5-11H12z"/>',
  pay: '<rect x="3" y="6" width="18" height="12" rx="2"/><circle cx="12" cy="12" r="2.5"/><path d="M6.5 9.5h.01M17.5 14.5h.01"/>',
  investing: '<path d="M3.5 20h17"/><path d="M4.5 15.5l4.5-4.5 3.5 3 7-7.5"/><path d="M15 6.5h4.5V11"/>',
  loans: '<path d="M4 11l8-7 8 7"/><path d="M6 9.5V20h12V9.5"/><path d="M10 20v-5h4v5"/>',
  insurance: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M12 9v6M9 12h6"/>',
};
function glyph(group, big) {
  return '<span class="tile-mono' + (big ? ' lg' : '') + '" aria-hidden="true">' +
    sv(GLYPHS[group] || P.file, big ? 28 : 20, 1.7) + '</span>';
}
function mono(r, big) { return glyph(r.group, big); }
const ACTION_WORDS = {login: 'Sign in', discover: "Check what's there", pilot: 'Try the newest few',
  all: 'Get new documents', resume: 'Continue', verify: 'Check saved files', diagnose: 'Support report',
  record: 'Record steps', rename: 'Preview new names', rename_apply: 'Rename files', review_names: 'Review names'};
const ACTION_DOING = {login: 'Opening the sign-in window for %s', discover: 'Checking what %s has',
  pilot: 'Trying the newest few from %s', all: 'Getting new documents from %s', resume: 'Continuing %s',
  verify: 'Checking the files saved from %s', diagnose: 'Making a support report for %s',
  record: 'Recording your steps on %s', rename: 'Previewing new names for %s', rename_apply: 'Renaming files from %s',
  review_names: 'Renaming receipts from %s'};

// -- where an account stands, in words ---------------------------------------------
// Each state gets one chip, one sentence and one next step. Nothing here
// says an account is signed in, since nothing short of a run knows that.
const NEEDS = ['stopped', 'signin', 'attention', 'unreadable', 'overdue', 'due', 'gap'];
const FRESH = ['never', 'not_started'];
// A first shell of a provider (r.shell, from providers.json, which
// core/tests/test_signin_watch.py holds to its site's NOT_MAPPED) opens the
// site for a sign-in and downloads nothing yet. A run that downloads stops
// there at once, so its account is never carried on with Continue, never
// in a round of Get new for all (queueTargets), and stands with what is not
// started, whatever its last run left. Its step after a sign-in is Record
// steps (afterSignIn).
function groupOf(r) {
  return r.shell ? 'new' : NEEDS.includes(r.state) ? 'needs' : FRESH.includes(r.state) ? 'new' : 'ok';
}
// Whether a stopped account is carried on with Continue. Not after a Resume
// that stopped because no run read the list to its end, since only a run
// that lists carries on from that, and Continue would stop there again (#124).
function continues(r) { return r.state === 'stopped' && r.last_outcome !== 'unlisted' && !r.shell; }
function present(r) {
  const n = noun(r), latest = when(r.newest);
  // When the last run ended, from the panel's own log first, then the time
  // the app last wrote its run summary, which a run from a terminal leaves
  // too. "Checked" is only when the provider's whole list was last read,
  // which a Continue with nothing left to take never does (#148).
  const lastAt = r.last_run && r.last_run.ended ? when(r.last_run.ended) : when(r.ran);
  const checkedAt = when(r.checked);
  const every = CADENCE[r.cadence] || '';
  const usual = (age, cls, chip) => ({
    chip: {cls, text: chip},
    say: 'Newest ' + n + ' is ' + latest + ', ' + many(age, 'day') + ' ago.' +
      (every ? ' ' + r.provider + ' usually sends one ' + every + '.' : ''),
    act: {label: 'Get new', run: 'all', primary: true}});
  if (!r.runnable) return {chip: {cls: 'bad', text: "Can't run"}, say: 'PaperPull does not recognize this folder. Open it to see what to do.', act: {label: 'Open', nav: true}};
  if (r.needs_setup) return {chip: {cls: 'bad', text: 'Needs setup'}, say: 'Run setup-all (setup-all.command on a Mac, setup-all.bat on Windows) in the PaperPull folder, then reload this page.', act: {label: 'Open', nav: true}};
  if (r.shell) return {chip: {cls: 'plain', text: 'Not built yet'},
    say: 'PaperPull cannot get documents from ' + r.provider + ' yet. Sign in, then record your steps to one ' +
      'document, so it can be built.',
    act: {label: 'Sign in', run: 'login', primary: true}};
  if (r.marked_done) return {chip: {cls: 'ok', text: 'Marked done'},
    say: 'Marked done on ' + when(r.marked_done) + '. That ends with its next run, or within two weeks.',
    act: {label: 'Get new', run: 'all'}};
  if (r.checked_quiet && r.state === 'current') return {chip: {cls: 'ok', text: 'Up to date'},
    say: 'Checked ' + when(r.checked_quiet) + ', nothing new yet.' + (latest ? ' Newest ' + n + ' is ' + latest + '.' : ''),
    act: {label: 'Get new', run: 'all'}};
  switch (r.state) {
    case 'stopped': {
      const again = Boolean(r.last_run && r.last_run.redownload);
      const why = {closed: 'was stopped partway, by Stop or by closing its tab', interrupted: 'was interrupted',
                   failed: 'ended with a problem'}[r.last_outcome] || 'stopped before it finished';
      // Restore is a desktop dialog. Where it is not offered, a stopped
      // restore's row opens the account instead of a button that does nothing.
      const restore = SERVER || inSample() ? {label: 'Open', nav: true}
        : {label: 'Restore the rest', dialog: 'restore', primary: true};
      if (!continues(r)) return {chip: {cls: 'info', text: 'Stopped partway'},
        say: 'The last run' + (lastAt ? ' on ' + lastAt : '') + ' stopped before it read all of ' + whose(r.provider) + ' list. ' +
          'Get new reads the list again. Nothing was lost.',
        act: {label: 'Get new', run: 'all', primary: true}};
      return {chip: {cls: 'info', text: 'Stopped partway'},
        say: (again ? 'The restore' : 'The last run') + (lastAt ? ' on ' + lastAt : '') + ' ' + why + '. Nothing was lost.',
        act: again ? restore : {label: 'Continue', run: 'resume', primary: true}};
    }
    case 'nostatus':
      return {chip: {cls: 'plain', text: 'Status not read'},
        say: 'PaperPull could not tell how current this account is. Getting new is still safe.',
        act: {label: 'Get new', run: 'all'}};
    case 'attention': {
      const res = (r.last_run && r.last_run.result) || {};
      const bits = [];
      const named = Math.min(res.name_review || 0, res.manual_review || 0);
      const aside = (res.manual_review || 0) - named;
      if (named) bits.push(many(named, n) + ' saved under a name to review');
      if (aside) bits.push(many(aside, n) + ' set aside for you to check');
      if (res.wrong_document) bits.push(res.wrong_document + ' refused as the wrong document');
      if (res.alike) bits.push(many(res.alike, n) + ' left unsaved, sharing a type and date');
      if (res.failed) bits.push(res.failed + ' failed');
      if (res.validation_failures) bits.push(many(res.validation_failures, 'PDF') + ' that failed the check');
      if (res.rows_waiting) bits.push(many(res.rows_waiting, 'row') + ' waiting to go into a spreadsheet PaperPull could not write');
      return {chip: {cls: 'due', text: 'Needs a look'},
        say: 'The last run' + (lastAt ? ' on ' + lastAt : '') + ' left ' + (bits.join(', ') || 'something to check') + '.',
        act: {label: 'See what to check', nav: true}};
    }
    case 'unreadable':
      return {chip: {cls: 'bad', text: "Can't read its history"},
        say: 'Its download history could not be read, so nothing new is listed. Put back the newest copy of progress.json ' +
          'from its Backups folder, or report a problem.',
        act: {label: 'Open', nav: true}};
    case 'overdue': return usual(r.age_days, 'due', 'Overdue');
    case 'due': return usual(r.age_days, 'due', 'New one likely');
    case 'gap': {
      const g = r.gaps[0] || {};
      const more = r.gaps.length > 1 ? ' ' + many(r.gaps.length - 1, 'more gap') + ' on its page.' : '';
      return {chip: {cls: 'gap', text: 'Possible gap'},
        say: many(g.missing || 1, n) + ' look missing between ' + when(g.after) + ' and ' + when(g.before) + '.' + more,
        act: {label: 'Look for them', run: 'all', scope: {year: '', start: String(g.after || '').slice(0, 10),
              end: String(g.before || '').slice(0, 10)}}};
    }
    case 'never':
      return {chip: {cls: 'plain', text: 'Nothing saved yet'},
        say: 'PaperPull has listed what ' + r.provider + ' offers and saved none of it yet.',
        act: {label: 'Get new', run: 'all', primary: true}};
    case 'not_started':
      return {chip: {cls: 'plain', text: 'Not started'},
        say: 'Sign in once and PaperPull saves every ' + n + ' ' + r.provider + ' keeps online.',
        act: {label: 'Sign in', run: 'login', primary: true}};
    case 'signin':
      return {chip: {cls: 'info', text: 'Sign in first'},
        say: 'The last run' + (lastAt ? ' on ' + lastAt : '') + ' found no signed-in ' + r.provider +
          ' window, so nothing was downloaded. Sign in, then get new.',
        act: {label: 'Sign in', run: 'login', primary: true}};
    case 'unknown':
      return {chip: {cls: 'plain', text: 'No schedule yet'},
        say: many(r.documents, n) + (latest ? ', newest ' + latest : '') + '. Too few to know how often ' + r.provider + ' sends one.',
        act: {label: 'Get new', run: 'all'}};
    case 'ongoing':
      return {chip: {cls: 'ok', text: checkedAt ? 'Checked ' + checkedAt : 'Ready'},
        say: many(r.documents, n) + (latest ? ' · newest ' + latest : ''),
        act: {label: 'Get new', run: 'all'}};
    default:
      return {chip: {cls: 'ok', text: 'Up to date'},
        say: many(r.documents, n) + (latest ? ' · newest ' + latest : '') + (checkedAt ? ' · checked ' + checkedAt : ''),
        act: {label: 'Get new', run: 'all'}};
  }
}
function ours(r) { return RUN.state === 'running' && RUN.app === r.app && RUN.account === r.account; }

// -- the views ---------------------------------------------------------------------
const VIEWS = ['welcome', 'home', 'account', 'run', 'sheets', 'names', 'settings'];
function parseRoute() {
  const h = decodeURIComponent((location.hash || '').replace(/^#\/?/, ''));
  const parts = h.split('/');
  if (parts[0] === 'a' && parts.length >= 3) return {view: 'account', app: parts[1], account: parts.slice(2).join('/')};
  if (VIEWS.includes(parts[0])) return {view: parts[0]};
  if (parts[0] === 'add') return {view: 'welcome', add: true};
  return {view: 'home'};
}
// A provider folder's name on the page. /api/apps has it, since the rows are
// not read yet when the Updated notice is said.
function providerName(folder) { return (META.provider_names || {})[folder] || folder; }
function accountHash(r) { return '#/a/' + encodeURIComponent(r.app) + '/' + encodeURIComponent(r.account); }
function route() {
  if (!META) return;
  closeMenus();
  const want = parseRoute();
  // A fresh checkout's providers are templates, not accounts of anybody's.
  const empty = !Object.keys(META.apps).length || Boolean(META.fresh_checkout);
  if (empty && !['welcome', 'settings'].includes(want.view)) { want.view = 'welcome'; want.add = false; }
  Object.assign(ROUTE, {view: want.view, app: want.app || '', account: want.account || ''});
  const changed = VIEW !== want.view;
  VIEW = want.view;
  for (const v of VIEWS) $('view-' + v).hidden = v !== VIEW;
  for (const a of document.querySelectorAll('[data-nav]')) {
    const on = a.dataset.nav === (VIEW === 'account' || VIEW === 'run' ? 'home' : VIEW);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
  $('mainnav').hidden = empty;
  if (VIEW === 'welcome') openWelcome(want.add && !empty);
  else if (VIEW === 'home') renderHome();
  else if (VIEW === 'account') renderAccount();
  else if (VIEW === 'run') renderRun();
  else if (VIEW === 'sheets') openSheets();
  else if (VIEW === 'names') openNames();
  else if (VIEW === 'settings') renderSettings();
  // Moving on is having seen how the run ended, and the Run page says the
  // rest, so neither the tab's title nor the link to that page stays.
  tabEnd = '';
  if ((changed && NOTICE_ON_THIS_PAGE) || (VIEW === 'run' && !$('noticelink').hidden)) notice('', '');
  renderRunbar();
  if (changed) {
    const h = document.querySelector('#view-' + VIEW + ' h1');
    if (h) { h.setAttribute('tabindex', '-1'); h.focus({preventScroll: true}); }
    window.scrollTo(0, 0);
  }
}
window.addEventListener('hashchange', route);
// Another tab chose other dates, so the notices on the accounts list follow
// them. The account page is left alone, since its Get new sends the dates
// shown there, and its notice follows those. No run is touched.
window.addEventListener('storage', e => {
  if (e.key !== 'scope' && e.key !== null) return;
  SCOPE_KEPT = null;
  if (VIEW === 'home') refreshOlderNotices();
});
function renderAll() {
  if (VIEW === 'home') renderHome();
  else if (VIEW === 'account') renderAccount();
  else if (VIEW === 'run') renderRun();
  renderRunbar();
}

// link, the words of a link to the Run page, for a run that ended elsewhere.
function notice(text, tone, link, onThisPage = false) {
  NOTICE_ON_THIS_PAGE = onThisPage;
  $('noticetext').textContent = text;
  $('noticelink').textContent = link || '';
  $('noticelink').hidden = !link;
  $('notice').className = 'notice' + (tone ? ' ' + tone : '');
  $('notice').hidden = !text;
}

async function load() {
  if (!META) {
    $('view-home').hidden = false;
    $('h-body').innerHTML = '<p class="muted" role="status">Reading your accounts…</p>';
  }
  try { META = await getJSON('/api/apps'); }
  catch (e) { notice('PaperPull is not answering (' + e.message + '). Check that it is still running, then reload this page.', 'warn'); return; }
  termsStand();
  $('samplebar').hidden = !inSample();
  $('serverbadge').hidden = !SERVER;
  if (SERVER && $('paperlesspill')) $('paperlesspill').hidden = !(META.server && META.server.paperless);
  // A host that cannot give Chrome its sandbox opens no sign-in window, so
  // the panel says why at the top of every page (#110).
  const sandbox = (SERVER && META.server && META.server.sandbox) || '';
  $('sandboxtext').textContent = sandbox;
  $('sandboxbar').hidden = !sandbox;
  const fresh = Object.keys(META.refreshed || {});
  if (fresh.length) {
    notice('Updated ' + fresh.map(providerName).join(', ') +
           " to this version of PaperPull. The old files are in each one's Backups folder.", '');
  }
  await loadAccounts();
  route();
}
async function loadAccounts() {
  let d;
  try { d = await getJSON('/api/accounts'); }
  catch (e) { ROWS = ROWS || []; notice('Could not read the accounts (' + e.message + '). Reload the page to try again.', 'warn'); return; }
  ROWS = d.accounts || [];
  if (PM_ROW && $('dlg-pm').open) pmNote();
  // Without the status reader no row can say how current it is, and saying
  // so beats every account looking new.
  if (d.status_available === false) {
    notice('This copy of PaperPull is missing tools/status.py, so Accounts cannot show how current each account is. ' +
           'Getting new documents still works. Download PaperPull again to repair it.', 'warn');
  }
}

// -- every account -------------------------------------------------------------------
function queueTargets() {
  // A gap a whole run could not fill is left out (r.settled, #149). Its row
  // still offers Look for them. A first shell downloads nothing, so a round
  // would only pause there (groupOf).
  return (ROWS || []).filter(r => r.runnable && !r.needs_setup && !r.running && !r.settled && !r.shell && (
    (r.state === 'stopped' && !(r.last_run && r.last_run.redownload)) ||
    ['overdue', 'due', 'gap', 'never'].includes(r.state)));
}
// Where a row stands on Accounts. A provider never run stands with what
// needs a look, never folded away under Not started, while its first run
// is going, in this tab (whose rows were read before it started) or
// another, while it cannot run until the person sets it up or fixes its
// folder, and while it shares a sign-in browser with another account, so
// its first run would read whichever account that browser is signed in to.
function homeGroup(r) {
  const g = groupOf(r);
  return g === 'new' && (r.running || ours(r) || !r.runnable || r.needs_setup || r.shared_port) ? 'needs' : g;
}
function rowHTML(r) {
  const p = present(r);
  let chip = '<span class="chip ' + p.chip.cls + '">' + esc(p.chip.text) + '</span>';
  // A row never run says what it gets in its sub line, so the sentence every
  // such row shares is left to the summary above them.
  let say = homeGroup(r) === 'new' ? '' : '<div class="say">' + esc(p.say) + '</div>';
  const port = r.shared_port ? '<div class="hint warn" style="margin-top:4px">' + esc(r.shared_port.short) + '</div>' : '';
  const older = olderYearsUnread(r) ? olderNoticeHTML() : '';
  // One filled button on the page, the summary's, so a row's own is gray.
  // The plain Get new of a row always asks for the dates the person chose.
  let act = actButton(r, p.act && Object.assign({}, p.act, {primary: false}), true);
  if (r.running || ours(r)) {
    if (ours(r)) {
      chip = '<span class="chip info">Running now</span>';
      say = '<div class="progress"><span class="bar"><span style="width:' + runPercent() + '%"></span></span>' +
        '<span class="small muted">' + esc(runStateText()) + '</span></div>';
      act = '<a class="btn btn-s" href="#/run">View</a>';
    } else {
      chip = '<span class="chip info">Running in another tab</span>';
      say = '<div class="say">' + esc(ACTION_WORDS[r.running.action] || 'A run') + ' is going in another tab or window. Look there to follow it.</div>';
      act = '';
    }
  }
  return '<div class="acct" data-key="' + esc(keyOf(r)) + '">' + mono(r) +
    '<div class="who"><a href="' + accountHash(r) + '">' + esc(r.provider) + '</a><div class="sub">' + esc(subOf(r)) + '</div></div>' +
    '<div class="what">' + chip + say + port + older + '</div>' +
    '<div class="do">' + act + '<span class="menu-wrap"><button type="button" class="ib" data-do="menu" data-key="' +
    esc(keyOf(r)) + '" aria-haspopup="menu" aria-expanded="false" aria-label="More for ' + esc(r.provider) +
    (whoOf(r) ? ', ' + esc(whoOf(r)) : '') + '">' + DOTS + '</button></span></div></div>';
}
// Whether the years before the dates the person chose are known to be
// unfinished: after a run that did not finish or did not read the list (the
// row's stored outcome, which Mark as done does not change, so not only the
// state it shows), when the listing note says the list was not read whole
// (older_unread, which a later scoped run does not clear), or with a gap the
// panel has not marked as one no run can fill (settled). Only the notice
// uses it.
function olderYearsUnfinished(r) {
  return r.older_unread === true ||
    ['closed', 'interrupted', 'failed', 'stopped', 'unlisted'].includes(r.last_outcome) ||
    r.state === 'stopped' || (!r.settled && (r.state === 'gap' || (r.gaps || []).length > 0));
}
// The line shown where older years are known to be unfinished and the person
// has chosen dates. This Get new reads only the chosen years. The line only
// says so, and never changes what a run does.
const OLDER_YEARS_SAID = 'Some years may not have been read in full. Choose All dates on the account\'s page to read them.';
function olderYearsUnread(r) {
  const s = scopeFromSaved();
  // A first shell has no date picker, so there is nothing to choose there.
  return !r.shell && Boolean(s.year || s.start || s.end) && olderYearsUnfinished(r);
}
function olderNoticeHTML() {
  return '<div class="hint" data-older="1" style="margin-top:4px">' + esc(OLDER_YEARS_SAID) + '</div>';
}
// The notices of the rows on screen, added or taken away where they stand,
// so a redraw does not take the keyboard focus or close an open menu.
function refreshOlderNotices() {
  document.querySelectorAll('#h-body .acct[data-key]').forEach(el => {
    const r = rowByKey(el.dataset.key), what = el.querySelector('.what');
    if (!r || !what) return;
    const has = what.querySelector('[data-older]'), want = olderYearsUnread(r);
    if (want && !has) what.insertAdjacentHTML('beforeend', olderNoticeHTML());
    else if (!want && has) has.remove();
  });
}
function actButton(r, act, saved) {
  if (!act) return '';
  const cls = 'btn ' + (act.primary ? 'btn-p' : 'btn-s') + ' starts';
  if (act.nav) return '<a class="btn ' + (act.primary ? 'btn-p' : 'btn-s') + '" href="' + accountHash(r) + '">' + esc(act.label) + '</a>';
  if (act.dialog) return '<button type="button" class="' + cls + '" data-do="restore" data-key="' + esc(keyOf(r)) + '">' + esc(act.label) + '</button>';
  let scope = act.scope ? ' data-start="' + esc(act.scope.start) + '" data-end="' + esc(act.scope.end) + '"' : '';
  // Only a marker. The dates are read when it is pressed (DO.run), since
  // another tab may have changed them since this page was drawn.
  if (saved && !act.scope && act.run === 'all') scope = ' data-saved="1"';
  return '<button type="button" class="' + cls + '" data-do="run" data-action="' + act.run + '" data-key="' +
    esc(keyOf(r)) + '"' + scope + '>' + esc(act.label) + '</button>';
}
function renderHome() {
  const body = $('h-body');
  $('addlink').hidden = inSample();
  if (!ROWS) { body.innerHTML = '<p class="muted">Reading your accounts…</p>'; return; }
  const n = ROWS.length;
  $('h-sub').textContent = n ? many(n, 'account') + ' · each is due when its provider usually sends a new document' : '';
  const groups = {needs: [], ok: [], new: []};
  // A provider whose first run is going now stands with what needs a look,
  // so its progress is never folded away under Not started.
  for (const r of ROWS) groups[homeGroup(r)].push(r);
  let html = '';
  const targets = queueTargets();
  if (targets.length) {
    const names = targets.map(r => r.provider + (whoOf(r) ? ' (' + whoOf(r) + ')' : ''));
    html += '<section class="card summary" aria-label="Summary">' +
      '<div class="text"><p class="big">' + esc(many(targets.length, 'account')) + ' may have something new</p>' +
      '<p class="muted">' + esc(names.slice(0, 5).join(', ') + (names.length > 5 ? ' and ' + (names.length - 5) + ' more' : '')) +
      '. Nothing is ever downloaded twice, so getting new is always safe.</p></div>' +
      (targets.length > 1 ? '<button type="button" class="btn btn-p starts" data-do="queue">Get new for all ' +
        targets.length + ', one by one</button>' :
        // A round runs each account with no dates (startQueue). This one
        // follows its row and asks for the dates the person chose.
        // Continue carries on the old list with its own dates, so it is
        // not called Get new.
        actButton(targets[0], {label: continues(targets[0]) ? 'Continue' : 'Get new',
          run: continues(targets[0]) ? 'resume' : 'all', primary: true},
          true)) +
      '</section>';
  } else if (n && !groups.needs.length && !groups.ok.length) {
    html += '<section class="card summary" aria-label="Summary">' +
      '<div class="text"><p class="big">Next, sign in to your first provider</p><p class="muted">Press Sign in beside a provider below. ' +
      'You sign in yourself, and PaperPull then saves what that provider keeps online.</p></div></section>';
  } else if (n && !groups.needs.length) {
    html += '<section class="card summary" aria-label="Summary">' +
      '<div class="text"><p class="big">Everything is up to date</p><p class="muted">Nothing is past its usual date. ' +
      'Getting new is still safe at any time.</p></div></section>';
  }
  const rows = list => '<div class="card list">' + list.map(rowHTML).join('') + '</div>';
  const section = (title, list) => list.length ? '<div class="h-sec"><h2 class="section-title">' + title + '</h2>' +
    rows(list) + '</div>' : '';
  html += section('Needs a look', groups.needs) + section('Up to date', groups.ok);
  // Once anything has run, the providers never run fold under one line, so
  // the rows that need the person come first.
  if (groups.new.length && (groups.needs.length || groups.ok.length)) {
    html += '<details class="group-more h-sec" id="h-more"' + (MORE_OPEN ? ' open' : '') + '><summary>Not started (' +
      groups.new.length + ')</summary>' + rows(groups.new) + '</details>';
  } else html += section('Not started', groups.new);
  // Where documents go, the documents folder once one is set in Settings,
  // since that is where new ones land and the PaperPull folder then holds
  // their records.
  html += '<p class="hint">' + (inSample() ? 'This is the sample archive. ' : '') +
    (META.documents_root ? 'Documents go to' : 'Saved in') + ' <span class="mono">' +
    esc(META.documents_root || META.apps_root) + '</span>' + (!SERVER && !inSample() ? ' · <a href="#/settings">Change in Settings</a>' : '') + '</p>';
  body.innerHTML = html;
  $('h-findbox').hidden = n <= FIND_AT;
  if ($('h-findbox').hidden) $('h-find').value = '';
  applyFind();
  lockStarts();
}
// A search box once the list is long. It lives outside the list, which is
// drawn again on every line of a run, so typing in it is never interrupted.
const FIND_AT = 8;
let MORE_OPEN = false;
function findQuery() { return ($('h-find').value || '').trim().toLowerCase(); }
function rowMatches(r, q) {
  return [r.provider, whoOf(r), r.gets, r.app].some(t => String(t || '').toLowerCase().includes(q));
}
function applyFind() {
  const q = findQuery();
  let hits = 0;
  for (const el of document.querySelectorAll('#h-body .acct')) {
    const r = rowByKey(el.dataset.key);
    el.hidden = Boolean(q) && !(r && rowMatches(r, q));
    if (!el.hidden) hits++;
  }
  for (const sec of document.querySelectorAll('#h-body .h-sec')) sec.hidden = !sec.querySelector('.acct:not([hidden])');
  const more = $('h-more');
  if (more) more.open = q ? true : MORE_OPEN;
  $('h-nomatch').hidden = !q || hits > 0;
}
// The person's own open or close of the folded rows is kept across redraws.
// Taken from the click on its summary, which comes before the details opens
// and, unlike the toggle event, before anything typed after it, and only
// with no search, which opens them by itself.
document.addEventListener('click', e => {
  const more = e.target.closest('#h-more > summary') && $('h-more');
  if (more && !findQuery()) MORE_OPEN = !more.open;
});
function clearFind() {
  $('h-find').value = '';
  applyFind();
  $('h-find').focus();
}

// -- one account ------------------------------------------------------------------
// What onScope last chose in this page when the browser refused to store it,
// which then wins over the older choice storage holds. It is empty whenever
// storage took the choice, and another tab's choice clears it (the storage
// listener), so that one wins once it comes.
let SCOPE_KEPT = null;
function scopeSaved() {
  let s = {};
  try { s = SCOPE_KEPT || JSON.parse(store.get('scope') || 'null') || {}; } catch (e) { s = SCOPE_KEPT || {}; }
  const by = s.by || (s.year ? 'year' : (s.start || s.end) ? 'range' : 'all');
  return {by, year: s.year || '', start: s.start || '', end: s.end || ''};
}
function scopeValues() {
  const by = (document.querySelector('input[name=dates]:checked') || {}).value || 'all';
  const year = $('year') ? $('year').value : '', start = $('start') ? $('start').value : '', end = $('end') ? $('end').value : '';
  if (by === 'year') return {year, start: '', end: ''};
  if (by === 'range') return {year: '', start, end};
  return {year: '', start: '', end: ''};
}
// The dates the person last chose, for the plain Get new on the accounts
// list, where the dates are not on screen to read. No other run takes them:
// a Continue, a recovery, a gap's run and a retry keep their own.
function scopeFromSaved() {
  const s = scopeSaved();
  if (s.by === 'year' && s.year) return {year: s.year, start: '', end: ''};
  if (s.by === 'range' && (s.start || s.end)) return {year: '', start: s.start, end: s.end};
  return {year: '', start: '', end: ''};
}
function onScope() {
  const by = (document.querySelector('input[name=dates]:checked') || {}).value || 'all';
  $('yearbox').hidden = by !== 'year';
  $('rangebox').hidden = by !== 'range';
  const s = scopeValues();
  let text;
  if (by === 'year') text = 'Only ' + s.year + '. On sites with a year picker, that is faster than every year.';
  else if (by === 'range') text = (s.start || 'the beginning') + ' to ' + (s.end || 'today') + '. On sites with a year picker, that is faster than every year.';
  else text = 'Every year. Slower on sites with a year picker, but only a run over every year lets Accounts find gaps in the whole history.';
  $('scopehint').textContent = text;
  const chosen = {by, year: $('year').value, start: $('start').value, end: $('end').value}, written = JSON.stringify(chosen);
  store.set('scope', written);
  // Kept in memory only when the write was refused, which reading it back
  // shows. Otherwise storage holds it, and another tab's later choice wins.
  SCOPE_KEPT = store.get('scope') === written ? null : chosen;
  const row = rowFor(ROUTE.app, ROUTE.account);
  if ($('olderhint')) $('olderhint').hidden = !(row && olderYearsUnread(row));
}
function yearOptions(selected) {
  const now = new Date().getFullYear();
  let html = '';
  for (let y = now; y >= now - 15; y--) html += '<option' + (String(y) === String(selected) ? ' selected' : '') + '>' + y + '</option>';
  return html;
}
function renderAccount() {
  const r = rowFor(ROUTE.app, ROUTE.account);
  const body = $('a-body');
  if (!r) {
    $('a-crumb').textContent = ROUTE.app;
    body.innerHTML = '<div class="card pad"><h1>That account is not here</h1><p class="muted" style="margin-top:6px">' +
      'It may have been removed. <a href="#/">All accounts</a></p></div>';
    return;
  }
  $('a-crumb').textContent = r.provider + (whoOf(r) ? ' · ' + whoOf(r) : '');
  const p = present(r);
  const saved = scopeSaved();
  const again = !r.shell && r.state === 'stopped' && Boolean(r.last_run && r.last_run.redownload);
  const stoppedHere = continues(r) && !again;
  let html = '<div class="head" style="align-items:center">' + mono(r, true) +
    '<div><h1 id="a-title" tabindex="-1">' + esc(r.provider) + '</h1><p>' + esc(subOf(r)) + ' · ' +
    esc(many(r.documents, noun(r))) + ' saved</p></div><div class="row-actions">' +
    (!SERVER && !inSample() ? '<button type="button" class="btn btn-s" data-do="reveal" data-key="' + esc(keyOf(r)) + '">' +
      sv(P.folder) + 'Open folder</button>' : '') +
    '<span class="menu-wrap"><button type="button" class="btn btn-s" data-do="menu" data-key="' + esc(keyOf(r)) +
    '" aria-haspopup="menu" aria-expanded="false">' + DOTS + 'More</button></span></div></div>';
  if (r.needs_setup) html += '<p class="callout warn" style="margin-bottom:20px">This provider is not set up yet. Run setup-all (setup-all.command on a Mac, setup-all.bat on Windows) in the PaperPull folder, then reload this page.</p>';
  if (!r.runnable) html += '<p class="callout warn" style="margin-bottom:20px">PaperPull does not recognize this folder, so it cannot run it. Its folder should hold exactly one provider script, named as PaperPull\'s own are. Remove any extra script, or add the provider again with Add a provider.</p>';
  // Another account beside this one names its debugging port (#90). Said, never refused.
  if (r.shared_port) html += '<p class="callout warn" style="margin-bottom:20px">' + esc(r.shared_port.say) + '</p>';
  const band = {stopped: 'info', attention: 'attention', unreadable: 'bad', overdue: 'due', due: 'due', gap: 'gap', current: 'ok'}[r.state] || '';
  const whileSo = r.shell ? 'while you record your steps' : 'while documents download';
  const loginSay = SERVER
    ? 'Opens ' + whose(r.provider) + " sign-in page in the sign-in window, docked beside this page. You type your password there and PaperPull never sees it. Leave it signed in " + whileSo + '.'
    : 'Opens ' + r.provider + ' in its own browser window. You type your password there and PaperPull never sees it. Leave the window open ' + whileSo + '.';
  // Until it has run, or after a run that found nobody signed in, signing
  // in is the step to take, so it carries the weight and Get new does not.
  const signFirst = ['not_started', 'signin'].includes(r.state);
  // A first shell downloads nothing yet, so its second step is a recording of
  // one trip to a document, which Get help holds, and it has no dates to pick.
  const second = r.shell
    ? '<div class="step"><div class="stepnum' + (signFirst ? '' : ' on') + '">2</div><div class="body"><h3>Record steps</h3><p>' +
      'PaperPull cannot get documents from ' + esc(r.provider) + ' yet. Once you are signed in, Record steps watches while ' +
      'you click your way to one document and saves what you clicked, never what you type, for a problem report that helps ' +
      'build it.</p><div class="row-actions" style="margin-top:18px"><button type="button" class="btn ' + (signFirst ? 'btn-s' : 'btn-p') +
      ' starts" data-do="record" data-key="' + esc(keyOf(r)) + '">Record steps</button></div></div></div>'
    : '<div class="step"><div class="stepnum' + (signFirst ? '' : ' on') + '">2</div><div class="body"><h3>Get new documents</h3><p>Saves every ' + noun(r) +
    ' you do not have yet. Nothing downloads twice, even PDFs you deleted after moving them elsewhere.' +
    (!SERVER ? ' To get those back, use Restore deleted files under More.' : '') + '</p>' +
    '<fieldset><legend>Which dates</legend><div class="seg">' +
    '<label><input type="radio" name="dates" value="all"' + (saved.by === 'all' ? ' checked' : '') + '>All dates</label>' +
    '<label><input type="radio" name="dates" value="year"' + (saved.by === 'year' ? ' checked' : '') + '>One year</label>' +
    '<label><input type="radio" name="dates" value="range"' + (saved.by === 'range' ? ' checked' : '') + '>Between two dates</label></div>' +
    '<div class="dates"><label class="field" id="yearbox">Year<select id="year">' + yearOptions(saved.year) + '</select></label>' +
    '<span id="rangebox" class="dates" style="margin:0"><label class="field">From<input type="date" id="start" value="' + esc(saved.start) + '"></label>' +
    '<label class="field">To<input type="date" id="end" value="' + esc(saved.end) + '"></label></span></div>' +
    '<p class="hint" id="scopehint" style="margin-top:8px"></p>' +
    '<p class="hint" id="olderhint" style="margin-top:4px" hidden>' + esc(OLDER_YEARS_SAID) + '</p></fieldset>' +
    '<div class="row-actions" style="margin-top:18px"><button type="button" class="btn ' + (signFirst ? 'btn-s' : 'btn-p') + ' btn-lg starts" data-do="run" data-action="all" data-key="' +
    esc(keyOf(r)) + '">' + sv(P.download, 18, 2.2) + 'Get new documents</button>' +
    '<button type="button" class="link starts" data-do="run" data-action="pilot" data-key="' + esc(keyOf(r)) + '">Try the newest few first</button>' +
    '<span class="sep-dot" aria-hidden="true">·</span>' +
    '<button type="button" class="link starts" data-do="run" data-action="discover" data-key="' + esc(keyOf(r)) + '">Check what\'s there</button></div>' +
    '</div></div>';
  html += '<div class="cols"><div class="main-col"><section class="card" aria-labelledby="getdocs">' +
    '<div class="band ' + band + '"><span class="chip ' + p.chip.cls + '">' + esc(p.chip.text) + '</span><span class="say">' +
    esc(p.say) + '</span>' + (stoppedHere ? '<button type="button" class="btn btn-p starts" data-do="run" data-action="resume" data-key="' +
    esc(keyOf(r)) + '">' + PLAY + 'Continue where it stopped</button>' : '') +
    (again && !SERVER && !inSample() ? '<button type="button" class="btn btn-p starts" data-do="restore" data-key="' + esc(keyOf(r)) + '">Restore the rest</button>' : '') +
    '</div>' + toCheckList(r) + gapList(r) +
    '<div class="steps"><h2 id="getdocs" style="margin-bottom:18px">Get your documents</h2>' +
    '<div class="step"><div class="stepnum' + (signFirst ? ' on' : '') + '">1</div><div class="body"><h3>Sign in to ' + esc(r.provider) + '</h3><p id="steplogin">' +
    esc(loginSay) + '</p><button type="button" class="btn ' + (signFirst ? 'btn-p' : 'btn-s') + ' starts" data-do="run" data-action="login" data-key="' +
    esc(keyOf(r)) + '">' + sv(P.lock) + 'Open sign-in window</button></div></div>' +
    second + '</div></section></div>';
  html += '<aside class="side-col"><section class="card pad" aria-labelledby="latest"><h2 id="latest" class="section-title">Newest documents</h2>' +
    (r.latest.length ? '<ul class="files">' + r.latest.map(f => '<li>' + sv(P.file, 16) + '<span class="nm" title="' + esc(f.name) + '">' +
      esc(f.name) + '</span></li>').join('') + '</ul>' : '<p class="hint">Nothing saved yet.</p>') +
    (!SERVER && !inSample() && r.latest.length ? '<p style="margin-top:8px"><button type="button" class="link" data-do="reveal" data-key="' +
      esc(keyOf(r)) + '">See all ' + esc(many(r.documents, noun(r))) + ' in the folder</button></p>' : '') + '</section>' +
    '<section class="card pad" aria-labelledby="recent"><h2 id="recent" class="section-title">Recent runs</h2>' +
    (r.runs.length ? '<ul class="runs">' + r.runs.map(runLine).join('') + '</ul>' :
      '<p class="hint">No runs yet. Runs you start here are listed.</p>') + '</section></aside></div>';
  $('a-body').innerHTML = html;
  if (!r.shell) {
    for (const el of document.querySelectorAll('input[name=dates]')) el.addEventListener('change', onScope);
    for (const id of ['year', 'start', 'end']) $(id).addEventListener('change', onScope);
    onScope();
  }
  lockStarts();
}
// What the last run set aside, each with its file when there is one and a
// way to say it has been looked at, which clears Needs a look once all are.
function toCheckList(r) {
  const items = r.to_check || [];
  if (!items.length) return '';
  const left = items.filter(i => !i.checked).length;
  const key = esc(keyOf(r)), canChange = !inSample();
  const line = i => {
    const id = ' data-key="' + key + '" data-id="' + esc(i.id) + '"';
    const why = i.file ? i.why : i.saved ? "Its file is not in this account's own folder now, so it does not open from here."
      : 'PaperPull could not save this one, so there is no file to open. Get new documents can try it again.';
    return '<li' + (i.checked ? ' class="checked"' : '') + '><span style="flex:1"><b>' + esc(i.label) + '</b>' +
      (i.date ? ' · ' + esc(when(i.date)) : '') + '<span class="hint" style="display:block">' + esc(why) + '</span></span>' +
      (i.file && !SERVER && canChange ? '<button type="button" class="btn btn-s" data-do="check-open"' + id + '>' + sv(P.file, 16) + 'Open</button>' : '') +
      (canChange ? '<button type="button" class="link" data-do="check-done" data-checked="' + (i.checked ? '' : '1') + '"' + id + '>' +
        (i.checked ? 'Undo' : 'Done') + '</button>' : '') + '</li>';
  };
  return '<div style="padding:16px 24px 0"><p class="small" style="font-weight:700;margin-bottom:6px">' +
    (left ? esc(many(left, 'document')) + ' to check' : 'All checked') + '</p><ul class="runs tocheck">' + items.map(line).join('') + '</ul></div>';
}
function gapList(r) {
  // Shown whenever there are any, since an account that is also past its
  // usual date can be missing periods in the middle too. A gap the person
  // said cannot be filled counts for nothing and is listed apart, so it can
  // be taken back (#283). Each series is accepted on its own, since a window
  // several series share is what a run that failed part way looks like.
  const accepted = r.accepted_gaps || [];
  if (!r.gaps.length && !accepted.length) return '';
  const key = esc(keyOf(r)), canChange = !inSample();
  const dates = g => esc(when(g.after)) + ' to ' + esc(when(g.before)) + ' · ' + esc(String(g.missing)) + ' missing';
  const what = g => dates(g) + (g.labels && g.labels[0] ? ' · ' + esc(g.count > 1 ? g.count + ' kinds, including ' + g.labels[0] : g.labels[0]) : '');
  const series = g => g.series || [];
  const button = (doIt, i, s, label) => '<button type="button" class="link" data-do="' + doIt + '" data-key="' + key +
    '" data-i="' + i + '" data-s="' + s + '">' + label + '</button>';
  // One line per series of a window that has several, each with its own button.
  const perSeries = (g, i, doIt, label) => series(g).length > 1 && canChange
    ? '<ul class="runs tocheck" style="margin:4px 0 0 16px">' + series(g).map((x, s) => '<li><span style="flex:1">' +
      esc(x.label || 'Documents') + '</span>' + button(doIt, i, s, label) + '</li>').join('') + '</ul>' : '';
  let html = '';
  if (r.gaps.length) {
    html += '<div style="padding:16px 24px 0"><p class="small" style="font-weight:700;margin-bottom:6px">Possible gaps</p>' +
      '<p class="hint" style="margin-bottom:8px">A run that looks current can still be missing periods in the middle. ' +
      'If you know the provider does not offer what is missing, Accept stops PaperPull warning about it.</p><ul class="runs tocheck">' +
      r.gaps.map((g, i) => '<li style="flex-wrap:wrap"><span style="flex:1">' + what(g) +
        '</span><button type="button" class="link starts" data-do="run" data-action="all" data-key="' + key +
        '" data-start="' + esc(String(g.after).slice(0, 10)) + '" data-end="' + esc(String(g.before).slice(0, 10)) + '">Look for them</button>' +
        (canChange && series(g).length === 1 ? button('gap-accept', i, 0, 'Accept') : '') +
        (perSeries(g, i, 'gap-accept', 'Accept') ? '<div style="flex-basis:100%">' + perSeries(g, i, 'gap-accept', 'Accept') + '</div>' : '') +
        '</li>').join('') +
      '</ul></div>';
  }
  if (accepted.length) {
    html += '<div style="padding:16px 24px 0"><p class="small" style="font-weight:700;margin-bottom:6px">Accepted gaps</p>' +
      '<p class="hint" style="margin-bottom:8px">You said these cannot be filled, so PaperPull does not warn about them.</p>' +
      '<ul class="runs tocheck">' + accepted.map((g, i) => '<li class="checked" style="flex-wrap:wrap"><span style="flex:1"><span class="hint">' +
        what(g) + '</span></span>' + (canChange && series(g).length === 1 ? button('gap-undo', i, 0, 'Undo') : '') +
        (perSeries(g, i, 'gap-undo', 'Undo') ? '<div style="flex-basis:100%">' + perSeries(g, i, 'gap-undo', 'Undo') + '</div>' : '') +
        '</li>').join('') + '</ul></div>';
  }
  return html;
}
// Accepting a gap asks first, since it quiets a warning (#283), and names
// the one series it quiets. Undo does not ask.
let GAP_KEYS = [];
function openGap(r, g, x) {
  DLG_ROW = r;
  GAP_KEYS = [x.key];
  $('gp-lead').textContent = r.provider + (x.label ? ', ' + x.label : '') + ', ' + when(g.after) + ' to ' + when(g.before) + ', ' +
    many(g.missing || 1, noun(r)) + ' missing.';
  $('gp-err').hidden = true;
  $('dlg-gap').showModal();
}
async function gpGo() {
  const r = DLG_ROW;
  try { await postJSON('/api/account/gap', {app: r.app, account: r.account, keys: GAP_KEYS, accepted: true}); }
  catch (e) { $('gp-err').textContent = e.message; $('gp-err').hidden = false; return; }
  $('dlg-gap').close();
  await loadAccounts();
  renderAll();
}
function runLine(e) {
  const res = e.result || {};
  let said;
  if (e.closed) said = 'stopped when its page closed';
  else if (e.exit_code === 130) said = 'interrupted';
  else if (ENDED_WITH[String(e.exit_code)]) said = ENDED_WITH[String(e.exit_code)];
  else if (e.exit_code && e.exit_code !== 0) said = 'ended with a problem';
  else if (res.stopped) said = 'stopped partway';
  else if (savedCount(res, e.saved)) said = many(savedCount(res, e.saved), 'new document');
  else said = ['pilot', 'all', 'resume'].includes(e.action) ? 'nothing new' : 'done';
  return '<li><span class="when">' + esc(when(e.ended || e.started)) + '</span><span>' + esc(ACTION_WORDS[e.action] || e.action) +
    (e.redownload ? ' (restore)' : '') + ', ' + esc(said) + '</span></li>';
}

// -- the More menu ------------------------------------------------------------------
function closeMenus() {
  for (const m of document.querySelectorAll('.menu')) m.remove();
  for (const b of document.querySelectorAll('[aria-expanded="true"][data-do="menu"]')) b.setAttribute('aria-expanded', 'false');
}
function menuItem(doIt, key, ico, title, line, disabled) {
  return '<button type="button" role="menuitem" class="mi' + (doIt === 'run' || doIt === 'support' ||
    doIt === 'rename' || doIt === 'review' || doIt === 'restore' ? ' starts' : '') + '" data-do="' + doIt + '" data-key="' + esc(key) + '"' +
    (disabled ? ' disabled' : '') + (doIt === 'run' ? ' data-action="verify"' : '') + '>' + sv(ico, 20) +
    '<span><b>' + esc(title) + '</b><span>' + esc(line) + '</span></span></button>';
}
// A menu taller than the room beside its button scrolls inside itself, opening upward when there is
// more room above, so no action is ever off the screen. A phone's menu is fixed and sized by the CSS.
function fitMenu(btn) {
  const m = btn.parentNode.querySelector('.menu');
  if (!m || getComputedStyle(m).position === 'fixed') return;
  const b = btn.getBoundingClientRect();
  const below = Math.max(0, window.innerHeight - b.bottom - 12), above = Math.max(0, b.top - 12);
  m.style.overflowY = 'auto';
  // Whichever side has more room, never taller than that room.
  if (m.scrollHeight > below && above > below) {
    m.style.top = 'auto'; m.style.bottom = 'calc(100% + 4px)'; m.style.maxHeight = above + 'px';
  } else {
    m.style.maxHeight = below + 'px';
  }
}
function openMenu(btn) {
  const open = btn.getAttribute('aria-expanded') === 'true';
  closeMenus();
  if (open) return;
  const r = rowByKey(btn.dataset.key);
  if (!r) return;
  const k = keyOf(r), sample = inSample();
  let html = '<div class="menu" role="menu" aria-label="More for ' + esc(r.provider) + '">';
  if (VIEW !== 'account') html += menuItem('nav', k, P.chevron, 'Open ' + r.provider, 'Sign in, choose dates and see recent runs');
  if (!SERVER) html += menuItem('restore', k, P.restore, 'Restore deleted files', 'Download again the PDFs you deleted, for the dates you choose', sample);
  html += menuItem('rename', k, P.pencil, 'Rename existing files', 'Match them to your File names setting, with a preview first');
  // Only a receipt provider has Review Names (META.apps[app].reviews_names).
  if (META.apps[r.app] && META.apps[r.app].reviews_names) {
    html += menuItem('review', k, P.tag, 'Review names', 'Give a better name to receipts PaperPull was unsure of', sample);
  }
  html += menuItem('run', k, P.shield, 'Check saved files', 'Checks every PDF already saved. Downloads nothing');
  if (!SERVER && !sample) html += menuItem('reveal', k, P.folder, 'Open folder', 'Where ' + whose(r.provider) + ' files are saved');
  html += '<div class="rule" role="separator"></div>' +
    menuItem('support', k, P.report, 'Get help', 'Makes a file with no account details, to send with a problem report');
  if (!sample) {
    html += '<div class="rule" role="separator"></div>' +
      menuItem('mark-done', k, P.check, r.marked_done ? 'Undo marked done' : 'Mark as done',
        r.marked_done ? 'Put this account back on the list' : 'Take this account off the list for now') +
      menuItem('owner', k, P.pencil, 'Name on the account', 'Change the name PaperPull uses for this account') +
      (!SERVER ? menuItem('browser', k, P.lock, 'Sign-in browser', 'Choose the browser its sign-in window opens') : '') +
      (!SERVER ? menuItem('password-manager', k, P.lock, 'Set up a password manager', 'Steps and risks for using one here') : '') +
      menuItem('person', k, P.person, 'Add another person', 'Their own sign-in window, folder and download history') +
      menuItem('remove', k, P.box, 'Remove from PaperPull', 'Moves its folder to Removed. Nothing is deleted');
  }
  html += '</div>';
  btn.insertAdjacentHTML('afterend', html);
  fitMenu(btn);
  btn.setAttribute('aria-expanded', 'true');
  lockStarts();
  const first = btn.parentNode.querySelector('.mi:not(:disabled)');
  if (first) first.focus();
}
document.addEventListener('click', e => {
  if (!e.target.closest('.menu-wrap')) closeMenus();
  if (!e.target.closest('.parts')) closePicklist();
});
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  const opener = document.querySelector('[data-do="menu"][aria-expanded="true"]');
  closeMenus();
  closePicklist();
  if (opener) opener.focus();
});

// -- runs -------------------------------------------------------------------------
const RUN = {state: 'idle'};
let es = null;
// recordingRun is the id the panel gave this recording, which its Stop sends
// back so it can never end a later one. A Stop pressed before the id has
// come is held while the page waits for it.
let recordingApp = null, recordingAccount = 'primary', recordingRun = null, stopHeld = false;
let recordingStop = null, recordingStopFailed = false;
let failureApp = null, failureAccount = 'primary';
const RUN_ACTIONS_WITH_DATES = ['pilot', 'all', 'resume', 'discover'];
// Said when a run that downloads again ends before it is through. Continue
// never downloads again, so it would skip the rest and call the run done,
// and the same range again would fetch again what this run restored.
const AGAIN_LEFT = 'Continue does not restore. Restore again with only the dates this run did not reach, ' +
  'since the same dates would download again what it already restored';
// Only a year, or both ends of a range. One date alone is open at the
// other end, and From 1990 or To today is a whole history.
function againScoped(s) { return Boolean(s.year || (s.start && s.end)); }

function lockStarts() {
  const busy = RUN.state === 'running';
  for (const b of document.querySelectorAll('.starts')) {
    if (busy) { if (!b.disabled) { b.disabled = true; b.dataset.runlock = '1'; } }
    else if (b.dataset.runlock) { b.disabled = false; delete b.dataset.runlock; }
  }
}
// A run that downloads again is asked for in a POST body, so the choice
// and the agreement arrive as true and false, never as text in an address.
// EventSource can only GET, so this reads the same stream with fetch and
// hands its events to the same handlers.
function postRun(body, url) {
  const stop = new AbortController(), on = {};
  const src = { onmessage: null, onerror: null, refused: '',
                addEventListener(name, fn) { on[name] = fn; }, close() { stop.abort(); } };
  const lost = () => { if (!stop.signal.aborted && src.onerror) src.onerror(); };
  (async () => {
    let r;
    try {
      r = await fetch(url || '/api/run', { method: 'POST', signal: stop.signal,
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    } catch (e) { lost(); return; }
    if (!r.ok) {
      try { const d = await r.json(); if (typeof d.detail === 'string') src.refused = d.detail; } catch (e) { /* not JSON */ }
      src.refused = src.refused || 'PaperPull did not start this run and gave no reason. Reload the page and try again.';
      lost(); return;
    }
    const reader = r.body.getReader(), text = new TextDecoder();
    let buf = '', ended = false;
    try {
      for (;;) {
        const part = await reader.read();
        if (part.done) break;
        buf += text.decode(part.value, { stream: true });
        let cut;
        while ((cut = buf.indexOf('\n\n')) >= 0) {
          const block = buf.slice(0, cut);
          buf = buf.slice(cut + 2);
          let name = 'message';
          const data = [];
          for (const line of block.split('\n')) {
            if (line.startsWith('event:')) name = line.slice(6).trim();
            else if (line.startsWith('data:')) data.push(line.slice(line.startsWith('data: ') ? 6 : 5));
          }
          if (name === 'done') ended = true;
          const e = { data: data.join('\n') };
          if (name === 'message') { if (src.onmessage) src.onmessage(e); }
          else if (on[name]) on[name](e);
        }
      }
    } catch (e) { lost(); return; }
    if (!ended) lost();
  })();
  return src;
}
// opts: scope to use instead of the page's dates, redownload for Restore,
// stay to keep the person where they are, sink, an element its output also
// goes to, onDone, told the exit code, queue, for a run of a round, and
// then, for a sign-in, the run its page offers next.
async function checkUbuntuChrome(resume, button) {
  const dialog = $('dlg-ubuntu-chrome');
  try {
    const chrome = await getJSON('/api/ubuntu/chrome');
    if (chrome.installed) {
      if (dialog.open) dialog.close();
      if (resume) resume();
      else notice('Google Chrome is ready. Press ' + dialog.dataset.signinButton + ' to continue.', 'ok');
      return;
    }
    $('chrome-help').textContent = chrome.help;
    if (resume) dialog.dataset.signinButton = button;
    if (!dialog.open) dialog.showModal();
  } catch (e) { notice(e.message, 'warn'); }
}
async function ubuntuQuit() {
  try {
    await postJSON('/api/ubuntu/quit', {});
    const terms = $('dlg-terms');
    if (terms.open) {
      terms.querySelectorAll('button').forEach(button => { button.disabled = true; });
      $('tm-say').textContent = 'PaperPull has quit. You can close this tab.';
      $('tm-say').hidden = false;
    } else notice('PaperPull has quit. You can close this tab.', 'ok');
  } catch (e) { notice(e.message, 'warn'); }
}
function watchUbuntuInstall() {
  const stream = new EventSource('/api/ubuntu/install');
  stream.onmessage = e => {
    stream.close();
    // Keep the run's stream and page elements alive until the run finishes.
    TERMS_OK = true;
    document.body.classList.add('ubuntu-install-ended');
    for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close();
    const page = $('ubuntu-install-ended');
    page.textContent = e.data;
    page.hidden = false;
    document.title = 'PaperPull';
    page.focus();
  };
  stream.onerror = () => stream.close();
}
function startRun(r, action, opts) {
  opts = opts || {};
  if (RUN.state === 'running') {
    notice('Wait for the run on ' + RUN.provider + ' to finish first.', 'warn');
    return false;
  }
  if (UBUNTU && action === 'login' && !opts.chromeChecked) {
    checkUbuntuChrome(() => startRun(r, action, {...opts, chromeChecked: true}), opts.signinButton);
    return false;
  }
  const app = r.app, account = r.account;
  const s = opts.scope || (RUN_ACTIONS_WITH_DATES.includes(action) && VIEW === 'account' ? scopeValues()
                           : {year: '', start: '', end: ''});
  if (!s.year && s.start && s.end && s.start > s.end) { notice('The From date is after the To date.', 'warn'); return false; }
  const again = opts.redownload === true;
  if (again && (SERVER || !againScoped(s) || !(META.redownload_actions || []).includes(action))) return false;
  // Any run that starts ends a wait for a sign-in, Get new pressed by hand
  // above all. One account at a time, and this is the one now.
  endSignInWait();
  Object.assign(RUN, {state: 'running', app, account, provider: r.provider, kind: r.kind, who: whoOf(r), action,
    shell: Boolean(r.shell),
    scope: s, again, lines: [], result: null, saved: null, code: null, refused: '', found: null, step: 0, total: 0,
    connected: false, now: '', failure: false, startedAt: new Date(), endedAt: null, outcome: null, savedIn: '', then: opts.then || null,
    queue: Boolean(opts.queue), onDone: opts.onDone || null, sink: opts.sink ? $(opts.sink) : null, watch: opts.watch !== false, stopped: false});
  if (RUN.sink) { if (!opts.append) RUN.sink.textContent = ''; RUN.sink.hidden = false; }
  // EventSource sends these fields in the query. The panel omits queries from its access log.
  const q = new URLSearchParams({ app, account, action });
  if (s.year) q.set('year', s.year); else { if (s.start) q.set('start', s.start); if (s.end) q.set('end', s.end); }
  // A recording waits for the person, so it needs a way to say when. The
  // app and person it belongs to are kept here rather than read back when
  // Stop is pressed, so a Stop can never reach another folder. A second
  // person's recording waits in their own folder.
  recordingApp = (action === 'record') ? app : null;
  recordingAccount = account;
  recordingRun = null;
  stopHeld = false;
  recordingStopFailed = false;
  // Review Names carries what the person typed, in a body to its own address.
  es = opts.review ? postRun({ app, account, answers: opts.review }, '/api/review-names/apply')
     : again ? postRun(Object.assign({ app, account, action, redownload: true, confirmed: true },
                                     Object.fromEntries(q.entries())))
     : new EventSource(`/api/run?${q.toString()}`);
  es.addEventListener('result', e => { try { RUN.result = JSON.parse(e.data); } catch (x) { RUN.result = null; } });
  es.addEventListener('saved', e => { try { RUN.saved = JSON.parse(e.data); } catch (x) { RUN.saved = []; } });
  es.addEventListener('recording', e => recordingStarted(e.data));
  es.onmessage = e => onLine(e.data);
  // A run the server would not start says why as a refused event, after the
  // same words as a line, so the page reads it as one that did not start.
  let refusedSaid = '';
  es.addEventListener('refused', e => { refusedSaid = e.data; });
  es.addEventListener('done', e => finishRun(e.data, refusedSaid, true));
  es.onerror = () => {
    if (!es) return;
    const why = es.refused || '';
    es.close(); es = null;
    recordingApp = null;
    finishRun(RUN.stopped ? 'stopped' : 'lost', why);
  };
  if (SERVER && action === 'login') openDock(r.provider);
  closeMenus();
  // A later run of a round starts on its own, perhaps under a notice the
  // person is reading on another page.
  if (NOTICE_ON_THIS_PAGE || !(opts.queue && opts.stay)) notice('', '');
  tabEnd = '';
  paintTitle();
  if (!opts.stay && location.hash !== '#/run') location.hash = '#/run'; else renderAll();
  lockStarts();
  return true;
}
let paintQueued = false;
function onLine(text) {
  RUN.lines.push(text);
  if (RUN.sink) { RUN.sink.textContent += text + '\n'; RUN.sink.scrollTop = RUN.sink.scrollHeight; }
  const t = text.trim();
  let m;
  if ((m = /Documents known:\s*(\d+)/i.exec(t))) RUN.found = +m[1];
  if ((m = /^\[(\d+)\/(\d+)\]/.exec(t))) { RUN.step = +m[1]; RUN.total = +m[2]; }
  else if ((m = /Downloading (\d+) document/i.exec(t))) { RUN.total = +m[1]; }
  if (/^Connected\b/.test(t)) RUN.connected = true;
  if (t && !t.startsWith('$ ')) RUN.now = t;
  // Not left to the frame below, which a browser holds back while the tab
  // is out of sight, the very time the title is there to be read.
  paintTitle();
  if (!paintQueued) {
    paintQueued = true;
    requestAnimationFrame(() => { paintQueued = false; paintRunLive(); renderRunbar(); });
  }
}
function runPercent() {
  if (RUN.total) return Math.max(4, Math.min(100, Math.round(100 * RUN.step / RUN.total)));
  return RUN.found != null ? 12 : 4;
}
function runStateText() {
  if (RUN.state !== 'running') return RUN.outcome ? RUN.outcome.title : '';
  if (RUN.total) return 'Saving ' + RUN.step + ' of ' + RUN.total;
  if (RUN.found != null) return 'Found ' + many(RUN.found, noun(RUN));
  if (RUN.connected) return 'Connected to the browser';
  return 'Starting';
}
// A Rename, a Move or Review Names applying its changes goes on when its page
// goes, as the panel's FINISHED_WHEN_LEFT has it, so a Stop could only say
// it had stopped something that had not.
function finishesOnItsOwn(action) {
  return ((META && META.finished_when_left) || []).includes(action);
}
function stopRun() {
  if (!es || finishesOnItsOwn(RUN.action)) return;
  RUN.stopped = true;
  // Closing the stream ends the run on the panel's side, the same as
  // closing the tab. Nothing already saved is lost.
  es.close(); es = null;
  recordingApp = null;
  finishRun('stopped');
}
// The button comes back if no confirmation comes within ten seconds, counted
// again from when the Stop is sent. The request itself is never cut off, so
// one the browser still holds in its queue can still arrive and stop it.
function timeRecordingStop(stop) {
  clearTimeout(stop.timer);
  stop.timer = setTimeout(() => retryRecordingStop(stop), 10000);
}
function beginRecordingStop() {
  const stop = {controller: new AbortController()};
  recordingStop = stop;
  recordingStopFailed = false;
  paintRecordingStop();
  timeRecordingStop(stop);
  return stop;
}
async function stopRecording() {
  if (!recordingApp || recordingStop) return;
  const stop = beginRecordingStop();
  // A press before the id has come is kept until it comes, even after the
  // button is back, so a slow start is still stopped once it is known.
  if (!recordingRun) { stopHeld = true; return; }
  await sendStop(stop);
}
function recordingStarted(run) {
  recordingRun = run;
  if (stopHeld && recordingRun && recordingApp) sendStop(recordingStop || beginRecordingStop());
}
async function sendStop(stop) {
  stopHeld = false;
  timeRecordingStop(stop);
  try {
    const r = await fetch('/api/record/stop', { method: 'POST', signal: stop.controller.signal,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ app: recordingApp, account: recordingAccount, run: recordingRun }) });
    if (r.ok && (await r.json())?.stopping === true) {
      clearTimeout(stop.timer);
      return;
    }
  } catch (e) { /* no confirmation */ }
  retryRecordingStop(stop);
}
function retryRecordingStop(stop) {
  if (!recordingApp || recordingStop !== stop) return;
  clearTimeout(stop.timer);
  recordingStop = null;
  if (recordingRun) stopHeld = false;
  recordingStopFailed = true;
  paintRecordingStop();
}
function paintRecordingStop() {
  const b = $('stoprec');
  if (!b) return;
  b.disabled = Boolean(recordingStop);
  if (recordingStop) b.textContent = 'Stopping…';
  else b.innerHTML = STOP + 'Stop recording';
  $('stoprec-status').textContent = recordingStopFailed
    ? 'The recording may still be running. Press Stop recording again.' : '';
}
// streamed: the refusal's words already came as a line of the run.
function finishRun(code, refused, streamed) {
  if (RUN.state !== 'running') return;
  if (es) { es.close(); es = null; }
  recordingApp = null;
  if (recordingStop) {
    clearTimeout(recordingStop.timer);
    recordingStop.controller.abort();
    recordingStop = null;
    stopHeld = false;
  }
  Object.assign(RUN, {state: 'done', code: String(code), refused: refused || '', endedAt: new Date()});
  if (RUN.refused && RUN.sink && !streamed) RUN.sink.textContent += RUN.refused + '\n';
  RUN.outcome = runOutcome();
  if (RUN.again && !RUN.outcome.clean && RUN.sink) RUN.sink.textContent += AGAIN_LEFT + '.\n';
  // Any sign-in that ends tells the password manager guide whether its account still shares a port.
  if (RUN.action === 'login') pmNoteLogin(RUN.app + '\n' + RUN.account, RUN.lines || [], RUN.code);
  const done = RUN.onDone;
  RUN.onDone = null;
  // A sign-in with no window, a recording with nothing in it, a support
  // report that read nothing and a run that did not start write no failure
  // file, so none is asked for, or an earlier run's from the last hour would
  // read as this run's. A report that read nothing offers its own survey.
  const wroteNone = Boolean(RUN.refused) ||
    [NOTHING_OPENED, NOTHING_RECORDED, NOT_SIGNED_IN, NOTHING_READ].includes(RUN.code);
  if (!wroteNone && (RUN.code !== '0' || (RUN.result && RUN.result.attention))) checkFailure(RUN.app, RUN.account);
  if (savedCount(RUN.result, RUN.saved || []) && !SERVER && !inSample()) whereSaved(RUN.app, RUN.account);
  if (done) done(RUN.code);
  if (RUN.queue && QUEUE) queueStep();
  waitForSignIn();
  tabEnd = RUN.queue && QUEUE && QUEUE.finished ? 'Round done' : endedInWords(RUN);
  paintTitle();
  tellRunEnded();
  loadAccounts().then(renderAll);
  renderAll();
  lockStarts();
}
// What the tab's own title says of a run that has ended, until the person
// moves on, as somebody working in the provider's window sees only the tab.
let tabEnd = '';
function paintTitle() {
  const title = RUN.state === 'running'
    ? (RUN.total ? '(' + RUN.step + '/' + RUN.total + ') ' : '') + RUN.provider + ' · PaperPull'
    : SIGNIN_WAIT ? 'Waiting for sign-in · PaperPull'
    : tabEnd ? tabEnd + ' · PaperPull' : 'PaperPull';
  if (document.title !== title) document.title = title;
}
// A sign-in window that opened leaves the person to work in it, so there
// is no end of anything to announce. A run that did not finish is said in
// its outcome's own title, the words its page has. "Stopped" was said of a
// run that never started too, and of one the page lost touch with, which
// may still be going.
function endedInWords(run) {
  const o = run.outcome || {};
  if ((run.action === 'login' && o.clean) || !o.title) return '';
  if (o.clean) return run.provider + (o.attention ? ' needs a look' : ' done');
  return o.title.startsWith(run.provider) ? o.title : run.provider + ': ' + o.title;
}
// A run that ends while the person is on another page of PaperPull only
// loses its bar at the bottom, so it says so, with the way to its outcome.
// A dialog that started one shows its output and says how it went. A round
// says so once, when it pauses for the person or comes to its end, as the
// next run of it would clear anything said sooner.
function tellRunEnded() {
  const o = RUN.outcome || {};
  if (VIEW === 'run' || RUN.sink || RUN.watch === false || (RUN.action === 'login' && o.clean)) return;
  if (RUN.queue && QUEUE) {
    if (QUEUE.finished) notice('The round is done.', 'ok', 'See how each one went');
    else if (QUEUE.held) notice('Paused at ' + QUEUE.items[QUEUE.i].provider + '. The rest wait for you.', 'warn', 'See what it needs');
    return;
  }
  const name = RUN.provider + (RUN.who ? ' (' + RUN.who + ')' : '');
  notice((o.title.startsWith(RUN.provider) ? o.title : name + ': ' + o.title) + '.',
    {ok: 'ok', warn: 'warn', bad: 'warn'}[o.tone] || '', 'See what happened');
}
// Where a run's documents went, said beside them with a button to show
// them, so nobody leaves the page to find them. The panel names the folder
// (gui/app.py _where_documents_are), never the page.
async function whereSaved(app, account) {
  try {
    const d = await getJSON('/api/saved-in?' + new URLSearchParams({app, account}));
    if (RUN.state !== 'done' || RUN.app !== app || RUN.account !== account || !d.folder) return;
    RUN.savedIn = d.folder;
    renderAll();
  } catch (e) { /* the run's own page still says what it saved */ }
}
// Where a file to attach goes, a new problem report for this provider, on
// the form for an app that stopped working, with the provider filled in.
// A link the person follows in their own browser, carrying the provider's
// name and nothing from the account. PaperPull itself sends nothing, and
// the server gives a row a name only when it is a provider PaperPull ships
// (gui/app.py _issue_slug).
const ISSUES = 'https://github.com/rheeloaded/paperpull/issues';
function reportLink(r) {
  const href = r.slug ? ISSUES + '/new?' + new URLSearchParams({template: 'app-broke.yml',
    title: '[Broken] ' + r.slug + ', ', app: r.slug}) : ISSUES;
  return '<a class="btn btn-s" href="' + esc(href) + '" target="_blank" rel="noopener">Report a problem</a>';
}
// How many files a run saved. Its own result counts them, and the names
// read from its new-this-run.txt can be fewer (one name for two files of
// that name, 500 at most) or none when the list could not be read, so a run
// that saved documents never reads as having saved nothing (#103).
function savedCount(res, saved) {
  const counted = res && Number.isInteger(res.new_files) && res.new_files > 0 ? res.new_files : 0;
  return Math.max(counted, Array.isArray(saved) ? saved.length : 0);
}
// How an app ends when what it was asked for did not happen, the numbers
// in core run_reporting (core/tests/test_every_app_says_when_nothing_happened.py
// holds the two to each other).
const NOTHING_OPENED = '5', NOTHING_RECORDED = '6', NOT_SIGNED_IN = '7', NOTHING_READ = '8';
// Recent runs says each of those in the words of its outcome's title, since
// none of them is a problem with the run, and a row that says Sign in first
// read "ended with a problem" beside it.
const ENDED_WITH = {[NOTHING_OPENED]: 'no sign-in window opened', [NOTHING_RECORDED]: 'nothing was recorded',
  [NOT_SIGNED_IN]: 'nobody was signed in', [NOTHING_READ]: 'nothing was read'};
// What a run came to, in a title, a sentence and a tone.
// The run to press once signed in: Get new after a sign-in, or the run
// that found nobody signed in, over the same dates.
const RERUN = {all: ['Get new documents', 'Saves every document you do not have yet'],
  pilot: ['Try the newest few first', 'Saves the newest few, to see it work'],
  discover: ["Check what's there", 'Lists what is there. Nothing is downloaded'],
  resume: ['Continue', 'Picks up what is left, without asking again for what is already saved'],
  // Each of these is started from a dialog of its own, which the step opens.
  diagnose: ['Make a support report', 'Reads the page and saves a file with no account details', 'support'],
  record: ['Record steps for support', 'Watches while you click your way to a document', 'record'],
  // A first shell's step, the same recording, which is how it gets built.
  build: ['Record steps', 'Watches while you click your way to one document, so PaperPull can be built for it', 'record'],
  restore: ['Restore deleted files', 'Downloads again the PDFs you deleted, for the dates you choose', 'restore']};
// The run a sign-in is followed by, or the run this page offers again. A
// sign-in pressed on the page of a run that found nobody signed in is
// followed by that run (run.then), and any other sign-in by Get new. A first
// shell of a provider (groupOf) downloads nothing yet, so whatever its
// sign-in was pressed for, its step is Record steps, unless that was a
// support report. Get new or Continue there would only stop again and leave
// the account offering Continue. Its words (thenSay), its step (rerunStep)
// and whether it starts by itself (signinNext) all come from here.
function afterSignIn(run) {
  const src = run.action === 'login' ? run.then || {action: 'all', scope: {}, again: false} : run;
  return run.shell && src.action !== 'diagnose' ? {action: 'build', scope: {}, again: false} : src;
}
function rerunStep(run, key, num, after) {
  // A run with no step of its own here gets none, rather than another run.
  const src = afterSignIn(run);
  const action = src.again ? 'restore' : src.action, s = src.scope || {};
  if (!RERUN[action]) return '';
  const dates = (s.year ? ' data-year="' + esc(s.year) + '"' : '') + (s.start ? ' data-start="' + esc(s.start) + '"' : '') +
    (s.end ? ' data-end="' + esc(s.end) + '"' : '');
  const how = RERUN[action][2] ? 'data-do="' + RERUN[action][2] + '"' : 'data-do="run" data-action="' + action + '"' + dates;
  return '<li><div class="stepnum' + (after ? '' : ' on') + '">' + num + '</div><div class="body"><b>' + esc(RERUN[action][0]) + '</b><span>' +
    esc(RERUN[action][1]) + '</span></div><button type="button" class="btn ' + (after ? 'btn-s' : 'btn-p') + ' starts" ' + how +
    ' data-key="' + key + '">' + (RERUN[action][2] ? '' : PLAY) + esc(RERUN[action][0]) + '</button></li>';
}
// The run a sign-in pressed on a finished run's page is for, which the
// sign-in's own page then offers in place of Get new (rerunStep). It is the
// step that page offered after the sign-in. Continue and Get new go as their
// buttons there go, with no dates, and anything else is that run again over
// its own dates. A Discover is checked again, a restore or a recording opens
// its dialog again, and a run that found nobody signed in runs again.
function signinThen(run) {
  const o = run.outcome || {};
  if (run.action === 'login') return afterSignIn(run);
  if (o.resume) return {action: 'resume', scope: {}, again: false};
  if (o.relist) return {action: 'all', scope: {}, again: false};
  return {action: run.action, scope: run.scope, again: run.again};
}
// -- waiting for a sign-in to finish ------------------------------------------
// Once a sign-in window has opened, the run its page offers next starts by
// itself when the person has signed in, so they need not come back here. The
// panel watches the window (/api/sign-in/wait), the wait can be stopped, and
// the step on the page keeps working the whole time.
// The run a finished sign-in may start by itself, or null. Only a sign-in the
// run's page would follow with Get new or with the run it was pressed for,
// and only a run with nothing to ask: not a sign-in from Get help, which keeps
// the person in that dialog, not one in a round, which has its own Try it
// again, and not a restore or a report, each of which opens its own dialog.
function signinNext(run) {
  // watch: false is a sign-in that only opens the window, with no wait and no run after it (Get help's, the
  // password manager guide's), whatever else it is given.
  if (SERVER || inSample() || run.sink || run.watch === false || run.action !== 'login' || !(run.outcome || {}).opened) return null;
  // A round paused at this account goes on from there. One paused elsewhere
  // waits for the person, and one that is over has no say in this sign-in.
  const it = QUEUE && QUEUE.held && !QUEUE.finished ? QUEUE.items[QUEUE.i] : null;
  const held = it ? rowByKey(it.key) : null;
  if (held && held.app === run.app && held.account === run.account) return {action: it.action, scope: it.scope, again: false, round: it};
  if (QUEUE && !QUEUE.finished) return null;
  const src = afterSignIn(run);
  return src.again || !RERUN[src.action] || RERUN[src.action][2] ? null : src;
}
function endSignInWait() {
  const wait = SIGNIN_WAIT;
  if (!wait) return;
  wait.es.close();
  SIGNIN_WAIT = null;
  // The sign-in's page says again what to press once signed in, as it did
  // before the wait, which the person now has to do.
  if (wait.started === RUN.startedAt && RUN.outcome) RUN.outcome.say = wait.say;
  paintTitle();
}
function waitForSignIn() {
  const then = signinNext(RUN);
  if (!then) return;
  const es = new EventSource('/api/sign-in/wait?' + new URLSearchParams({app: RUN.app, account: RUN.account}));
  const wait = {app: RUN.app, account: RUN.account, provider: RUN.provider, who: RUN.who, then, es,
                started: RUN.startedAt, say: RUN.outcome.say};
  SIGNIN_WAIT = wait;
  RUN.outcome.say = 'Sign in to ' + RUN.provider + ' in the window that opened and leave it open.';
  es.addEventListener('waiting', e => {
    if (SIGNIN_WAIT === wait && e.data) { wait.instruction = e.data; renderAll(); }
  });
  es.addEventListener('ended', e => {
    if (SIGNIN_WAIT === wait) signInWaitEnded(wait, e.data);
  });
  es.onerror = () => {
    // The panel went away. Nothing to say, and the page is as it always was.
    if (SIGNIN_WAIT === wait) { endSignInWait(); renderAll(); }
  };
  paintTitle();
}
function signInWaitEnded(wait, how) {
  endSignInWait();
  const words = (RERUN[wait.then.action] || ['Get new documents'])[0];
  if (how === 'signed_in') {
    const r = rowFor(wait.app, wait.account);
    if (wait.then.round) {
      // Only the stop this sign-in was for: the person may have skipped it.
      if (QUEUE && QUEUE.held && QUEUE.items[QUEUE.i] === wait.then.round && RUN.state !== 'running') { queueRun(); return; }
    } else if (r && RUN.state !== 'running') {
      const s = wait.then.scope || {};
      // Started from wherever the person is, as a run of a round is.
      startRun(r, wait.then.action, {scope: {year: s.year || '', start: s.start || '', end: s.end || ''},
                                     stay: VIEW !== 'run'});
      return;
    }
  } else if (how === 'timed_out') {
    notice('PaperPull stopped waiting for your sign-in to ' + wait.provider + '. Once you have signed in, press ' +
      words + '.', 'warn', '', true);
  } else if (how === 'no_window') {
    if (wait.started === RUN.startedAt && RUN.outcome) {
      Object.assign(RUN.outcome, {title: 'Sign-in window closed', say: '', tone: 'warn',
        opened: false, rerun: false, signin: true});
    }
    notice('The sign-in window for ' + wait.provider + ' was closed, so PaperPull stopped waiting.', 'warn', '', true);
  } else if (how === 'cannot_check') {
    notice('PaperPull could not check the documents page. ' + wait.instruction + ' Then press ' + words + '.', 'warn', '', true);
  }
  renderAll();
}
// What a sign-in that opened its window says to do next, in the words of
// the step its page offers, or nothing when it offers none.
function thenSay(run) {
  const src = afterSignIn(run), words = (RERUN[src.again ? 'restore' : src.action] || [''])[0];
  return words ? ', then ' + words.charAt(0).toLowerCase() + words.slice(1) : '';
}
function runOutcome() {
  const res = RUN.result, code = RUN.code, n = noun(RUN), saved = RUN.saved || [];
  const fresh = savedCount(res, saved);
  const who = RUN.provider;
  // Documents of one type on one date are listed on every run and never
  // saved, since a row cannot be bound to either. They are said here, but
  // never make a run one that needs a look, which it would then be for good.
  const alike = res && res.alike ? ' ' + many(res.alike, n) + ' that share a type and a date with another ' +
    'could not be told apart and were left unsaved. Take any you need from ' + whose(who) + ' own page.' : '';
  // Continue picks up a run that downloads. A Discover that stopped is
  // pressed again, since it was asked only to see what is there, and a
  // restore that stopped is chosen again for the dates it did not reach.
  // A first shell has nothing to carry on with or check again, however its
  // run ended (afterSignIn).
  const downloads = ['pilot', 'all', 'resume'].includes(RUN.action) && !RUN.again && !RUN.shell;
  const recheck = RUN.action === 'discover' && !RUN.shell;
  const next = RUN.again ? AGAIN_LEFT : downloads ? 'Continue picks up where it stopped'
    : recheck ? 'Check again when you are ready' : 'Nothing was lost';
  if (RUN.refused) return {tone: 'bad', title: 'This run did not start', say: RUN.refused, clean: false};
  if (code === 'stopped') return {tone: 'info', title: 'You stopped this run',
    say: 'Nothing already saved is lost. ' + next + '.', clean: false, resume: downloads, recheck};
  if (code === 'lost') return {tone: 'bad', title: 'Lost touch with this run',
    say: 'The page stopped hearing from it. What was saved is kept. Open ' + who + ' to see where it stands. ' + next + '.',
    clean: false, resume: downloads, recheck};
  if (code === '130') return {tone: 'info', title: 'Interrupted, progress saved',
    say: next + '.', clean: false, resume: downloads, recheck};
  // What was asked for did not happen. The app has said why in words, so
  // the page says only that, and where the words are. A sign-in window
  // that could not open is not offered again as the next step, since the
  // same button would fail the same way until what the words name is
  // fixed. A recording the recorder refused, on a sign-in page, is one a
  // sign-in can fix, so that step is offered.
  if (code === NOTHING_OPENED) return {tone: 'bad', title: 'No sign-in window opened',
    say: 'PaperPull could not open a browser for ' + who + '. The technical details below say why. Nothing was lost.',
    clean: false};
  if (code === NOTHING_RECORDED) return {tone: 'info', title: 'Nothing was recorded',
    say: 'No steps were saved for ' + who + '. The technical details below say why. ' +
      'Sign in first if it was on a sign-in page, then record again.', clean: false, signin: true};
  // A run that downloads found no signed-in browser, most often a first Get
  // new pressed before signing in. Nothing started, so nothing is offered
  // to continue: the next steps are to sign in, then the same run again.
  if (code === NOT_SIGNED_IN) return {tone: 'info', title: 'Sign in first',
    say: 'No signed-in ' + who + ' window was open, so nothing was downloaded. Open the sign-in window, sign in there, ' +
      'then run this again.', clean: false, signin: true, first: true, rerun: true};
  // A support report that found only a sign-in page or a security check.
  // Its files are there, and a sign-in check can be wrong, so the file is
  // still offered (report: true), under what to do first.
  if (code === NOTHING_READ) return {tone: 'info', title: 'Nothing was read',
    say: whose(who) + ' window was on a sign-in page or a security check, so this support report read nothing useful. ' +
      'Sign in, leave the window on the page that has your documents, then make the report again.',
    clean: false, signin: true, first: true, rerun: true, report: true};
  // A first shell's run that lists or downloads stops as soon as it is asked
  // for the list, which it cannot read yet, and says so in its details.
  // Continue or the same run again would only stop there too, so its step is
  // Record steps (afterSignIn), with no sign-in before it, as its window was
  // open for the run to stop at all.
  if (RUN.shell && RUN_ACTIONS_WITH_DATES.includes(RUN.action) && code === '0' && res && res.stopped) {
    return {tone: 'info', title: who + ' is not built yet',
      say: 'PaperPull cannot get documents from ' + who + ' yet, so nothing was downloaded and nothing was lost. ' +
        'To help build it, sign in in its window if you have not, then record your steps to one document.',
      clean: false, signin: false, rerun: true};
  }
  // Why it stopped, when the run knows (core run_reporting.stop_reason),
  // and so whose it is to fix. Each says that nothing saved is lost, and
  // only a stop that a sign-in can fix offers one. Whose it is is said
  // only where the reason tells. A page that was not what the app expected
  // is a chat window over a button or a second tab as often as a changed
  // site, and that stop's own words in the details say what to do, then
  // Resume, so Continue is offered there too. A list left unread has its
  // own next step below, whatever stopped it.
  const why = res && res.stopped && !res.list_not_read ? res.stop : '';
  const left = RUN.again ? ' ' + AGAIN_LEFT + '.' : '';
  if (why === 'needs_you') return {tone: 'info', title: who + ' needed you partway',
    say: who + ' asked you to sign in again or to check something on its page, and the run could not wait. ' +
      'Nothing already saved is lost.' + (left || ' Sign in in its window, then ' +
      (downloads ? 'continue.' : recheck ? 'check again.' : 'run it again.')),
    clean: false, resume: downloads, recheck, signin: true};
  if (why === 'page') return {tone: 'bad', title: whose(who) + ' page was not what PaperPull expected',
    say: 'The run stopped there rather than guess, and nothing already saved is lost. The technical details below say ' +
      'what it found and what to do. If it stops at the same place again, ' + whose(who) + ' site may have changed, ' +
      'which is for PaperPull to fix, so make a support report with the button below.' + left,
    clean: false, resume: downloads, recheck, signin: false, support: true};
  if (why === 'slow') return {tone: 'info', title: who + ' did not answer in time',
    say: 'Nothing already saved is lost. PaperPull waited for ' + whose(who) + ' page and it did not come in time, ' +
      'which can be a busy site or a page that has changed. ' +
      (left ? left.trim() : downloads ? 'Continue in a little while.' : 'Try again in a little while.'),
    clean: false, resume: downloads, recheck, signin: false};
  // Receipt pages in a row that had never shown nothing before came back
  // empty, which an outage or a provider limiting its pages makes. The
  // run's own words say a few hours or tomorrow, and so does this.
  if (why === 'not_shown') return {tone: 'info', title: whose(who) + ' receipt pages came back empty',
    say: 'Nothing already saved is lost. The last receipt pages PaperPull opened showed nothing, so it stopped ' +
      'rather than open every purchase. ' + who + ' may not be showing receipts right now. ' +
      (left ? left.trim() : downloads ? 'Continue in a few hours or tomorrow.' : 'Try again in a few hours or tomorrow.'),
    clean: false, resume: downloads, recheck, signin: false};
  if (why === 'error') return {tone: 'bad', title: 'PaperPull ran into something it did not expect',
    say: 'Nothing already saved is lost. The technical details below say what happened. ' +
      'If it happens again, make a support report with the button below.' + left,
    clean: false, resume: downloads, recheck, signin: false, support: true};
  // A run that left the list unread needs to read it again (#124).
  if (res && res.stopped && res.list_not_read) {
    const problem = code !== '0';
    const failed = res.failed ? many(res.failed, n) + ' failed to download. ' : '';
    return {tone: problem ? 'bad' : 'info',
      title: problem ? 'This run ended with a problem' : 'Stopped before finishing',
      say: failed + whose(who) + " list was not read to its end. Get new documents reads the list again. " +
        'Nothing already saved is lost.', clean: false, relist: true, support: problem};
  }
  if (code !== '0') return {tone: 'bad', title: 'This run ended with a problem',
    say: 'Progress is saved. The technical details below say what happened. ' + next + '.' +
      ' If it happens again, make a support report with the button below.', clean: false, resume: downloads, recheck,
    support: true};
  // A stop with no reason sent, from an app older than the reasons or one
  // the app chose with its own words. Those words are in the details, so
  // the page sends the person there rather than guess a sign-out.
  if (res && res.stopped) return {tone: 'info', title: 'Stopped before finishing',
    say: RUN.again ? AGAIN_LEFT + '.' : 'Nothing is lost. The technical details below say why it stopped. ' +
      'If ' + who + ' signed you out, sign in again, then ' +
      (downloads ? 'continue.' : recheck ? 'check again.' : 'run it again.'),
    clean: false, resume: downloads, recheck, signin: true};
  if (res && res.attention) {
    // A receipt saved under a name the app was unsure of is counted as one
    // to review, and its file is where it belongs. Only the rest sit in
    // the Manual Review folder, which was all this ever said.
    const named = Math.min(res.name_review || 0, res.manual_review || 0);
    const aside = (res.manual_review || 0) - named;
    const details = [];
    if (res.wrong_document) details.push(`${res.wrong_document} refused as the wrong document`);
    if (named) details.push(`${named} saved under a name to review`);
    if (aside) details.push(`${aside} set aside`);
    if (res.failed) details.push(`${res.failed} failed`);
    if (res.validation_failures) details.push(`${many(res.validation_failures, 'PDF')} that failed the check`);
    if (res.rows_waiting) details.push(`${many(res.rows_waiting, 'row')} waiting to go into a spreadsheet PaperPull could not write`);
    const says = [];
    if (named) says.push((named === 1 ? 'A receipt was' : named + ' receipts were') + ' saved under a name ' +
      'PaperPull was unsure of. Review names gives each a better one.');
    // An invoice that failed its check is put aside in Manual Review and
    // counted in validation_failures, while its order may count as one
    // saved under a name to review.
    const asideToo = aside > 0 || (res.validation_failures || 0) > 0;
    if (asideToo) says.push('A document set aside sits in the Manual Review folder, where PaperPull kept it ' +
      'rather than file it under the wrong name.');
    // A ledger PaperPull could not write, open in Excel most often, would not take
    // the rows of documents saved, and they are kept beside it to go in
    // (core storage CsvFile). Nothing is downloaded again for them.
    if (res.rows_waiting) says.push('Every document is saved. A list PaperPull keeps of them, its index or order ' +
      'history, could not be written, most often because Excel or another program had it open, so some rows ' +
      'wait beside it. They go in by themselves on the next run that can write it.');
    if (!says.length) says.push('The technical details below say what happened.');
    return {tone: 'warn', title: fresh ? many(fresh, 'new ' + n) + ' saved, some need a look' : 'Finished, some need a look',
      say: 'Finished, with ' + details.join(', ') + '. ' + says.join(' ') + alike, clean: true, attention: true,
      names: named > 0, aside: asideToo};
  }
  if (res && ['pilot', 'all', 'resume'].includes(RUN.action)) {
    return fresh ? {tone: 'ok', title: many(fresh, 'new ' + n) + ' saved',
      say: alike ? 'Finished.' + alike : 'Finished. Nothing needs a look.', clean: true}
      : {tone: 'ok', title: 'Nothing new', say: 'Everything ' + (alike ? 'else ' : '') + who +
        ' lists in these dates is already saved.' + alike, clean: true};
  }
  if (inSample()) return {tone: 'ok', title: 'Nothing to run in the sample', say: RUN.lines.filter(Boolean).join(' '), clean: true};
  const plain = {
    login: ['Sign-in window opened', (SERVER ? 'Sign in to ' + who + ' in the sign-in window'
      : 'Sign in to ' + who + ' in the window that opened and leave it open') + thenSay(RUN) + '.'],
    discover: ['Checked ' + who, RUN.found != null ? many(RUN.found, n) + ' listed. Nothing was downloaded.' : 'Nothing was downloaded. The technical details list what was found.'],
    verify: ['Saved files checked', 'The technical details list each file.'],
    diagnose: ['Support report saved', 'It is in ' + whose(who) + ' Diagnostics folder. Attach the file whose name starts with survey- to a problem report.'],
    record: ['Recording saved', "It's in " + whose(who) + ' Diagnostics folder. Before you share it, open it and look for ' +
      'your name, account numbers, addresses or amounts. PaperPull hides what it can, but it can miss some. ' +
      "Then attach it to the provider's issue on GitHub."],
    rename: ['Preview ready', 'Nothing has been changed. The technical details list every file that would change.'],
    rename_apply: ['Files renamed', 'The technical details list each file.'],
    review_names: rvRenamed(RUN.lines) ? ['Receipts renamed', 'The technical details list each file.']
      : ['Nothing was renamed', 'The technical details say why.'],
  }[RUN.action];
  // A sign-in window that opened is followed on this page by the run it was
  // pressed for, or Get new, so nobody goes back to the account to find it.
  if (plain) return {tone: 'ok', title: plain[0], say: plain[1] + (RUN.action === 'discover' ? alike : ''), clean: true,
    ...(RUN.action === 'login' ? {signin: false, rerun: true, opened: true} : {})};
  if (res) return {tone: 'ok', title: 'Finished', say: '', clean: true};
  return {tone: 'warn', title: 'Finished, check the details', say: 'No run summary came back, so read the technical details.', clean: true};
}
// The failure file is the account's own, a second person's in their folder.
async function checkFailure(app, account) {
  try {
    const q = new URLSearchParams({app, account});
    const r = await fetch('/api/failure/latest?' + q.toString());
    const d = await r.json();
    if (d.found && RUN.app === app && RUN.account === account) {
      failureApp = app; failureAccount = account; RUN.failure = true; renderAll();
    }
  } catch (e) { /* nothing to offer */ }
}
// A file the server hands the browser. Asked first, so a file that is not
// there is said here rather than the page going to an error.
async function fetchDownload(url) {
  let r;
  try { r = await fetch(url); } catch (e) { notice('PaperPull is not answering. Reload the page and try again.', 'warn'); return; }
  if (!r.ok) {
    let d = {};
    try { d = await r.json(); } catch (e) { /* not JSON */ }
    notice((d && typeof d.detail === 'string' && d.detail) || 'That did not download. Try again, and if it keeps failing, report a problem.', 'warn');
    return;
  }
  const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(r.headers.get('content-disposition') || '');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(await r.blob());
  a.download = m ? decodeURIComponent(m[1]) : 'download';
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}
async function revealFailure(app = failureApp, account = failureAccount) {
  if (!app) return;
  if (SERVER) {
    await fetchDownload('/api/failure/download?' + new URLSearchParams({app, account}).toString());
    return;
  }
  try {
    await fetch('/api/failure/reveal', { method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ app, account }) });
  } catch (e) { /* the file is still there */ }
}
// A recent failure file is what helps most, so the dialog offers it first.
// Asked of the server each time the dialog opens, for the account it was
// opened on, and shown only while that is still the account it is open on.
async function offerFailure(r) {
  $('sp-failure').hidden = true;
  try {
    const d = await getJSON('/api/failure/latest?' + new URLSearchParams({app: r.app, account: r.account}));
    if (!d.found || DLG_ROW !== r) return;
    $('sp-failacts').innerHTML = '<button type="button" class="btn btn-s" data-do="sp-failure">' +
      (SERVER ? 'Download the file to attach' : 'Show the file to attach') + '</button>' + reportLink(r);
    $('sp-failure').hidden = false;
  } catch (e) { /* nothing to offer */ }
}
function renderRun() {
  const body = $('r-body');
  renderQueueList();
  if (RUN.state === 'idle') {
    $('r-crumbs').innerHTML = '<a href="#/">Accounts</a>';
    body.innerHTML = '<div class="card pad"><h1 id="r-title">No run yet</h1><p class="muted" style="margin-top:6px">Start one from an account. ' +
      '<a href="#/">All accounts</a></p></div>';
    return;
  }
  const r = rowFor(RUN.app, RUN.account);
  const back = r ? '<a href="' + accountHash(r) + '">' + esc(RUN.provider) + '</a>' : esc(RUN.provider);
  const scope = RUN.scope.year ? ' · ' + RUN.scope.year : (RUN.scope.start || RUN.scope.end) ?
    ' · ' + (RUN.scope.start || '…') + ' to ' + (RUN.scope.end || '…') : (RUN_ACTIONS_WITH_DATES.includes(RUN.action) ? ' · all dates' : '');
  $('r-crumbs').innerHTML = '<a href="#/">Accounts</a>' + sv(P.chevron, 16) + back + sv(P.chevron, 16) +
    '<span aria-current="page">' + esc((RUN.again ? 'Restore deleted files' : ACTION_WORDS[RUN.action] || RUN.action) + ' · started ' +
    RUN.startedAt.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}) + scope) + '</span>';
  let html;
  if (RUN.state === 'running') {
    html = '<section class="card" aria-labelledby="r-title"><div class="outcome"><span class="spinner" aria-hidden="true"></span>' +
      '<div class="text"><h1 id="r-title" tabindex="-1">' + esc((RUN.again ? 'Restoring files from %s' : ACTION_DOING[RUN.action] || '%s').replace('%s', RUN.provider)) + '</h1>' +
      '<p>' + (RUN.action === 'record' ? 'Click your way to a document in ' + esc(whose(RUN.provider)) + ' window, then stop the recording here.'
        : 'Usually takes a minute or two.') + '</p></div></div>' +
      '<div class="live"><div class="now"><b id="r-state" role="status">' + esc(runStateText()) + '</b>' +
      '<span class="bar wide' + (RUN.total ? '' : ' indeterminate') + '" id="r-bar"><span style="width:' + runPercent() + '%"></span></span></div>' +
      '<p class="hint mono" id="r-now">' + esc(RUN.now) + '</p></div>' +
      (finishesOnItsOwn(RUN.action)
        // Closing the stream would not stop it (FINISHED_WHEN_LEFT in app.py), so there is no Stop to offer.
        ? '<div class="keepopen"><p>This goes on to its end even if this tab closes, since stopping it partway ' +
          'would leave its records naming files that have moved. You can move to other pages of PaperPull meanwhile.</p></div>'
        : '<div class="keepopen"><p>Keep this tab open, since closing it stops the run. Anything already saved stays saved. ' +
          'You can move to other pages of PaperPull meanwhile.' +
          (RUN.action === 'record' ? '<span id="stoprec-status" role="status" style="display:block"></span>' : '') + '</p>' +
          (RUN.action === 'record' ? '<button type="button" class="btn btn-p" id="stoprec" data-do="stop-recording">' + STOP + 'Stop recording</button>'
            : '<button type="button" class="btn btn-s" data-do="stop-run">' + STOP + 'Stop</button>') + '</div>') +
      techDetails(false) + '</section>';
  } else {
    const o = RUN.outcome || {tone: 'info', title: '', say: ''};
    const ico = {ok: sv(P.check, 28, 2.6), info: PAUSE, warn: sv(P.alert, 26), bad: sv(P.alert, 26)}[o.tone];
    const key = r ? esc(keyOf(r)) : '';
    html = '<section class="card" aria-labelledby="r-title"><div class="outcome"><div class="icon ' + o.tone + '">' + ico + '</div>' +
      '<div class="text"><h1 id="r-title" tabindex="-1">' + esc(o.title) + '</h1>' + (o.say ? '<p id="statustext">' + esc(o.say) + '</p>' : '') + '</div>' +
      '<div class="row-actions">' + (r ? '<a class="btn btn-s" href="' + accountHash(r) + '">Back to ' + esc(RUN.provider) + '</a>' : '') +
      '<a class="btn btn-s" href="#/">All accounts</a></div></div>';
    if (SIGNIN_WAIT && SIGNIN_WAIT.app === RUN.app && SIGNIN_WAIT.account === RUN.account) {
      const next = RERUN[SIGNIN_WAIT.then.action][0];
      const instruction = SIGNIN_WAIT.instruction;
      const waiting = instruction
        ? esc(instruction) + ' ' + esc(next) + ' starts automatically once the page is ready.'
        : '<b>Waiting for you to sign in.</b> ' + esc(next) + ' starts by itself once you have, so there is no need to come back here.';
      html += '<div class="keepopen" id="r-waiting" role="status"><span class="spinner sm" aria-hidden="true"></span><p>' +
        waiting + '</p>' +
        '<button type="button" class="btn btn-s" data-do="stop-sign-in-wait">Stop waiting</button></div>';
    }
    if ((RUN.saved || []).length) {
      html += '<ul class="saved" aria-label="Saved this run">' + RUN.saved.slice(0, 50).map(n => '<li>' + sv(P.check, 16, 3) +
        '<span>' + esc(n) + '</span></li>').join('') + (RUN.saved.length > 50 ? '<li>and ' + (RUN.saved.length - 50) + ' more</li>' : '') + '</ul>';
    }
    if (r && RUN.savedIn) {
      html += '<div class="keepopen"><p>Saved to <span class="mono">' + esc(RUN.savedIn) + '</span></p>' +
        '<button type="button" class="btn btn-s" data-do="reveal" data-what="saved" data-key="' + key + '">' + sv(P.folder) + 'Open folder</button></div>';
    }
    if (r && (o.resume || o.recheck || o.signin || o.relist || o.rerun)) {
      // Signing in again comes first, unless the outcome knows the stop had
      // nothing to do with it (signin: false), a changed page or a slow one.
      const signFirst = o.signin !== false, then = signFirst ? '2' : '1';
      // Check again is this check again, over its own dates.
      const s = RUN.scope || {}, dates = (s.year ? ' data-year="' + esc(s.year) + '"' : '') +
        (s.start ? ' data-start="' + esc(s.start) + '"' : '') + (s.end ? ' data-end="' + esc(s.end) + '"' : '');
      html += '<ol class="nextsteps">' +
        // Somebody who has not signed in yet does that first, so it carries
        // the weight, and the run after it does not. The sign-in keeps the
        // run this page offers after it, for its own page to offer next
        // (signinThen), never Get new in its place.
        (signFirst ? '<li><div class="stepnum' + (o.first ? ' on' : '') + '">1</div><div class="body"><b>Sign in to ' + esc(RUN.provider) + (o.first ? '' : ' again') +
          '</b><span>' + (o.first ? 'In the window that opens. Leave it open while documents download' : 'In its window, or open a new one') + '</span></div>' +
        '<button type="button" class="btn ' + (o.first ? 'btn-p' : 'btn-s') + ' starts" data-do="run" data-action="login" data-key="' + key + '"' +
          ' data-then="1">Open sign-in window</button></li>' : '') +
        (o.resume ? '<li><div class="stepnum on">' + then + '</div><div class="body"><b>Continue where it stopped</b><span>Picks up what is left, without asking again for what is already saved</span></div>' +
          '<button type="button" class="btn btn-p starts" data-do="run" data-action="resume" data-key="' + key + '">' + PLAY + 'Continue</button></li>' : '') +
        (o.relist ? '<li><div class="stepnum on">' + then + '</div><div class="body"><b>Get new documents</b><span>Reads ' + esc(whose(RUN.provider)) +
          ' list again, then saves what you do not have yet</span></div>' +
          '<button type="button" class="btn btn-p starts" data-do="run" data-action="all" data-key="' + key + '">' + PLAY +
          'Get new documents</button></li>' : '') +
        (o.recheck ? '<li><div class="stepnum on">' + then + '</div><div class="body"><b>Check again</b><span>Lists what ' + esc(RUN.provider) +
          ' has once more. Nothing is downloaded</span></div><button type="button" class="btn btn-p starts" data-do="run" data-action="discover"' +
          dates + ' data-key="' + key + '">Check again</button></li>' : '') +
        (o.rerun ? rerunStep(RUN, key, then, o.first) : '') + '</ol>';
    }
    if (r && o.support) {
      // A stop PaperPull may have to fix says to make a support report, and
      // this page has no More menu, so the way to one is here.
      html += '<div class="keepopen"><p>A support report reads ' + esc(whose(RUN.provider)) + ' page and saves a file with no ' +
        'account details, to send with a problem report.</p><button type="button" class="btn btn-s starts" data-do="support" data-key="' +
        key + '">' + sv(P.report) + 'Make a support report</button></div>';
    }
    if (r && ['diagnose', 'record'].includes(RUN.action) && (o.clean || o.report)) {
      // The server's folder is on the server, so the file comes to the browser.
      const recording = RUN.action === 'record';
      html += '<div class="keepopen"><p>' + (recording ? 'Remove or hide anything private before you attach the recording.'
        : 'The file holds counts and page states, never text from your account.') + '</p>' +
        (SERVER ? '<button type="button" class="btn btn-s" data-do="report-download" data-key="' + key + '" data-action="' +
          esc(RUN.action) + '">' + sv(P.download) + 'Download the file to attach</button>'
          : '<button type="button" class="btn btn-s" data-do="report-reveal" data-kind="' + esc(RUN.action) + '" data-key="' + key + '">' +
            sv(P.folder) + 'Show the file</button>') + reportLink(r) + '</div>';
    }
    html += techDetails(!o.clean && !RUN.failure) + '</section>';
    if (o.attention && r) {
      const folder = !SERVER && !inSample() && (o.aside || !o.names);
      // On the server what was set aside comes to the browser in one zip.
      const aside = SERVER && o.aside;
      html += '<section class="callout warn" style="margin-top:20px"><div class="text"><h2>' +
        (o.names && !o.aside ? 'Some receipts need a better name' : 'Some documents need a look') + '</h2>' +
        '<p>' + esc(o.say) + '</p>' + (o.names || folder || aside ? '<div class="row-actions">' +
        (o.names ? '<button type="button" class="btn btn-s" data-do="review" data-key="' + key + '">' + sv(P.tag) +
          'Review names</button>' : '') +
        (folder ? '<button type="button" class="btn btn-s" data-do="reveal" data-what="' + (o.aside ? 'aside' : 'records') +
          '" data-key="' + key + '">' + sv(P.folder) + (o.aside ? 'Open what was set aside' : 'Open ' + esc(whose(RUN.provider)) + ' folder') +
          '</button>' : '') +
        (aside ? '<button type="button" class="btn btn-s" data-do="aside-download" data-key="' + key + '">' +
          sv(P.download) + 'Download what was set aside</button>' : '') + '</div>' : '') + '</div></section>';
    }
    if (RUN.failure) {
      html += '<section class="callout plain" id="failnote" style="margin-top:20px">' + sv(P.report, 22) + '<div class="text">' +
        '<h2>A file about what went wrong</h2><p>This run wrote a file about what went wrong. It holds counts and page states, ' +
        'never text from your account. Read it, then attach it to a problem report.</p>' +
        '<div class="row-actions"><button type="button" class="btn btn-s" id="failreveal" data-do="failure">' +
        (SERVER ? 'Download the file to attach' : 'Show the file to attach') + '</button>' + (r ? reportLink(r) : '') +
        '</div></div></section>';
    }
  }
  html += queueHeld();
  body.innerHTML = html;
  if (RUN.action === 'record' && RUN.state === 'running') paintRecordingStop();
  lockStarts();
}
function techDetails(open) {
  return '<details class="tech"' + (open ? ' open' : '') + '><summary>Technical details <span>· ' +
    many(RUN.lines.length, 'line') + '</span></summary><pre class="log" id="console">' + esc(RUN.lines.join('\n')) + '</pre></details>';
}
function paintRunLive() {
  if (VIEW !== 'run' || RUN.state !== 'running') return;
  const st = $('r-state'), bar = $('r-bar'), now = $('r-now'), con = $('console');
  if (st) st.textContent = runStateText();
  if (bar) { bar.classList.toggle('indeterminate', !RUN.total); bar.firstChild.style.width = runPercent() + '%'; }
  if (now) now.textContent = RUN.now;
  if (con) {
    const stick = con.scrollTop + con.clientHeight >= con.scrollHeight - 8;
    con.textContent = RUN.lines.join('\n');
    if (stick) con.scrollTop = con.scrollHeight;
    const sum = con.parentNode.querySelector('summary span');
    if (sum) sum.textContent = '· ' + many(RUN.lines.length, 'line');
  }
}
function renderRunbar() {
  paintTitle();
  const running = RUN.state === 'running', show = (running || Boolean(SIGNIN_WAIT)) && VIEW !== 'run';
  $('runbar').hidden = !show;
  if (!show) return;
  $('rb-what').textContent = RUN.provider + (RUN.who ? ' · ' + RUN.who : '');
  $('rb-state').textContent = running ? (RUN.again ? 'Restoring' : ACTION_WORDS[RUN.action]) + ' · ' + runStateText()
    : 'Waiting for you to sign in';
  const bar = $('rb-bar');
  bar.classList.toggle('indeterminate', !running || !RUN.total);
  bar.firstChild.style.width = (running ? runPercent() : 0) + '%';
}

// -- a round of runs, Get new for all -----------------------------------------------
let QUEUE = null;
function startQueue() {
  // With no dates. The summary's buttons are for getting what's new, so a gap
  // row runs its whole list, the only run that can say no run fills the gap
  // (#149). Only the row's own Look for them looks in the gap's dates.
  const items = queueTargets().map(r => ({
    key: keyOf(r), provider: r.provider + (whoOf(r) ? ' (' + whoOf(r) + ')' : ''),
    action: continues(r) ? 'resume' : 'all', scope: {year: '', start: '', end: ''}, said: ''}));
  if (!items.length) return;
  QUEUE = {items, i: 0, held: false, finished: false, started: false};
  queueRun();
}
function queueRun() {
  if (!QUEUE) return;
  QUEUE.held = false;
  while (QUEUE.i < QUEUE.items.length && !rowByKey(QUEUE.items[QUEUE.i].key)) {
    QUEUE.items[QUEUE.i].said = 'gone';
    QUEUE.i++;
  }
  if (QUEUE.i >= QUEUE.items.length) { QUEUE.finished = true; renderRun(); return; }
  const it = QUEUE.items[QUEUE.i];
  // Another run started in the moment before this one could, and only
  // one goes at a time, so the round waits for the person instead of
  // saying the next starts on its own when it never would.
  // The first run of the round opens the Run page. The rest stay put, so
  // somebody reading another page meanwhile is not pulled back at each one,
  // and the bar at the bottom carries the progress.
  if (startRun(rowByKey(it.key), it.action, {scope: it.scope, queue: true, stay: QUEUE.started})) {
    QUEUE.started = true;
  } else {
    QUEUE.held = true;
    renderAll();
  }
}
function queueStep() {
  const it = QUEUE.items[QUEUE.i];
  const o = RUN.outcome || {};
  it.title = o.title;
  if (o.clean) {
    it.said = o.attention ? 'held' : 'done';
    QUEUE.i++;
    if (QUEUE.i >= QUEUE.items.length) QUEUE.finished = true;
    else setTimeout(queueRun, 800);
  } else {
    it.said = 'held';
    QUEUE.held = true;
    // A Continue with nothing more to carry on with would only stop the same
    // way again, so trying it again reads the list, with no dates set (#124).
    // What the pause says follows this run, so a retry that stops for a
    // sign-in says that.
    it.relist = Boolean(o.relist);
    if (o.relist) Object.assign(it, {action: 'all', scope: {year: '', start: '', end: ''}});
  }
}
function renderQueueList() {
  const list = $('r-queue');
  if (!QUEUE) { list.hidden = true; return; }
  list.hidden = false;
  list.innerHTML = QUEUE.items.map((it, i) => {
    const cls = i === QUEUE.i && !QUEUE.finished ? (QUEUE.held ? 'held' : 'now') : it.said === 'done' ? 'done' : it.said === 'held' ? 'held' : '';
    return '<li class="' + cls + '">' + (i + 1) + '. ' + esc(it.provider) + '</li>';
  }).join('');
}
function queueHeld() {
  if (!QUEUE) return '';
  if (QUEUE.finished) {
    // One line each, in what the run itself came to, so a run that saved
    // four documents and set one aside reads as that, not as one of the
    // few that did not finish.
    const each = QUEUE.items.map(it => {
      const r = rowByKey(it.key);
      const said = it.said === 'skipped' ? 'Skipped' : it.said === 'gone' ? 'No longer in PaperPull' : it.title;
      return '<li>' + (r ? '<a href="' + accountHash(r) + '">' + esc(it.provider) + '</a>' : esc(it.provider)) + ': ' + esc(said) + '</li>';
    }).join('');
    return '<section class="callout info" style="margin-top:20px"><div class="text"><h2>The round is done</h2>' +
      '<ul class="roundend">' + each + '</ul><div class="row-actions">' +
      '<a class="btn btn-s" href="#/" data-do="queue-end">All accounts</a></div></div></section>';
  }
  if (!QUEUE.held) return '<p class="hint" style="margin-top:12px">' + esc('Account ' + (QUEUE.i + 1) + ' of ' + QUEUE.items.length +
    '. The next starts on its own when this one finishes.') + '</p>';
  const it = QUEUE.items[QUEUE.i];
  return '<section class="callout warn" style="margin-top:20px"><div class="text"><h2>Paused at ' + esc(it.provider) + '</h2>' +
    '<p>' + esc(it.relist ? 'This one stopped before it read its whole list, so the rest wait for you. ' +
      'Try it again to read the list, or skip to the next.' :
      'This one did not finish, so the rest wait for you. Sign in again and try it once more, or skip to the next.') + '</p>' +
    '<div class="row-actions"><button type="button" class="btn btn-s starts" data-do="run" data-action="login" data-key="' + esc(it.key) +
    '">Open sign-in window</button><button type="button" class="btn btn-p starts" data-do="queue-retry">Try it again</button>' +
    '<button type="button" class="btn btn-s starts" data-do="queue-skip">Skip to the next</button>' +
    '<button type="button" class="link" data-do="queue-end">Stop the round</button></div></div></section>';
}

// -- dialogs ----------------------------------------------------------------------
let DLG_ROW = null;
function openRestore(r) {
  if (SERVER || inSample()) return;
  DLG_ROW = r;
  $('rs-title').textContent = 'Restore deleted files from ' + r.provider;
  $('rs-year').innerHTML = yearOptions(new Date().getFullYear() - 1);
  for (const el of document.querySelectorAll('input[name=rsby]')) el.checked = el.value === 'year';
  for (const el of document.querySelectorAll('input[name=rshow]')) el.checked = el.value === 'all';
  $('rs-start').value = ''; $('rs-end').value = '';
  $('rs-err').hidden = true;
  rsBy();
  $('dlg-restore').showModal();
}
function rsBy() {
  const by = document.querySelector('input[name=rsby]:checked').value;
  $('rs-yearbox').hidden = by !== 'year';
  $('rs-range').hidden = by !== 'range';
  rsLabel();
}
function rsScope() {
  const by = document.querySelector('input[name=rsby]:checked').value;
  return by === 'year' ? {year: $('rs-year').value, start: '', end: ''} : {year: '', start: $('rs-start').value, end: $('rs-end').value};
}
function rsLabel() {
  const s = rsScope();
  $('rs-go').textContent = 'Restore missing files' + (s.year ? ' from ' + s.year : '');
}
function rsGo() {
  const s = rsScope(), how = document.querySelector('input[name=rshow]:checked').value;
  const err = $('rs-err');
  if (!againScoped(s)) { err.textContent = 'Choose a year, or both a From and a To date.'; err.hidden = false; return; }
  if (s.start && s.end && s.start > s.end) { err.textContent = 'The From date is after the To date.'; err.hidden = false; return; }
  // Closed only once the run has started, so a refusal is said here.
  if (!startRun(DLG_ROW, how, {scope: s, redownload: true})) {
    err.textContent = 'Wait for the run going now to finish first.'; err.hidden = false; return;
  }
  $('dlg-restore').close();
}
function openPerson(r) {
  DLG_ROW = r;
  $('ps-title').textContent = 'Add another person to ' + r.provider;
  $('ps-label').value = ''; $('ps-owner').value = ''; $('ps-err').hidden = true;
  $('dlg-person').showModal();
}
async function psGo() {
  const label = $('ps-label').value.trim(), owner = $('ps-owner').value.trim(), err = $('ps-err');
  if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(label)) {
    err.textContent = 'Use lowercase letters, digits, - or _, starting with a letter or digit.'; err.hidden = false; return;
  }
  let d;
  try { d = await postJSON('/api/account', {app: DLG_ROW.app, label, owner}); }
  catch (e) { err.textContent = e.message; err.hidden = false; return; }
  $('dlg-person').close();
  // The whole list again, so the new person is in every list the page
  // keeps, the renames File names offers among them.
  await load();
  const r = rowFor(DLG_ROW.app, d.account);
  location.hash = r ? accountHash(r) : '#/';
  notice('Added ' + (d.owner || d.account) + ' to ' + DLG_ROW.provider + '. Their documents go to ' + d.output_dir +
    '. Open the sign-in window and sign in as them, then get new documents.', 'ok');
}
function openOwner(r) {
  DLG_ROW = r;
  $('on-title').textContent = 'Name on ' + r.provider + (whoOf(r) && r.account !== 'primary' ? ' (' + whoOf(r) + ')' : '');
  $('on-owner').value = r.owner || '';
  $('on-err').hidden = true;
  $('dlg-owner').showModal();
}
async function onGo() {
  const r = DLG_ROW, err = $('on-err');
  let d;
  try { d = await postJSON('/api/account/owner', {app: r.app, account: r.account, owner: $('on-owner').value}); }
  catch (e) { err.textContent = e.message; err.hidden = false; return; }
  $('dlg-owner').close();
  await loadAccounts();
  renderAll();
  notice(d.owner ? 'The name on ' + r.provider + ' is now ' + d.owner + '.' : 'The name on ' + r.provider + ' is cleared.', 'ok');
}
function openRemove(r) {
  DLG_ROW = r;
  const people = (ROWS || []).filter(x => x.app === r.app).length;
  $('rm-title').textContent = 'Remove ' + r.provider + ' from PaperPull?';
  $('rm-lead').textContent = r.provider + ' will no longer appear in Accounts' + (people > 1 ? ', for all ' + people + ' people on it.' : '.');
  $('rm-err').hidden = true;
  $('dlg-remove').showModal();
}
async function rmGo() {
  let d;
  // Named now, since another dialog could change DLG_ROW while this waits.
  const removed = DLG_ROW.provider;
  try { d = await postJSON('/api/remove', {app: DLG_ROW.app}); }
  catch (e) { $('rm-err').textContent = e.message; $('rm-err').hidden = false; return; }
  $('dlg-remove').close();
  const kept = [];
  if (d.pdfs) kept.push(many(d.pdfs, 'PDF'));
  if (d.history) kept.push('a history of ' + many(d.history, 'document'));
  if (d.profile) kept.push('a signed-in browser profile');
  await load();
  location.hash = '#/';
  notice('Removed ' + removed + '. Its folder is now at ' + d.moved_to + (kept.length ? ', still holding ' + kept.join(', ') : '') +
    '. Nothing was deleted, and moving the folder back brings it back.', 'ok');
}
const NO_PROPOSED_CHANGES = 'No changes proposed.';
let RN_PREVIEWED = false;
function openRename(r) {
  DLG_ROW = r;
  RN_PREVIEWED = false;
  $('rn-title').textContent = 'Rename existing files from ' + r.provider;
  $('rn-log').hidden = true; $('rn-log').textContent = '';
  $('rn-apply').disabled = true; $('rn-prev').disabled = false;
  $('rn-state').textContent = '';
  $('dlg-rename').showModal();
}
function rnRun(apply) {
  if (apply && !RN_PREVIEWED) return;
  $('rn-state').textContent = apply ? 'Renaming…' : 'Previewing…';
  $('rn-prev').disabled = true; $('rn-apply').disabled = true;
  const started = startRun(DLG_ROW, apply ? 'rename_apply' : 'rename', {stay: true, sink: 'rn-log', onDone: code => {
    if (code !== '0') { $('rn-state').textContent = 'That did not finish. The list below says why.'; $('rn-prev').disabled = false; return; }
    if (apply) { $('rn-state').textContent = 'Renamed. The list below names each file.'; return; }
    RN_PREVIEWED = !RUN.lines.includes(NO_PROPOSED_CHANGES);
    $('rn-apply').disabled = !RN_PREVIEWED; $('rn-prev').disabled = false;
    $('rn-state').textContent = RN_PREVIEWED
      ? 'Preview done. Nothing has been changed. Read it below, then rename.' : NO_PROPOSED_CHANGES;
  }});
  if (!started) {
    $('rn-state').textContent = 'Wait for the run going now to finish first.';
    $('rn-prev').disabled = false; $('rn-apply').disabled = !RN_PREVIEWED;
  }
}

// Review Names. The receipts the app was unsure how to name are listed by
// the app itself (/api/review-names), a person types a better summary for
// any of them, and the app renames those (/api/review-names/apply). A blank
// box keeps its name, as Enter does in the console version.
let RV = null;
function openReview(r) {
  DLG_ROW = r;
  RV = {row: r, receipts: []};
  $('rv-title').textContent = 'Review names from ' + r.provider;
  $('rv-list').innerHTML = ''; $('rv-list').hidden = true;
  $('rv-log').hidden = true; $('rv-log').textContent = '';
  $('rv-go').disabled = true;
  $('rv-paperless').hidden = !(SERVER && META.server && META.server.paperless);
  $('dlg-review').showModal();
  rvLoad('');
}
async function rvLoad(before) {
  const rv = RV;
  $('rv-state').textContent = before + 'Finding the receipts to review…';
  let d;
  try { d = await postJSON('/api/review-names', {app: rv.row.app, account: rv.row.account}); }
  catch (e) { if (RV === rv) $('rv-state').textContent = before + e.message; return; }
  if (RV !== rv) return;
  rv.receipts = Array.isArray(d.receipts) ? d.receipts : [];
  // What the app said about rows it left out, without its own count line,
  // which reads "1 receipt needs review." for one (core renaming.review_names).
  const said = (d.said || []).filter(t => !/needs? review\.$|need name review\.$/.test(t)).join(' ');
  const n = rv.receipts.length;
  $('rv-state').textContent = before + (n ? many(n, 'receipt') + ' waiting for a better name.'
    : 'No receipts are waiting for a better name.') + (said ? ' ' + said : '');
  $('rv-list').innerHTML = rv.receipts.map((x, i) => {
    const items = Array.isArray(x.items) ? x.items.filter(Boolean) : [];
    const head = [x.date, x.number ? '#' + x.number : ''].filter(Boolean).join(' · ');
    return '<div class="rv-item"><div class="rv-file">' + esc(x.file || '') + '</div>' +
      '<div class="hint">' + esc(head) + (items.length ? ' · ' + esc(items.join('; ')) : '') + '</div>' +
      '<input type="text" autocomplete="off" maxlength="120" data-i="' + i + '" placeholder="Leave blank to keep this name" ' +
      'aria-label="' + esc('New summary for ' + (x.file || 'this receipt')) + '"></div>';
  }).join('');
  $('rv-list').hidden = !n;
  $('rv-go').disabled = !n;
}
// How many receipts a review's output says it renamed. It ends with code 0
// when it renamed none, every name having gone stale or failed, so the
// output is what tells.
function rvRenamed(lines) {
  return (lines || []).filter(t => /^\s*Renamed (->|to) /.test(t)).length;
}
// Words that ask to keep a name, never a new one. The box once read
// "Keep this name", and typed in it renamed receipts "Keep This Name". The
// same list as KEEP_WORDS in core renaming.py, which reads them again.
const KEEP_WORDS = new Set(['keep', 'keep it', 'keep this', 'keep name', 'keep the name', 'keep this name',
  'keep its name', 'keep same', 'keep the same', 'keep the same name', 'same',
  'same name', 'the same', 'no change', 'unchanged', 'leave it', 'leave as is',
  'leave blank', 'leave it blank', 'leave blank to keep this name']);
function keepsName(text) {
  return KEEP_WORDS.has(String(text || '').toLowerCase().replace(/[^a-z ]+/g, ' ').split(/\s+/).filter(Boolean).join(' '));
}
function rvAnswers() {
  return [...$('rv-list').querySelectorAll('input[data-i]')].map(inp => {
    const x = RV.receipts[+inp.dataset.i];
    return {id: String(x.id || ''), number: String(x.number || ''), summary: inp.value.trim()};
  }).filter(a => a.id && a.summary && !keepsName(a.summary));
}
function rvGo() {
  if (!RV) return;
  const answers = rvAnswers();
  if (!answers.length) { $('rv-state').textContent = 'Type a new summary for at least one receipt first.'; return; }
  $('rv-go').disabled = true;
  $('rv-state').textContent = 'Renaming…';
  const rv = RV;
  const started = startRun(rv.row, 'review_names', {stay: true, sink: 'rv-log', review: answers, onDone: code => {
    if (RV !== rv) return;
    if (code !== '0') {
      $('rv-state').textContent = 'That did not finish. The list below says why.';
      $('rv-go').disabled = false;
      return;
    }
    const n = rvRenamed(RUN.lines);
    rvLoad(n ? 'Renamed ' + many(n, 'receipt') + '. The list below names each file. '
      : 'Nothing was renamed. The list below says why. ');
  }});
  if (!started) { $('rv-state').textContent = 'Wait for the run going now to finish first.'; $('rv-go').disabled = false; }
}
// Enter in a box goes to the next one. In a form of method dialog it would
// close the dialog, and everything typed with it.
document.addEventListener('keydown', e => {
  if (e.key !== 'Enter' || !e.target.closest || !e.target.closest('#rv-list')) return;
  e.preventDefault();
  const boxes = [...$('rv-list').querySelectorAll('input[data-i]')];
  const next = boxes[boxes.indexOf(e.target) + 1];
  (next || $('rv-go')).focus();
});

// -- the server's sign-in window ---------------------------------------------------
function openDock(provider) {
  if (!SERVER) return;
  $('dock-title').textContent = provider ? provider + ' sign-in window' : 'Sign-in window';
  $('dock-say').textContent = 'Sign in below the way you would on ' + (provider ? whose(provider) : "the provider's") +
    ' own site. Your password goes to the provider, never to PaperPull. Stay signed in, since runs use this window.';
  // Opened again unless noVNC shows the screen now, since one that closed
  // after going unused asks for the password once its page is opened.
  const frame = $('dockframe');
  let live = false;
  try { live = frame.contentDocument.documentElement.classList.contains('noVNC_connected'); } catch (e) { live = false; }
  if (!live) {
    frame.src = '/screen/novnc/vnc.html?autoconnect=1&reconnect=1&resize=scale&path=screen/websockify';
  }
  document.body.classList.add('docked');
  $('dock').querySelector('[data-do=dock-close]').focus();
}
function closeDock() { document.body.classList.remove('docked'); }

// -- choosing providers, first and later --------------------------------------------
const W = {step: 1, add: false, picked: new Set(), group: 'all', search: '', country: null, stores: {}};
// The country of this computer's language setting, "DE" for de-DE and for a
// bare "de", or "" when there is none to read. PaperPull Server's browser
// can be anywhere, so it starts on every country.
function homeRegion() {
  if (SERVER) return '';
  try { return (new Intl.Locale(navigator.language || '').maximize().region || '').toUpperCase(); }
  catch (e) { return ''; }
}
// The list starts on the home country only when some provider is for that
// one country alone, so a language setting of a country with no provider
// of its own (en-GB on a US account, say) never hides a person's own.
function startingCountry(all) {
  const home = homeRegion();
  return home && all.some(p => (p.countries || []).length === 1 && p.countries[0] === home) ? home : 'all';
}
// Shown under a country when it is for that country, or for every country,
// a service with one site worldwide.
const forCountry = (p, c) => c === 'all' || (p.countries || []).includes(c) || p.may_work_elsewhere;
// The groups in gui/providers.json, in the order the chips show them.
const GROUP_ORDER = ['banks', 'shopping', 'bills', 'pay', 'investing', 'loans', 'insurance'];
// What the welcome's first step says of the folder typed, on Continue,
// before the person chooses providers for it. What is wrong with it is said
// under the field it is about, rather than at Set up two steps on. So are
// the providers already set up there, which they can open instead of
// choosing again, and a sync service it sits inside, said once, after
// which Continue goes on.
const ROOTCHECK = {root: '', warned: false};
function rootSay(text, warn) {
  $('rootcheck').textContent = text;
  $('rootcheck').hidden = !text;
  $('rootcheck').classList.toggle('warn', Boolean(warn));
}
async function rootChecked() {
  const typed = $('newroot').value.trim();
  if (typed !== ROOTCHECK.root) Object.assign(ROOTCHECK, {root: typed, warned: false});
  let d;
  try { d = await postJSON('/api/root/check', {root: typed}); }
  catch (e) { return true; }  // Set up checks again, and says it there.
  $('w-useroot').hidden = true;
  if (!d.ok) { rootSay(d.problem, true); $('newroot').focus(); return false; }
  if (d.found_count && !W.add) {
    rootSay('Found ' + many(d.found_count, 'provider') + ' already set up here (' + d.found.join(', ') +
      (d.found_count > d.found.length ? ' and more' : '') + '). Open Accounts to use ' + (d.found_count === 1 ? 'it' : 'them') + ', or continue to add more.', false);
    $('w-useroot').hidden = false;
    if (!ROOTCHECK.warned) { ROOTCHECK.warned = true; return false; }
  } else if (d.synced_by) {
    rootSay('This folder is in ' + d.synced_by + '. It will hold each provider\'s sign-in, which should stay on this ' +
      'computer. Choose a folder outside ' + d.synced_by + ', or press Continue to use it anyway.', true);
    if (!ROOTCHECK.warned) { ROOTCHECK.warned = true; $('w-next1').textContent = 'Continue anyway'; return false; }
  } else rootSay('', false);
  return true;
}
// Use a folder that already holds providers as the PaperPull folder, and
// go to them, rather than choose providers again for it.
async function useFoundRoot() {
  try { await postJSON('/api/root', {root: $('newroot').value.trim()}); }
  catch (e) { rootSay(e.message, true); return; }
  await load();
  location.hash = '#/';
}
async function openWelcome(add) {
  W.add = add;
  $('newroot').oninput = () => { rootSay('', false); $('w-useroot').hidden = true; $('w-next1').textContent = 'Continue'; };
  W.step = add ? 2 : W.step || 1;
  if (!add) W.picked = W.picked || new Set();
  if (add) W.picked = new Set();
  $('w-aside').hidden = add;
  $('existinglink').hidden = SERVER;
  $('movelink').hidden = inSample();
  // A copied PaperPull folder brings everything, and typed above it finds
  // its providers. PaperPull Server's folder is its data folder, so there
  // the file is the way in.
  $('movesay').textContent = (SERVER || UBUNTU)
    ? 'On the old computer, use Export history in Settings. Import that file here, and nothing you already have downloads again.'
    : 'Copy your PaperPull folder from the old computer, then type where it is above, and PaperPull finds its providers. ' +
      'No folder to copy? Import a history file, which brings what was downloaded but not the PDFs.';
  if (!PROVIDERS || add) {
    try { PROVIDERS = await getJSON('/api/providers'); } catch (e) { PROVIDERS = {providers: [], templates: false}; }
  }
  if (!$('newroot').value) $('newroot').value = (add ? META.apps_root : PROVIDERS.suggested_root) || '';
  if (add) $('newroot').value = META.apps_root || '';
  if (UBUNTU) {
    $('newroot').readOnly = true;
    $('existinglink').hidden = true;
    $('newrootlabel').textContent = 'Provider settings and history';
    $('rootsay').textContent = 'Documents go to ' + (META.documents_root || 'the Documents folder') +
      '. To choose another folder, open Settings and look for Documents folder.';
  }
  if (SERVER) {
    $('newroot').readOnly = true;
    $('serverroot').hidden = false; $('rootsay').hidden = true;
    $('newrootlabel').textContent = 'Your PaperPull folder';
  }
  wShow();
  renderTiles();
}
function wShow() {
  for (const n of [1, 2, 3]) $('w-step' + n).hidden = W.step !== n;
  const names = W.add ? ['Choose providers', 'Your name'] : ['Where to save', 'Choose providers', 'Your name'];
  const at = W.add ? W.step - 1 : W.step;
  $('w-stepper').innerHTML = names.map((t, i) => (i ? '<li class="line" aria-hidden="true"></li>' : '') +
    '<li' + (i + 1 === at ? ' aria-current="step"' : i + 1 < at ? ' class="done"' : '') + '><span class="n">' +
    (i + 1 < at ? sv(P.check, 14, 3) : i + 1) + '</span><b>' + esc(t) + '</b></li>').join('');
  $('w-title2').textContent = W.add ? 'Add providers' : 'Which providers do you use?';
  const n = W.picked.size;
  $('w-create').textContent = 'Set up' + (n ? ' ' + many(n, 'provider') : '');
  if (W.step === 3) renderStores();
}
// A provider with a store per country, Amazon, asks which store, since an
// order is only on the store it was placed on. The list leaves out the
// stores already set up and starts on the home country's store.
function storeChoices(p) {
  const done = new Set(p.stores_set_up || []);
  return (p.stores || []).filter(s => !done.has(s.site));
}
function startingStore(p, choices) {
  const home = homeRegion();
  const pick = choices.find(s => s.country === home) || choices.find(s => s.site === p.store_default) || choices[0];
  return pick ? pick.site : '';
}
function renderStores() {
  const box = $('w-stores');
  const asks = (PROVIDERS.providers || []).filter(p => W.picked.has(p.slug) && storeChoices(p).length);
  box.hidden = !asks.length;
  box.innerHTML = asks.map(p => {
    const choices = storeChoices(p);
    if (!choices.some(s => s.site === W.stores[p.slug])) W.stores[p.slug] = startingStore(p, choices);
    return '<label class="field" for="w-store-' + esc(p.slug) + '">Which ' + esc(p.provider) + ' store?</label>' +
      '<select id="w-store-' + esc(p.slug) + '" data-store-for="' + esc(p.slug) + '">' + choices.map(s =>
        '<option value="' + esc(s.site) + '"' + (s.site === W.stores[p.slug] ? ' selected' : '') + '>' + esc(s.name) + '</option>').join('') +
      '</select><p class="hint">An order is only on the store it was placed on. For a second store, add ' +
      esc(p.provider) + ' again once this one is set up.</p>';
  }).join('');
}
function renderTiles() {
  const box = $('providers');
  if (!PROVIDERS || !PROVIDERS.templates) { box.textContent = 'This copy of PaperPull has no providers to choose from. Download it again from paperpull.net.'; return; }
  const all = PROVIDERS.providers.filter(p => !W.add || !p.installed);
  if (!all.length) { box.textContent = 'Every provider is already set up.'; return; }
  // Countries first, every one some provider is for, by name.
  const names = {};
  for (const p of all) (p.countries || []).forEach((c, i) => { names[c] = (p.country_names || [])[i] || c; });
  if (W.country === null || (W.country !== 'all' && !names[W.country])) W.country = startingCountry(all);
  const inCountry = all.filter(p => forCountry(p, W.country));
  $('w-countries').hidden = Object.keys(names).length < 2;
  $('w-countries').innerHTML = '<button type="button" class="fchip" data-do="w-country" data-country="all" aria-pressed="' +
    (W.country === 'all') + '">All countries</button>' + Object.entries(names).sort((a, b) => a[1].localeCompare(b[1])).map(([c, name]) =>
    '<button type="button" class="fchip" data-do="w-country" data-country="' + esc(c) + '" aria-pressed="' + (W.country === c) + '">' +
    esc(name) + ' ' + all.filter(p => forCountry(p, c)).length + '</button>').join('');
  const groups = {};
  for (const g of GROUP_ORDER) for (const p of inCountry) if (p.group === g) groups[g] = p.category || g;
  for (const p of inCountry) if (p.group && !groups[p.group]) groups[p.group] = p.category || p.group;
  if (W.group !== 'all' && !groups[W.group]) W.group = 'all';
  $('w-groups').innerHTML = '<button type="button" class="fchip" data-do="w-group" data-group="all" aria-pressed="' + (W.group === 'all') + '">All ' +
    inCountry.length + '</button>' + Object.entries(groups).map(([g, name]) => '<button type="button" class="fchip" data-do="w-group" data-group="' +
    esc(g) + '" aria-pressed="' + (W.group === g) + '">' + esc(name) + '</button>').join('');
  const q = W.search.trim().toLowerCase();
  // A search finds a provider in any country, so one is never lost behind
  // the country chosen.
  const shown = (q ? all : inCountry).filter(p => (W.group === 'all' || p.group === W.group) &&
    (!q || [p.provider, p.slug, p.documents, p.category, ...(p.country_names || [])].some(t => String(t || '').toLowerCase().includes(q))));
  // Under one country, its own providers first, then those of several
  // countries, Amazon, then the services of one site worldwide built in
  // another country, each kept in the list's own order.
  const rank = p => p.may_work_elsewhere && !(p.countries || []).includes(W.country) ? 2
    : (p.countries || []).length > 1 ? 1 : 0;
  if (W.country !== 'all' && !q) shown.sort((a, b) => rank(a) - rank(b));
  box.innerHTML = shown.map(p => '<label class="ptile"><input type="checkbox" value="' + esc(p.slug) + '"' +
    (p.installed ? ' disabled checked' : W.picked.has(p.slug) ? ' checked' : '') + '>' +
    glyph(p.group) + '<span><b>' + esc(p.provider) + '</b>' +
    (p.country_label ? '<span class="where"' + ((p.country_names || []).length > 1 ? ' title="' + esc(p.country_names.join(', ')) + '"' : '') +
      '>' + esc(p.country_label) + '</span>' : '') +
    (p.documents ? '<span class="gets">' + esc(p.documents) + '</span>' : '') +
    ((p.stores_set_up || []).length ? '<span class="tag plain">Set up for ' + esc(p.stores_set_up.join(', ')) + '</span>' : '') +
    (p.tested === false ? '<span class="tag warn">Not tested on a real account yet</span>' : '') +
    (p.note ? '<span class="tag plain">' + esc(p.note) + '</span>' : '') +
    (p.installed ? '<span class="tag plain">Already set up</span>' : '') +
    '</span><span class="check" aria-hidden="true">' + sv(P.check, 12, 4) + '</span></label>').join('') ||
    '<p class="muted">No provider matches that. Try another word.</p>';
  $('w-count').textContent = shown.length === all.length ? many(all.length, 'provider') : 'Showing ' + shown.length + ' of ' + all.length;
  wPicked();
}
function wPicked() {
  const names = (PROVIDERS.providers || []).filter(p => W.picked.has(p.slug)).map(p => p.provider);
  $('w-picked-n').textContent = names.length ? names.length + ' chosen' : 'None chosen yet';
  $('w-picked').textContent = names.join(', ');
  $('w-next2').disabled = !names.length;
  wShow();
}
async function wCreate() {
  const root = $('newroot').value.trim();
  const picked = [...W.picked];
  const owner = $('owner').value.trim();
  $('newmsg').textContent = '';
  if (!root) { $('newmsg').textContent = 'Choose a folder first.'; return; }
  if (!picked.length) { $('newmsg').textContent = 'Choose at least one provider.'; return; }
  $('newmsg').textContent = 'Setting up…';
  const stores = {};
  for (const slug of picked) if (W.stores[slug]) stores[slug] = W.stores[slug];
  let r;
  try {
    r = await fetch('/api/create', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({root, providers: picked, owner, stores})});
  } catch (e) { $('newmsg').textContent = 'PaperPull is not answering. Check that it is still running, then reload this page.'; return; }
  let d = {};
  try { d = await r.json(); } catch (e) { /* not JSON */ }
  if (!r.ok) { $('newmsg').textContent = d.detail || 'That did not work, and PaperPull gave no reason. Reload the page and try again.'; return; }
  W.picked = new Set(); W.stores = {}; W.step = 1; $('owner').value = ''; $('newmsg').textContent = '';
  PROVIDERS_BEFORE = (PROVIDERS || {}).providers || [];
  PROVIDERS = null;
  await load();
  location.hash = '#/';
  const n = d.created.length;
  // A provider already set up, a store already read by a folder here say,
  // is said by name, never counted as set up.
  const nameOf = slug => ((PROVIDERS_BEFORE || []).find(p => p.slug === slug) || {provider: slug}).provider;
  const had = (d.existed || []).map(nameOf);
  const already = had.length ? had.join(', ') + (had.length === 1 ? ' was' : ' were') + ' already set up, so nothing was changed there. ' : '';
  if (!n) { notice(already || 'Nothing was set up.', 'ok'); return; }
  notice('Set up ' + many(n, 'provider') + ' in ' + d.root + '. ' + already +
    (d.owner ? 'Documents will be filed under ' + d.owner + '. ' : '') +
    'Next, press Sign in beside ' + (n === 1 ? 'it' : 'one of them') + '. A sign-in window opens for you to sign in there.', 'ok');
}

// -- asking for a provider or a feature ----------------------------------------------
// One sheet, whose answers start the matching form on GitHub, each answer
// under the id that form gives its field, so a request arrives filled in
// and sorted. A link the person follows and sends themselves: PaperPull
// holds no GitHub sign-in and posts nothing. ISSUES is the support
// report's, above.
const RQ_NEED = {provider: [['rq-provider', 'the provider'], ['rq-category', 'the kind of provider'], ['rq-documents', 'the documents you want']],
  feature: [['rq-title', 'a few words about it'], ['rq-area', 'the part of PaperPull'], ['rq-what', 'what it should do'],
            ['rq-why', 'what it would help you with'], ['rq-importance', 'how much it matters']]};
const rqKind = () => document.querySelector('input[name="rq-kind"]:checked').value;
const rqVal = id => $(id).value.trim();
function rqMachine() {
  if (SERVER) return 'PaperPull Server';
  const ua = navigator.userAgent;
  return /Mac/.test(ua) ? 'Mac' : /Windows/.test(ua) ? 'Windows' : 'Linux';
}
function requestUrl(kind) {
  const q = kind === 'provider'
    ? {template: 'provider-request.yml', title: '[Provider request] ' + rqVal('rq-provider'), provider: rqVal('rq-provider'),
       category: rqVal('rq-category'), url: rqSite(rqVal('rq-url')), documents: rqVal('rq-documents')}
    : {template: 'feature-request.yml', title: '[Feature] ' + rqVal('rq-title'), area: rqVal('rq-area'), what: rqVal('rq-what'),
       why: rqVal('rq-why'), importance: rqVal('rq-importance'), version: document.querySelector('.ver').textContent.replace(/^v/, ''),
       computer: rqMachine()};
  for (const k of Object.keys(q)) if (!q[k]) delete q[k];
  return ISSUES + '/new?' + new URLSearchParams(q);
}
function rqSay(text, field) {
  $('rq-err').textContent = text;
  $('rq-err').hidden = !text;
  if (field) { $(field).setAttribute('aria-invalid', 'true'); $(field).focus(); }
}
// The site of a sign-in address, its scheme and host and nothing after
// them, since the link carries it to GitHub as it opens, and a sign-in
// page's path or query can hold a username, an email or a token. '' for
// text that is not a web address or names a user.
function rqSite(text) {
  if (!text || /[@\s]/.test(text)) return '';
  let u;
  try { u = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(text) ? text : 'https://' + text); } catch (e) { return ''; }
  if (!/^https?:$/.test(u.protocol) || u.username || u.password || !/\.[a-z]{2,}$/i.test(u.hostname)) return '';
  return u.protocol + '//' + u.hostname;
}
function rqProblem(kind) {
  for (const id of Object.values(RQ_NEED).flat().map(f => f[0]).concat(['rq-url'])) $(id).removeAttribute('aria-invalid');
  const gap = RQ_NEED[kind].find(f => !rqVal(f[0]));
  if (gap) { rqSay('Add ' + gap[1] + ' first.', gap[0]); return true; }
  // A sign-in address is one a person may paste with their name in it.
  if (kind === 'provider' && rqVal('rq-url') && !rqSite(rqVal('rq-url'))) {
    rqSay('Enter just the web address, such as https://www.example.com. Never a username.', 'rq-url');
    return true;
  }
  rqSay('');
  return false;
}
// PaperPull may already read the provider being asked for.
function rqKnown() {
  const norm = t => String(t || '').toLowerCase().replace(/[^a-z0-9]/g, '');
  const typed = norm(rqVal('rq-provider'));
  const hit = typed && ((PROVIDERS && PROVIDERS.providers) || []).find(p => norm(p.provider) === typed || norm(p.slug) === typed);
  $('rq-known').textContent = !hit ? '' : hit.installed ? 'PaperPull already has ' + hit.provider + ' set up here, under Accounts.'
    : 'PaperPull already works with ' + hit.provider + '. Add it with Add a provider on Accounts.';
  $('rq-known').hidden = !hit;
}
function rqShowKind(kind) {
  document.querySelector('input[name="rq-kind"][value="' + kind + '"]').checked = true;
  $('rq-provider-fields').hidden = kind !== 'provider';
  $('rq-feature-fields').hidden = kind !== 'feature';
  rqSay('');
}
async function openRequest(kind, wanted) {
  for (const f of $('dlg-request').querySelectorAll('input[type=text], textarea, select')) { f.value = ''; f.removeAttribute('aria-invalid'); }
  $('rq-body').hidden = false; $('rq-done').hidden = true; $('rq-go').hidden = false; $('rq-cancel').textContent = 'Cancel';
  rqShowKind(kind || 'provider');
  $('rq-provider').value = wanted || '';
  $('dlg-request').showModal();
  $(kind === 'feature' ? 'rq-title' : 'rq-provider').focus();
  if (!PROVIDERS) { try { PROVIDERS = await getJSON('/api/providers'); } catch (e) { /* no check, the request still goes */ } }
  rqKnown();
}
$('dlg-request').addEventListener('change', e => { if (e.target.name === 'rq-kind') rqShowKind(e.target.value); });
$('rq-provider').addEventListener('input', rqKnown);
$('rq-form').addEventListener('submit', e => e.preventDefault());
// The link's own click, so the browser opens it as the person's own action.
$('rq-go').addEventListener('click', e => {
  const kind = rqKind();
  if (rqProblem(kind)) { e.preventDefault(); return; }
  $('rq-go').href = requestUrl(kind);
  setTimeout(() => { $('rq-body').hidden = true; $('rq-done').hidden = false; $('rq-go').hidden = true; $('rq-cancel').textContent = 'Done'; }, 0);
});

// -- moving to another computer (#67) ------------------------------------------------
// One box. On the welcome page of a new computer it brings a history file in,
// setting up what the file names. In Settings it writes one too.
// A history file brings what was downloaded, never the PDFs, and marks
// every one of them downloaded, so Get new never fetches them. Each place
// the move is offered says so, and on the desktop leads with copying the
// folders, which brings the PDFs too. A copied PaperPull folder works
// wherever it lands, since config.json names its folders relative to its
// own (output_dir ".", profile_dir "./browser-profile"). A documents folder
// does not. Each account's config names it by its full path (documents_dir),
// and so do the records of each document moved there, so it has to land at
// the same path, and so does a folder of one account's own.
const PDFS_STAY = () => 'The PDFs stay on the other computer' +
  (SERVER ? '.' : '. Copy them over, or use Restore deleted files under More to download them again.');
const HX_LEAD_WELCOME = () =>
  'Choose the history file you saved with Export history in Settings on your other computer. ' +
  'Each provider and person in it is set up here, and what they already downloaded is marked, so none ' +
  'of it downloads again. No sign-in comes with the file, so you sign in to each provider here. ' + PDFS_STAY();
const HX_LEAD_COPY = () =>
  'To move everything, your PDFs included, copy your PaperPull folder, ' + META.apps_root + ', to the new computer. ' +
  'There, type where it is in the welcome\'s first step, and PaperPull finds its providers. ' +
  (META.documents_root ? 'Copy your Documents folder, ' + META.documents_root + ', to the same place on the new ' +
    'computer, since PaperPull keeps its full path, then choose the Documents folder again here. ' : '') +
  'Any folder you chose for one account\'s documents goes to the same place too. ' +
  'Sign in to each provider once there, since a sign-in rarely survives a copy.';
const HX_LEAD_FILE =
  'No way to copy the folders? Export history saves a file that lists each provider and person here, their ' +
  'settings, and every document each one has already downloaded, so none of it downloads again where you ' +
  'import it. It holds no password, no sign-in and no PDF. It does hold document titles, order numbers, ' +
  'totals and the account holders\' names, so keep it as private as your documents.';
const HX_LEAD_STATUS =
  'Export history saves a file that lists each provider and person here, their settings, ' +
  'and every document each one has already downloaded. Import it on another computer, or ' +
  'on PaperPull Server, and nothing you already have is downloaded there again. It holds ' +
  'no password, no sign-in and no PDF. It does hold document titles, order numbers, totals ' +
  'and the account holders\' names, so keep it as private as your documents.';
const HX_PLAN = {'set up': 'set up here', 'add person': 'added here', 'fill in': 'already here'};
const HX_DONE = {'set up': 'set up', 'add person': 'added', 'fill in': 'filled in'};
let HX_FILE = '';
function placeMove(welcome) {
  (welcome ? $('setupmove') : $('stmove')).append($('movebox'));
  $('setupmove').hidden = !welcome;
  $('hxhead').textContent = welcome ? 'Import a history file' : 'Move to another computer';
  $('hxexportrow').hidden = welcome;
  // PaperPull Server keeps its folders in its data folder, so the file is
  // its way in, and its lead stays as it was.
  // At start, before META is read, the card is drawn again once Settings is.
  const copy = !welcome && !SERVER && Boolean(META) && !inSample();
  $('hxlead').textContent = welcome ? HX_LEAD_WELCOME() : copy ? HX_LEAD_COPY() : HX_LEAD_STATUS;
  $('hxfilelead').textContent = copy ? HX_LEAD_FILE : '';
  $('hxfilelead').hidden = !copy;
}
function hxWelcome() { return VIEW === 'welcome'; }
function hxReset() { HX_FILE = ''; $('hxfile').value = ''; $('hximport').hidden = true; }
async function exportHistory() {
  $('hxmsg').textContent = 'Writing the file…';
  let r;
  try { r = await fetch('/api/history/export'); }
  catch (e) { $('hxmsg').textContent = 'PaperPull is not answering. Check that it is still running, then reload this page.'; return; }
  if (!r.ok) {
    let d = {}; try { d = await r.json(); } catch (e) { /* not JSON */ }
    $('hxmsg').textContent = d.detail || 'That did not work, and PaperPull gave no reason. Reload the page and try again.'; return;
  }
  const blob = await r.blob();
  const named = /filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = named ? named[1] : 'PaperPull history.ppz';
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  $('hxmsg').textContent = 'Made ' + a.download + '. Once it is saved, keep it as private as your documents.';
}
async function hxPost(url) {
  const body = {file: HX_FILE, root: hxWelcome() ? $('newroot').value.trim() : ''};
  let r;
  try {
    r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  } catch (e) { $('hxmsg').textContent = 'PaperPull is not answering. Check that it is still running, then reload this page.'; return null; }
  let d = {}; try { d = await r.json(); } catch (e) { /* not JSON */ }
  if (!r.ok) { $('hxmsg').textContent = d.detail || 'That did not work, and PaperPull gave no reason. Reload the page and try again.'; return null; }
  return d;
}
function hxTable(d, done) {
  const why = r => (r.failed ? r.failed : r.action === 'skipped' ? 'skipped, ' + r.why : (done ? HX_DONE : HX_PLAN)[r.action]) +
    (r.note ? ' ' + r.note : '');
  const rows = d.rows.map(r =>
    '<tr><td>' + esc(r.provider) + '</td><td>' + esc(r.account === 'primary' ? '' : r.account) +
    '</td><td>' + esc(why(r)) + '</td><td class="num">' + r.records + '</td>' +
    '<td class="num">' + r.downloaded + '</td></tr>').join('');
  return '<table class="t"><thead><tr><th>Provider</th><th>Person</th><th>On this computer</th>' +
    '<th class="num">Documents</th><th class="num">Already downloaded</th></tr></thead><tbody>' + rows + '</tbody></table>';
}
function hxCounts(d) {
  const ok = d.rows.filter(r => r.action !== 'skipped' && !r.failed);
  const n = a => ok.filter(r => r.action === a).length;
  return {setUp: n('set up'), people: n('add person'), filled: n('fill in'),
          skipped: d.rows.length - ok.length,
          docs: ok.reduce((s, r) => s + r.downloaded, 0),
          changes: n('set up') + n('add person') + ok.reduce((s, r) => s + (r.new || 0) + (r.marked || 0), 0)};
}
function hxSaying(c, done) {
  const parts = [];
  if (c.setUp) parts.push((done ? 'set up ' : 'sets up ') + many(c.setUp, 'provider'));
  if (c.people) parts.push((done ? 'added ' : 'adds ') + many(c.people, 'person', 'people'));
  if (c.filled) parts.push((done ? 'added to ' : 'adds to ') + 'the history of ' + c.filled + ' already here');
  const said = parts.length > 1 ? parts.slice(0, -1).join(', ') + ' and ' + parts[parts.length - 1] : parts.join('');
  let s = (done ? 'Imported. It ' : 'Importing ') + said + '. ' + many(c.docs, 'document') +
    ' downloaded on the other computer ' + (done ? 'will' : 'would') + ' never be downloaded here again.';
  if (c.skipped) s += ' ' + many(c.skipped, 'line was', 'lines were') + ' skipped, as the table says.';
  return s;
}
async function planHistory() {
  const f = $('hxfile').files[0];
  HX_FILE = ''; $('hxplan').innerHTML = ''; $('hximport').hidden = true;
  $('hxmsg').textContent = '';
  if (!f) return;
  if (f.size > 12 * 1024 * 1024) { $('hxmsg').textContent = 'That file is too large to be a history file. Choose the .ppz file that Export history saved.'; return; }
  $('hxmsg').textContent = 'Reading the file…';
  try {
    const url = await new Promise((ok, no) => {
      const rd = new FileReader();
      rd.onload = () => ok(String(rd.result)); rd.onerror = () => no(rd.error);
      rd.readAsDataURL(f);
    });
    HX_FILE = url.slice(url.indexOf(',') + 1);
  } catch (e) { $('hxmsg').textContent = 'That file could not be read. Choose the .ppz file again, or export it again on the other computer.'; return; }
  const d = await hxPost('/api/history/plan');
  if (!d) return;
  const c = hxCounts(d);
  $('hxplan').innerHTML = hxTable(d, false);
  if (!c.setUp && !c.people && !c.filled) { $('hxmsg').textContent = 'Nothing in that file can be imported here, as the table says.'; return; }
  if (!c.changes) { $('hxmsg').textContent = 'Everything in that file is already here, so importing it would change nothing.'; return; }
  $('hxmsg').textContent = hxSaying(c, false) + ' Nothing is downloaded now. ' + PDFS_STAY();
  $('hximport').textContent = c.setUp || c.people ? 'Set up and import' : 'Import';
  $('hximport').hidden = false;
}
async function importHistory() {
  if (!HX_FILE) return;
  $('hximport').disabled = true;
  $('hxmsg').textContent = 'Importing…';
  const welcome = hxWelcome();
  const d = await hxPost('/api/history/import');
  $('hximport').disabled = false;
  if (!d) return;
  hxReset();
  const c = hxCounts(d);
  $('hxplan').innerHTML = hxTable(d, true);
  $('hxmsg').textContent = hxSaying(c, true);
  if (welcome) {
    placeMove(false);
    await load();
    location.hash = '#/';
    notice(hxSaying(c, true) + ' Nothing was downloaded, and no sign-in came with the file. Open each provider and sign in, ' +
      'and Get new then downloads only what is new. ' + PDFS_STAY(), 'ok');
  } else {
    // Providers set up by the import join every list, and a panel that
    // had none leaves its welcome.
    await load();
  }
}

// -- spreadsheets -------------------------------------------------------------------
// Which providers get a spreadsheet. Receipt archives have line items, so
// they are listed, each with its second-account folders folded in. Statement
// archives are not offered one, since they have documents, not purchases.
let XL_LOADED = false;
function openSheets() {
  if (!XL_LOADED) { loadExportProviders(); loadTransactionProviders(); }
}
async function loadExportProviders() {
  const sel = $('xlprovider'); sel.innerHTML = '';
  let d;
  try { d = await (await fetch('/api/export/providers')).json(); }
  catch (e) { d = {available: false, providers: []}; }
  XL_LOADED = true;
  const provs = (d.providers || []);
  sel.append(new Option('All receipt providers', ''));
  for (const p of provs) sel.append(new Option(p.provider, p.provider));
  $('xlnote').textContent = provs.length
    ? 'From your receipts at ' + provs.map(p => p.provider).join(', ') + '. Statements have no items, so they are under Bank transactions.'
    : 'No receipts saved yet. Get new documents from a shop such as Amazon or Target first.';
  $('xlbuild').disabled = !provs.length;
}
async function loadTransactionProviders() {
  const sel = $('txprovider'); sel.innerHTML = '';
  let d;
  try { d = await (await fetch('/api/export/transactions/providers')).json(); }
  catch (e) { d = {available: false, providers: []}; }
  const provs = d.providers || [];
  sel.append(new Option('All statement providers', ''));
  for (const p of provs) sel.append(new Option(p.provider + ' (' + p.pdfs + ' PDFs)', p.provider));
  $('txnote').textContent = provs.length ? 'From the statement PDFs saved for ' + provs.map(p => p.provider).join(', ') + '.'
    : (d.reason || 'No statements saved yet. Get new documents from a bank or card first.');
  $('txbuild').disabled = !provs.length;
  loadTransactionAccounts();
}
// The accounts of the one provider chosen (#404), none ticked, which takes
// them all as a file of every provider does. The button waits for the
// list, so a file is never made for a provider whose accounts are not shown.
let TX_ACCOUNTS = 0;
async function loadTransactionAccounts() {
  const provider = $('txprovider').value, asked = ++TX_ACCOUNTS;
  $('txaccounts').hidden = true; $('txaccountlist').innerHTML = ''; $('txaccountnote').textContent = '';
  if (!provider) { if (!txes) $('txbuild').disabled = $('txprovider').options.length < 2; return; }
  $('txbuild').disabled = true;
  let d;
  try { d = await (await fetch('/api/export/transactions/accounts?' + new URLSearchParams({provider}))).json(); }
  catch (e) { d = {accounts: [], reason: 'PaperPull is not answering'}; }
  if (asked !== TX_ACCOUNTS) return;
  if (!txes) $('txbuild').disabled = false;
  const accounts = d.accounts || [];
  if (accounts.length > 1) {
    $('txaccountlist').innerHTML = accounts.map(a => '<label class="checkline"><input type="checkbox" name="txaccount" value="' +
      esc(a.account) + '">' + esc(a.account) + ' (' + many(a.pdfs, 'PDF') + ')</label>').join('');
    $('txaccounts').hidden = false;
    txAccountsSaid();
  } else if (accounts.length && accounts[0].recorded) $('txaccountnote').textContent = 'Every statement is from ' + accounts[0].account + '.';
  else if (accounts.length) $('txaccountnote').textContent = 'PaperPull has no account recorded for these statements, so the file takes them all.';
  else $('txaccountnote').textContent = 'The accounts could not be read' + (d.reason ? ' (' + d.reason + ')' : '') + ', so the file takes every one.';
}
function txChosen() { return [...document.querySelectorAll('input[name=txaccount]:checked')].map(el => el.value); }
function txAccountsSaid() {
  const n = txChosen().length;
  $('txaccountnote').textContent = n ? 'The file takes only the ' + (n === 1 ? 'account' : many(n, 'account')) + ' ticked, and its name says so.'
    : 'With none ticked, the file takes every account.';
}
function fileDone(path, extra) {
  return '<div class="callout plain" style="padding:14px 16px">' + sv(P.file, 20) + '<div class="text"><b class="mono">' +
    esc(String(path).split(/[\\/]/).pop()) + '</b><p class="hint" style="margin:2px 0 8px">' + esc(extra) + '</p>' +
    '<button type="button" class="btn btn-s btn-sm" data-do="sheet-reveal">' + (SERVER ? 'Download' : 'Show in folder') + '</button></div></div>';
}
let txes = null;
function buildTransactions() {
  const asCsv = document.querySelector('input[name=txfmt]:checked').value === 'csv';
  if (txes) txes.close();
  const log = $('txlog'); log.textContent = '';
  $('txdetails').hidden = false; $('txstate').hidden = false; $('txdone').innerHTML = '';
  $('txnow').textContent = 'Reading statements';
  $('txbuild').disabled = true;
  const q = new URLSearchParams({provider: $('txprovider').value, csv: asCsv ? '1' : ''});
  for (const a of txChosen()) q.append('account', a);
  let wrote = '', holds = [];
  txes = new EventSource('/api/export/transactions?' + q.toString());
  txes.onmessage = e => {
    log.textContent += e.data + '\n'; log.scrollTop = log.scrollHeight;
    const line = e.data.trim();
    if (line && !line.startsWith('$ ')) $('txnow').textContent = line.length > 90 ? line.slice(0, 90) + '…' : line;
  };
  txes.addEventListener('result', e => { try { const r = JSON.parse(e.data); wrote = r.path; holds = r.holds || []; } catch (x) { wrote = ''; } });
  txes.addEventListener('done', e => {
    txes.close(); txes = null;
    $('txbuild').disabled = false; $('txstate').hidden = true;
    if (e.data !== '0') { log.textContent += '(ended with code ' + e.data + ')\n'; $('txdone').innerHTML = '<p class="hint bad">That did not finish. The technical details say why.</p>'; return; }
    $('txdone').innerHTML = wrote ? fileDone(wrote, 'Made just now') +
      (holds.length ? '<ul class="hint" id="txholds">' + holds.map(h => '<li>' + esc(h) + '</li>').join('') + '</ul>' : '') : '';
  });
  // A request the panel refuses, an account gone since the page was drawn
  // say, ends here too, so it is said rather than leaving no file unsaid.
  txes.onerror = () => {
    if (txes) { txes.close(); txes = null; }
    $('txbuild').disabled = false; $('txstate').hidden = true;
    $('txdone').innerHTML = '<p class="hint bad">The file was not made. Reload this page and try again.</p>';
  };
}
async function buildSpreadsheet() {
  const asCsv = document.querySelector('input[name=xlfmt]:checked').value === 'csv';
  $('xlbody').textContent = 'Making it…';
  let d;
  const provider = $('xlprovider').value;
  try {
    d = await (await fetch('/api/export', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify({csv: asCsv, provider})})).json();
  } catch (e) { $('xlbody').textContent = 'PaperPull is not answering. Check that it is still running, then reload this page.'; return; }
  if (!d.ok) { $('xlbody').textContent = d.reason || 'The file was not made. Try again, and if it fails again, report a problem.'; return; }
  let html = fileDone(d.path, many(d.purchases, 'item') + ' in ' + many(d.orders, 'order') + ', made just now');
  html += '<table class="t" style="margin-top:12px"><thead><tr><th>Provider</th><th class="num">Line items</th></tr></thead><tbody>';
  for (const [p, n] of Object.entries(d.providers).sort()) html += '<tr><td>' + esc(p) + '</td><td class="num">' + n + '</td></tr>';
  html += '</tbody></table>';
  if (d.openpyxl_missing) html += '<p class="hint warn" style="margin-top:8px">Excel files need openpyxl, which is not installed, so this is a CSV. To get Excel, run <code>pip install openpyxl</code> where PaperPull runs.</p>';
  $('xlbody').innerHTML = html;
}
async function revealSpreadsheet() {
  // A server cannot open a folder on the computer the page is on, so it
  // hands the spreadsheet to the browser instead. Asked first, so a refusal,
  // a spreadsheet swapped for a link among them, is said in the panel and a
  // run streaming on this page goes on.
  if (SERVER) { await fetchDownload('/api/export/download'); return; }
  try { await fetch('/api/export/reveal', {method: 'POST'}); } catch (e) { /* the file is still there */ }
}

// -- file names (#50) ----------------------------------------------------------------
let NM = null, NM_TIMER = null, NM_PARTS = null;
const NM_SEPS = [[' ', 'space'], [' - ', 'dash'], [' -- ', 'two dashes'], ['_', 'underscore'], ['', 'nothing']];
const NM_DATES = ['yyyy-mm-dd', 'yyyymmdd', 'mm-dd-yyyy', 'dd mmm yyyy', 'mmmm d yyyy'];
const NM_MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
function nmDateExample(fmt) {
  const d = new Date(), y = String(d.getFullYear()), m = d.getMonth(), day = d.getDate();
  const two = v => String(v).padStart(2, '0');
  const map = {yyyy: y, yy: y.slice(2), mmmm: NM_MONTHS[m], mmm: NM_MONTHS[m].slice(0, 3), mm: two(m + 1), m: String(m + 1), dd: two(day), d: String(day)};
  return fmt.replace(/yyyy|yy|mmmm|mmm|mm|m|dd|d/g, t => map[t]);
}
function nmLabel(f, receipts) {
  return ({date: 'Date', year: 'Year', month: 'Month', provider: 'Provider',
           owner: 'Account holder', kind: 'Document type', summary: 'Description',
           number: receipts ? 'Order number' : 'Document number', account: 'Account',
           total: 'Order total', store: 'Store', type: 'Online or in store',
           part: 'Part, like 1 of 3'})[f] || f;
}
// How many of the files already downloaded have this part, in words, so
// nobody builds a name on something this provider never gives.
function nmHowMany(f, got, n) {
  if (f === 'owner') return 'from your settings';
  if (f === 'part') return 'only on a split order';
  if (!n) return '';
  if (got >= n) return 'on every file';
  if (got === 0) return 'on none of your files';
  const pct = Math.round(100 * got / n);
  return pct >= 90 ? 'on almost every file' : 'on ' + got + ' of ' + n + ' files';
}
// A pattern as parts the page can show, or null when it says something
// they cannot, alternatives or written text, which stays editable as text.
const NM_SEG = /\[([^[\]{}\\]*)\{([a-z]+)(?::([^{}|\\]*))?\}([^[\]{}\\]*)\]|([^[\]{}\\]*)\{([a-z]+)(?::([^{}|\\]*))?\}/y;
function nmParse(pattern) {
  if (!pattern || !NM) return null;
  const segs = [];
  NM_SEG.lastIndex = 0;
  while (NM_SEG.lastIndex < pattern.length) {
    const at = NM_SEG.lastIndex;
    const m = NM_SEG.exec(pattern);
    if (!m || m.index !== at) return null;
    if (m[2]) segs.push({pre: m[1], field: m[2], fmt: m[3] || '', post: m[4], optional: true});
    else segs.push({pre: m[5], field: m[6], fmt: m[7] || '', post: '', optional: false});
  }
  if (!segs.length || segs[0].pre) return null;
  if (!segs.every(s => NM.fields.includes(s.field))) return null;
  const rest = segs.slice(1).map(s => s.pre);
  const sep = (NM_SEPS.map(s => s[0]).sort((a, b) => b.length - a.length)
    .find(c => rest.every(p => p.startsWith(c)))) ?? '';
  const mark = /^[(<["'#]*$/, close = /^[)>\]"'.]*$/;
  const parts = segs.map((s, i) => ({field: s.field, fmt: s.fmt, optional: s.optional,
    before: i ? s.pre.slice(sep.length) : '', after: s.post}));
  if (!parts.every(p => mark.test(p.before) && close.test(p.after))) return null;
  return {parts, sep: rest.length ? sep : ' '};
}
function nmBuild(parts, sep) {
  return parts.map((p, i) => {
    const body = (i ? sep : '') + p.before + '{' + p.field + (p.fmt ? ':' + p.fmt : '') + '}' + p.after;
    return p.optional ? '[' + body + ']' : body;
  }).join('');
}
function openNames() {
  const sel = $('nmapp');
  const apps = Object.keys(META.apps);
  const want = sel.value || (ROUTE.app && META.apps[ROUTE.app] ? ROUTE.app : apps[0]);
  // Two folders can hold one provider, so those two also show the folder.
  const label = a => apps.filter(b => providerName(b) === providerName(a)).length > 1 ? providerName(a) + ' (' + a + ')' : providerName(a);
  sel.innerHTML = apps.map(a => '<option value="' + esc(a) + '"' + (a === want ? ' selected' : '') + '>' + esc(label(a)) + '</option>').join('');
  if (!$('nmsep').options.length) {
    $('nmsep').innerHTML = NM_SEPS.map(([v, name]) => '<option value="' + esc(v) + '">' + esc(name) + ', ' +
      esc(nmDateExample('yyyy-mm-dd') + v + 'Amazon') + '</option>').join('');
    $('nmdate').innerHTML = NM_DATES.map(f => '<option value="' + f + '">' + esc(nmDateExample(f)) + '</option>').join('');
  }
  loadNaming();
}
function nmScopeValue() { return document.querySelector('input[name=nmscope]:checked').value; }
// keep leaves kind names typed and not saved yet as they are, for a reload
// after the pattern beside them was saved.
async function loadNaming(keep) {
  const app = $('nmapp').value;
  if (!app) return;
  let d;
  try { d = await (await fetch('/api/naming?app=' + encodeURIComponent(app))).json(); }
  catch (e) { return; }
  $('nmunavail').hidden = Boolean(d.available);
  $('nmbody').hidden = !d.available;
  if (!d.available) return;
  NM = d;
  const kind = d.kind === 'receipts' ? 'receipts' : 'statements';
  $('nmsharedlabel').textContent = 'Every ' + kind + ' provider';
  $('nmownlabel').textContent = 'Only ' + d.provider;
  $('nmlead').textContent = 'Your newest ' + d.provider + ' file would be named';
  document.querySelector('input[name=nmscope][value=' + (d.own ? 'own' : 'shared') + ']').checked = true;
  $('nmpattern').value = d.own || d.shared || d.default;
  $('nmnote').textContent = '';
  if (!keep || !NMK_TYPED) {
    $('nmkownlabel').textContent = 'Only ' + d.provider;
    document.querySelector('input[name=nmkscope][value=' + (d.kinds.own.length ? 'own' : 'shared') + ']').checked = true;
    $('nmknote').textContent = '';
    nmkFill();
  }
  nmFromText();
}
// Your own names for each kind (#300). NMK holds [kind, name] in the order
// shown, and NMK_TYPED says they hold something not saved yet, which the
// preview then shows. Until then it reads the saved names, as a run does.
let NMK = [], NMK_TYPED = false;
const nmkKey = kind => kind.normalize('NFC').split(/\s+/).filter(Boolean).join(' ').toLowerCase();
function nmkScope() { return document.querySelector('input[name=nmkscope]:checked').value; }
function nmkFill() {
  const own = nmkScope() === 'own';
  const from = own && NM.kinds.own.length ? NM.kinds.own : NM.kinds.shared;
  const names = new Map(from.map(([k, v]) => [nmkKey(k), v]));
  NMK = NM.kinds.known.map(k => [k, names.get(nmkKey(k)) || '']);
  NMK_TYPED = false;
  const has = NM.kinds.own.length > 0;
  $('nmkwins').hidden = !own && !has;
  $('nmkwins').textContent = own
    ? 'These are used for ' + NM.provider + ' instead of the names every provider shares. Empty them all to go back to those. ' +
      'To keep every usual name here, type one of them as it is.'
    : NM.provider + ' has names of its own, which win over these.';
  nmkRender();
}
function nmkRender() {
  $('nmkrows').innerHTML = NMK.map(([k, v], i) => '<label class="field">' + esc(k) +
    '<input type="text" autocomplete="off" spellcheck="false" data-nmk="' + i + '" value="' + esc(v) + '" placeholder="' + esc(k) + '"></label>').join('');
}
function nmkAdd() {
  const kind = $('nmknew').value.trim();
  if (!kind) { $('nmknew').focus(); return; }
  let i = NMK.findIndex(([k]) => nmkKey(k) === nmkKey(kind));
  if (i < 0) { NMK.push([kind, '']); i = NMK.length - 1; nmkRender(); }
  $('nmknew').value = '';
  document.querySelector('[data-nmk="' + i + '"]').focus();
}
async function nmkSave() {
  if (NM_RENAMING) { $('nmknote').textContent = NM_WAIT; return; }
  const app = $('nmapp').value;
  let r, d;
  try {
    r = await fetch('/api/naming/kinds', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({app, scope: nmkScope(), kinds: Object.fromEntries(NMK)})});
    d = await r.json();
  } catch (e) { $('nmknote').textContent = 'PaperPull is not answering. Check that it is still running, then reload this page.'; return; }
  if (!r.ok) { $('nmknote').textContent = d.detail || 'Not saved. Reload the page and try again.'; return; }
  if (d.changed.length) nmOffer(d.changed);
  let fresh;
  try { fresh = await (await fetch('/api/naming?app=' + encodeURIComponent(app))).json(); } catch (e) { fresh = null; }
  if (fresh && fresh.available && $('nmapp').value === app) {
    // Only the kind names, so a pattern being written beside them stays.
    NM.kinds = fresh.kinds;
    nmkFill();
    nmChanged();
  }
  $('nmknote').textContent = d.written ? 'Saved. New downloads use them.' : 'Nothing to change.';
}
function nmFromText() {
  const parsed = nmParse($('nmpattern').value);
  NM_PARTS = parsed;
  $('nmtextonly').hidden = Boolean(parsed) || !$('nmpattern').value;
  if (parsed) {
    $('nmsep').value = parsed.sep;
    const date = parsed.parts.find(p => p.field === 'date' && p.fmt);
    if (date && NM_DATES.includes(date.fmt)) $('nmdate').value = date.fmt;
  }
  $('nmsep').disabled = $('nmdate').disabled = !parsed;
  if (!parsed && $('nmpattern').value) $('nmtext').open = true;
  renderParts();
  nmChanged();
}
function nmToText() {
  if (!NM_PARTS) return;
  $('nmpattern').value = nmBuild(NM_PARTS.parts, NM_PARTS.sep);
  renderParts();
  nmChanged();
}
function renderParts() {
  const box = $('nmparts');
  if (!NM) { box.innerHTML = ''; return; }
  const receipts = NM.kind === 'receipts';
  const parts = NM_PARTS ? NM_PARTS.parts : [];
  box.innerHTML = parts.map((p, i) => '<span class="part' + (p.optional ? ' maybe' : '') + '">' +
    '<span class="sw" style="background:' + ['#2f6fe0', '#0f766e', '#8b5cf6', '#d9a440', '#e2557b', '#5a6270'][i % 6] + '" aria-hidden="true"></span>' +
    '<b>' + esc(nmLabel(p.field, receipts)) + '</b>' +
    '<button type="button" class="x" data-do="nm-move" data-i="' + i + '" data-by="-1"' + (i ? '' : ' disabled') +
    ' aria-label="Move ' + esc(nmLabel(p.field, receipts)) + ' earlier">' + sv(P.left, 14, 2.4) + '</button>' +
    '<button type="button" class="x" data-do="nm-move" data-i="' + i + '" data-by="1"' + (i < parts.length - 1 ? '' : ' disabled') +
    ' aria-label="Move ' + esc(nmLabel(p.field, receipts)) + ' later">' + sv(P.chevron, 14, 2.4) + '</button>' +
    '<button type="button" class="x" data-do="nm-remove" data-i="' + i + '" aria-label="Remove ' + esc(nmLabel(p.field, receipts)) + '">' +
    sv(P.x, 14, 2.4) + '</button></span>').join('') +
    (NM_PARTS ? '<button type="button" class="btn btn-s addpart" data-do="nm-add" aria-expanded="false">' + sv(P.plus, 16, 2.4) + 'Add a part</button>' : '');
}
function closePicklist() {
  const open = document.querySelector('.picklist');
  if (open) open.remove();
  const add = document.querySelector('.addpart');
  if (add) add.setAttribute('aria-expanded', 'false');
}
function openPicklist(btn) {
  if (document.querySelector('.picklist')) { closePicklist(); return; }
  const receipts = NM.kind === 'receipts', n = NM.fill.records;
  const used = new Set(NM_PARTS.parts.map(p => p.field));
  // An order total, a store and online or in store are things a receipt
  // has. On a statements app they would only ever come out empty.
  const fields = NM.fields.filter(f => !used.has(f) && (receipts || !['total', 'store', 'type'].includes(f)));
  const html = fields.map(f => {
    const got = NM.fill.filled[f] || 0;
    const none = n && f !== 'owner' && f !== 'part' && !got;
    return '<button type="button" class="pick' + (none ? ' none' : '') + '" data-do="nm-pick" data-field="' + f + '"><span style="flex:1;font-weight:600">' +
      esc(nmLabel(f, receipts)) + '</span><span class="c">' + esc(nmHowMany(f, got, n)) + '</span></button>';
  }).join('') || '<p class="hint" style="padding:8px 12px">Every part is already in the name.</p>';
  btn.insertAdjacentHTML('afterend', '<div class="picklist" role="listbox" aria-label="Parts you can add">' + html + '</div>');
  btn.setAttribute('aria-expanded', 'true');
}
function nmPick(field) {
  closePicklist();
  // A date and a provider are always there, so they are never optional.
  const skip = $('nmskip').checked && field !== 'date' && field !== 'provider';
  NM_PARTS.parts.push({field, fmt: field === 'date' ? $('nmdate').value : '', optional: skip,
                       before: field === 'part' ? '(' : '', after: field === 'part' ? ')' : ''});
  nmToText();
}
function nmChanged() {
  clearTimeout(NM_TIMER);
  NM_TIMER = setTimeout(nmPreview, 250);
}
async function nmPreview() {
  const pattern = $('nmpattern').value;
  let d;
  try {
    d = await (await fetch('/api/naming/preview', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({app: $('nmapp').value, pattern,
        ...(NMK_TYPED ? {kinds: Object.fromEntries(NMK), kinds_scope: nmkScope()} : {})})})).json();
  } catch (e) { return; }
  const pr = $('nmproblem');
  pr.hidden = !d.problem;
  pr.textContent = d.problem || '';
  const box = $('nmpreview');
  if (!d.names || !d.names.length) {
    box.innerHTML = '<p class="hint">No files from this provider yet, so there is nothing to preview.</p>';
    $('nmname').textContent = 'No files yet';
    return;
  }
  $('nmname').textContent = d.names[0].new;
  box.innerHTML = '<table class="t mono"><thead><tr><th>Your newest files now</th><th>With this naming</th></tr></thead><tbody>' +
    d.names.map(n => '<tr><td class="muted">' + esc(n.current) + '</td><td' + (n.new !== n.current ? ' style="font-weight:700"' : '') + '>' +
      esc(n.new) + '</td></tr>').join('') + '</tbody></table>';
}
async function nmSave() {
  if (NM_RENAMING) { $('nmnote').textContent = NM_WAIT; return; }
  let r, d;
  try {
    r = await fetch('/api/naming/save', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({app: $('nmapp').value, scope: nmScopeValue(),
                            pattern: $('nmpattern').value})});
    d = await r.json();
  } catch (e) { $('nmnote').textContent = 'PaperPull is not answering. Check that it is still running, then reload this page.'; return; }
  if (!r.ok) { $('nmnote').textContent = d.detail || 'Not saved. Reload the page and try again.'; return; }
  await loadNaming(true);
  $('nmnote').textContent = d.written ? 'Saved. New downloads use it.' : 'Nothing to change.';
  if (d.changed && d.changed.length) nmOffer(d.changed);
}
// The offer to bring files already on disk into line, one app and one
// account at a time, through the app's own --rename. Renaming is never
// offered until a preview of the same apps has finished cleanly.
// A save while files are being renamed would name the rest in a way no
// preview showed, so it waits (NM_RENAMING). A save during a preview, or
// before Rename, makes a new offer, which has to be previewed again.
let NM_OFFER = null, NM_PREVIEWED = false, NM_RENAMING = false, NM_RENAMED = false;
const NM_WAIT = 'Wait for the rename to finish, then save.';
function nmOffer(apps) {
  // Two saves in a row, a pattern and the kind names, are one offer.
  if (apps && NM_OFFER && !NM_RENAMED) apps = [...new Set([...NM_OFFER, ...apps])];
  NM_RENAMED = false;
  NM_OFFER = apps; NM_PREVIEWED = false;
  $('nmoffer').hidden = !apps;
  if (!apps) return;
  $('nmofferapps').textContent = (apps.length === 1 ? 'In ' : 'In these ' + apps.length + ' providers, ') + apps.join(', ') + ', for every person.';
  $('nmapplybtn').disabled = true;
  $('nmprevbtn').disabled = false;
  $('nmofferstate').textContent = '';
  $('nmlog').hidden = true;
  $('nmoffer').scrollIntoView({block: 'nearest'});
}
function nmPairs() {
  const pairs = [];
  for (const a of NM_OFFER || []) {
    const m = META.apps[a];
    if (!m) continue;
    for (const acc of (m.accounts && m.accounts.length ? m.accounts : ['primary'])) pairs.push([a, acc]);
  }
  return pairs;
}
function nmRename(apply) {
  const pairs = nmPairs();
  if (!pairs.length) return;
  if (apply && !NM_PREVIEWED) return;
  const action = apply ? 'rename_apply' : 'rename';
  const log = $('nmlog');
  log.textContent = ''; log.hidden = false;
  $('nmprevbtn').disabled = true; $('nmapplybtn').disabled = true;
  let i = 0, proposed = false;
  const offer = NM_OFFER;
  NM_RENAMING = apply;
  const next = (code) => {
    if (!apply && NM_OFFER && NM_OFFER !== offer) {
      $('nmofferstate').textContent = 'The names changed during this preview. Preview again.';
      return;
    }
    if (code !== undefined && code !== '0') {
      $('nmofferstate').textContent = 'Stopped at ' + providerName(pairs[i - 1][0]) + (pairs[i - 1][1] === 'primary' ? '' : ', ' + pairs[i - 1][1]) +
        ', which did not finish. The list below says why.';
      $('nmprevbtn').disabled = false;
      NM_RENAMING = false;
      return;
    }
    // A preview can finish successfully with no files to rename.
    if (!apply && code === '0' && RUN.lines.some(line =>
      /^[1-9]\d* file\(s\) would be renamed\.$/.test(line) ||
      /^Proposed changes for [1-9]\d* file\(s\)\.$/.test(line))) proposed = true;
    if (i >= pairs.length) {
      if (apply) {
        $('nmofferstate').textContent = 'Renamed. The list below names each file.';
        NM_RENAMING = false; NM_RENAMED = true;
        loadNaming(true);
      } else {
        NM_PREVIEWED = proposed;
        $('nmapplybtn').disabled = !NM_PREVIEWED; $('nmprevbtn').disabled = false;
        if (proposed) log.textContent += '\n== That is the whole preview. Nothing has been changed. ==\n';
        $('nmofferstate').textContent = proposed ? 'Preview done. Read it below, then rename.' : NO_PROPOSED_CHANGES;
      }
      return;
    }
    const [app, account] = pairs[i++];
    const r = rowFor(app, account) || {app, account, provider: app, kind: ''};
    log.textContent += (i > 1 ? '\n' : '') + '== ' + app + (account === 'primary' ? '' : ', ' + account) + ' ==\n';
    // Each app's lines follow the last one's in the same box.
    if (!startRun(r, action, {stay: true, sink: 'nmlog', append: true, onDone: next})) {
      $('nmofferstate').textContent = 'Wait for the run going now to finish first.';
      $('nmprevbtn').disabled = false;
      NM_RENAMING = false;
    }
  };
  $('nmofferstate').textContent = apply ? 'Renaming…' : 'Previewing…';
  next();
}

// -- settings -----------------------------------------------------------------------
function renderSettings() {
  // A fresh checkout's apps folder holds the templates (gui/app.py
  // fresh_checkout), so it is not named as the folder or offered as one.
  const fresh = Boolean(META.fresh_checkout);
  $('root').textContent = fresh ? 'None chosen yet' : META.apps_root || '';
  $('rootwhy').textContent = inSample() ? 'This is the sample archive. Leave it to see your own.'
    : SERVER ? 'The data folder beside compose.yaml on your server, named /data inside the container.'
    : META.root_source === 'environment' ? 'Set by the APPS_ROOT setting PaperPull was started with.'
    : fresh ? "This copy of PaperPull is its source, and its apps folder holds each provider's template, not your " +
      'documents. Set up from the welcome, or use a folder that already holds your providers.'
    : 'Each provider has a folder of its own in here, holding its documents and its download history.';
  $('existing').hidden = SERVER || UBUNTU || inSample() || META.root_source === 'environment';
  $('rootinput').value = $('rootinput').value || (fresh ? '' : META.apps_root) || '';
  $('rootinput').placeholder = (META.apps_root || '').startsWith('/') ? '/Users/you/Documents/PaperPull' : 'C:\\Users\\you\\Documents\\PaperPull';
  $('stmove').hidden = inSample();
  if (!hxWelcome()) placeMove(false);
  $('g-sampleopen').hidden = inSample();
  $('g-sampleleave').hidden = !inSample();
  const theme = store.get('theme') || 'system';
  for (const el of document.querySelectorAll('input[name=theme]')) el.checked = el.value === theme;
  openDocuments();
  openBrowserChoice();
  openPmPicker();
}
// The sign-in browser (#302). Settings chooses one for every account that
// follows it, an account's More menu one for that account alone, and the
// panel writes either into the account's config as its "browser" setting.
// Not on PaperPull Server, where only its own Chrome is there.
let BR = null;
function brOptions(choices, chosen, same) {
  return (same ? '<option value="same"' + (chosen === 'same' ? ' selected' : '') + '>' + esc(same) + '</option>' : '') +
    choices.map(c => '<option value="' + esc(c.value) + '"' + (c.value === chosen ? ' selected' : '') + '>' +
      esc(c.name + (c.installed ? '' : ' (not on this computer)')) + '</option>').join('');
}
// Said before saving, once another browser is picked than the one in use.
function brNote(picked, was, el) {
  const changes = picked && picked !== was;
  el.hidden = !changes;
  el.textContent = changes ? 'A newly chosen browser opens on a profile of its own, so the next sign-in to each ' +
    'provider that changes asks you to sign in once more. Your usual browsing is not touched.' : '';
}
async function openBrowserChoice() {
  const card = $('g-browsercard');
  card.hidden = SERVER || inSample() || Boolean(META.fresh_checkout) || !Object.keys(META.apps || {}).length;
  if (card.hidden) return;
  try { BR = await getJSON('/api/browser'); } catch (e) { card.hidden = true; return; }
  $('brpick').innerHTML = brOptions(BR.choices, BR.browser);
  brNote($('brpick').value, BR.browser, $('brnote'));
  $('brown').hidden = !BR.own.length;
  const brName = o => esc((BR.choices.find(c => c.value === o.browser) || {name: o.browser || 'a value PaperPull does not know'}).name);
  $('brownlist').innerHTML = BR.own.map(o => '<li>' + esc(o.who) + ', ' + brName(o) + '</li>').join('');
  // Accounts a save that stopped left unsettled, listed beside the ones with a browser of their own.
  $('brunsettled').hidden = !BR.unsettled.length;
  $('brunsettledlist').innerHTML = BR.unsettled.map(o => '<li>' + esc(o.who) + ', ' + brName(o) + '</li>').join('');
}
async function brSave() {
  const picked = $('brpick').value;
  let d;
  try { d = await postJSON('/api/browser', {browser: picked}); }
  catch (e) { $('brmsg').textContent = e.message; return; }
  // Each account written is worded from its own result, since one finished
  // from an earlier save of its own holds the browser it was given, not
  // the one chosen here.
  const named = v => (BR.choices.find(c => c.value === v) || {name: v || 'a browser PaperPull does not know'}).name;
  const each = (d.results || []).map(r => 'Account ' + r.account + ' (' + r.provider + ') now signs in with ' + named(r.browser) + '.');
  $('brmsg').textContent = 'Saved. ' + (each.length ? each.join(' ') : 'No account needed changing.') +
    (d.kept.length ? ' ' + many(d.kept.length, 'account') + ' kept a browser of ' + (d.kept.length === 1 ? 'its' : 'their') + ' own.' : '') +
    (d.unreadable && d.unreadable.length ? ' Left out, since ' + d.unreadable.join('; ') + '.' : '');
  $('brclose').hidden = !d.close_first.length;
  $('brclose').innerHTML = d.close_first.map(t => '<li>' + esc(t) + '</li>').join('');
  await openBrowserChoice();
}
async function openBrowserDlg(r) {
  DLG_ROW = r;
  $('bw-err').hidden = true;
  let d;
  try { d = await getJSON('/api/browser?' + new URLSearchParams({app: r.app, account: r.account})); }
  catch (e) { notice(e.message, 'warn'); return; }
  BR = d;
  const a = d.account;
  const settingsName = (d.choices.find(c => c.value === d.browser) || {name: d.browser}).name;
  $('bw-title').textContent = 'Sign-in browser for ' + r.provider + (whoOf(r) && r.account !== 'primary' ? ' (' + whoOf(r) + ')' : '');
  // An unsettled account is not shown as following Settings, since what it signs in with may not be Settings'.
  $('bw-unsettled').hidden = !a.unsettled;
  $('bw-pick').innerHTML = brOptions(d.choices, a.follows ? 'same' : a.browser, 'Same as Settings, ' + settingsName);
  $('bw-pick').dataset.was = a.follows ? d.browser : (a.browser || '');
  brNote(bwPicked(), $('bw-pick').dataset.was, $('bw-note'));
  if (!a.has_config) { $('bw-err').textContent = 'This account has no settings yet. Sign in to it once with Open sign-in window first.'; $('bw-err').hidden = false; }
  $('dlg-browser').showModal();
}
// The value the account would sign in with, Settings' own for Same as Settings.
function bwPicked() { const v = $('bw-pick').value; return v === 'same' && BR ? BR.browser : v; }
async function bwGo() {
  const r = DLG_ROW, err = $('bw-err');
  let d;
  try { d = await postJSON('/api/browser/account', {app: r.app, account: r.account, browser: $('bw-pick').value}); }
  catch (e) { err.textContent = e.message; err.hidden = false; return; }
  $('dlg-browser').close();
  const name = ((BR && BR.choices.find(c => c.value === d.browser)) || {name: d.browser}).name;
  notice((d.follows ? r.provider + ' follows Settings and signs in with ' : r.provider + ' now signs in with ') + name + '.' +
    (d.close_first.length ? ' ' + d.close_first.join(' ') : ''), d.close_first.length ? 'warn' : 'ok');
}
// A password manager in one account's sign-in window (#342). Off unless the
// person accepts the risk for that account, in each showing of the dialog.
// The panel stores nothing of it, no choice, no consent and nothing of a
// vault, and changes no launch setting. Not on PaperPull Server.
// Named as the Accounts list names an account, its provider, then whoever it is for and its store.
// A label as it reads on the page, for comparing only: zero-width characters gone, runs of space (a non-breaking one too) one space.
const pmNorm = t => String(t).replace(/[\u200b-\u200d\u2060\ufeff]/g, '').replace(/\s+/g, ' ').trim();
function pmLabel(r) { const w = whoStoreOf(r); return r.provider + (w.length ? ', ' + w.join(' · ') : ''); }
// Two accounts that would read alike are told apart by the account's own name in brackets.
// Built for every account at once: its own label, then with its account, then with its install folder, and
// at last with a number among those still alike.
function pmLabels(rows) {
  const steps = [x => pmLabel(x), x => pmLabel(x) + ' [' + x.account + ']', x => pmLabel(x) + ' [' + x.account + ', ' + x.app + ']'];
  const alike = (labels, i) => labels.filter(l => pmNorm(l) === pmNorm(labels[i])).length > 1;
  let labels = rows.map(steps[0]);
  for (const step of steps.slice(1)) labels = labels.map((l, i) => alike(labels, i) ? step(rows[i]) : l);
  // Numbered by the accounts' own keys and not by their place in the list, which changes as the list is read
  // again. A number is taken only if no other label, made or still to be, already reads that way.
  const used = new Set(labels.map(pmNorm)), out = labels.slice(), key = i => keyOf(rows[i]);
  const twins = labels.map((l, i) => i).filter(i => alike(labels, i)).sort((a, b) => key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0);
  for (const i of twins) {
    let n = 1;
    while (used.has(pmNorm(labels[i] + ' (' + n + ')'))) n += 1;
    out[i] = labels[i] + ' (' + n + ')';
    used.add(pmNorm(out[i]));
  }
  return out;
}
function pmWho(r) {
  const rows = ROWS || [];
  let i = rows.indexOf(r);
  if (i < 0) i = rows.findIndex(x => keyOf(x) === keyOf(r));
  return i < 0 ? pmLabel(r) : pmLabels(rows)[i];
}
// A menu placed by fitMenu is placed for this window, so a window that changes size closes it.
window.addEventListener('resize', () => {
  const opener = document.querySelector('[data-do="menu"][aria-expanded="true"]');
  const inside = Boolean(document.activeElement && document.activeElement.closest('.menu'));
  closeMenus();
  if (inside && opener) opener.focus();
});
// A conflict the launcher found hides the steps, since it is known and not a guess.
let PM_CONFLICT = false;
// Accounts whose launch showed the shared-port warning, by app and account, for as long as this page is open.
// Cleared only when a later launch of the account finishes with no such warning, never by reading the accounts.
const PM_CONFLICTS = new Set();
const PM_CONFLICT_SAY = 'Another account is set to sign in on the same port, so a password manager installed here would reach it too. ' +
  "Give each account that shares this port its own port first (the panel's note on the account says how), then open this window again.";
function pmShow() { $('pm-steps').hidden = PM_CONFLICT || !$('pm-accept').checked; }
// The shared-port line the launcher prints before it opens a window.
const pmSharedLine = l => l.trim().startsWith('!!') && l.indexOf('beside this one') >= 0;
// A login that finished for an account says whether its port is still shared, however it was started. A lost
// stream proves nothing either way.
// A conflict is cleared only by positive evidence: a clean exit and a line the launcher prints once it has opened
// a window or joined one. A refusal, a stop, any other exit, or a lost stream leaves it as it was.
const pmLaunchedLine = l => /not signed in (here|there) yet/i.test(l) || /already listening on port/i.test(l);
function pmNoteLogin(key, lines, code) {
  if (lines.some(pmSharedLine)) PM_CONFLICTS.add(key);
  else if (String(code) === '0' && lines.some(pmLaunchedLine)) {
    PM_CONFLICTS.delete(key);
    // The note the guide opened with was read before this launch. Only that row's note is dropped, so what
    // the accounts show when they are read again is shown, whatever it says.
    if (PM_ROW && keyOf(PM_ROW) === key) PM_STALE = rowByKey(key) || PM_ROW;
  }
  if (PM_ROW && keyOf(PM_ROW) === key && $('dlg-pm').open) pmApply();
}
let PM_STALE = null;
// The panel's own note about a shared port, read from the account as the list now has it.
function pmNote() {
  const row = PM_ROW && (rowByKey(keyOf(PM_ROW)) || PM_ROW);
  const say = row && row.shared_port && row !== PM_STALE ? row.shared_port.say : '';
  $('pm-shared-say').hidden = !say;
  $('pm-shared-say').textContent = say;
}
// The guide as the remembered conflict for its account says it: the warning, and a button to check again in place of the steps.
function pmApply() {
  PM_CONFLICT = Boolean(PM_ROW) && PM_CONFLICTS.has(keyOf(PM_ROW));
  $('pm-conflict').hidden = !PM_CONFLICT;
  $('pm-conflict').textContent = PM_CONFLICT ? PM_CONFLICT_SAY : '';
  $('pm-recheck').hidden = !PM_CONFLICT;
  pmNote();
  pmShow();
}
let PM_ROW = null, PM_SHOWING = 0;
function openPasswordManager(r) {
  if (SERVER || !r) return;
  // A new showing, and so a new account, starts without the risk accepted.
  $('pm-accept').checked = false;
  // The guide keeps its own row and a count of its showings, so a Sign-in browser dialog that is still
  // loading never saves to this account and an open that ends later is not told under another's name.
  PM_ROW = r;
  PM_SHOWING += 1;
  PM_STALE = null;
  pmApply();
  $('pm-signsay').textContent = '';
  pmShow();
  const who = pmWho(r);
  $('pm-title').textContent = 'Set up a password manager for ' + who;
  $('pm-lead').textContent = 'PaperPull never installs a password manager. This guide explains the risk and the steps.';
  $('pm-risk').textContent = 'If you add a password manager here, another program on this computer could see a ' +
    'password as you fill it in the ' + who + ' window. While your vault is unlocked, that program might also ' +
    'be able to use logins for other sites.';
  $('dlg-pm').showModal();
}
function openPmPicker() {
  const card = $('pmcard');
  card.hidden = SERVER;
  if (card.hidden) return;
  const was = $('pmpick').value;
  $('pmpick').innerHTML = (ROWS || []).map(r => '<option value="' + esc(keyOf(r)) + '"' +
    (keyOf(r) === was ? ' selected' : '') + '>' + esc(pmWho(r)) + '</option>').join('');
  card.querySelector('[data-do=pm-open]').disabled = !(ROWS || []).length;
}
// The documents folder (#102). One folder for every provider, each provider's
// person given a folder of their own inside it, or one of their own set here,
// which the panel writes into that person's config. Saving moves nothing.
// Documents saved before stay where they are until Move, which is the app's
// own Rename, offered only once a preview of the same person has finished
// cleanly.
let DC_PREVIEWED = false;
// The Documents folder as saved, the one Apply to every account applies,
// since the list beside it is of the folders it would replace there.
let DR_ROOT = '';
function dcPick() {
  const [app, account] = ($('dcpick').value || '').split('\n');
  return app ? {app, account: account || 'primary'} : null;
}
function openDocuments() {
  $('g-docscard').hidden = inSample() || Boolean(META.fresh_checkout) || !Object.keys(META.apps || {}).length;
  if ($('g-docscard').hidden) return;
  const sel = $('dcpick'), was = sel.value;
  const opts = [];
  for (const [app, m] of Object.entries(META.apps)) {
    for (const acc of (m.accounts && m.accounts.length ? m.accounts : ['primary'])) {
      const v = app + '\n' + acc;
      // Named as the Accounts list names them, the provider and its person.
      const r = rowFor(app, acc);
      const label = r ? r.provider + (whoOf(r) ? ', ' + whoOf(r) : '') : app + (acc === 'primary' ? '' : ', ' + acc);
      opts.push('<option value="' + esc(v) + '"' + (v === was ? ' selected' : '') + '>' + esc(label) + '</option>');
    }
  }
  sel.innerHTML = opts.join('');
  const isUnix = SERVER || Boolean(META.apps_root && META.apps_root.startsWith('/'));
  $('drinput').placeholder = SERVER ? '/data/Documents' : (isUnix ? '/Users/you/Documents/PaperPull' : 'C:\\Users\\you\\Documents\\PaperPull');
  $('dcinput').placeholder = SERVER ? '/data/Documents' : (isUnix ? '/Users/you/Documents/Statements' : 'C:\\Users\\you\\Documents\\Statements');
  dcLoad();
}
async function dcLoad() {
  const p = dcPick();
  if (!p) return;
  DC_PREVIEWED = false;
  $('dcmsg').textContent = ''; $('dcstate').textContent = '';
  $('dclog').hidden = true; $('dcmovebtn').disabled = true;
  let d;
  try { d = await (await fetch('/api/documents?' + new URLSearchParams(p))).json(); }
  catch (e) { return; }
  if (!d || d.detail) { $('dcnow').textContent = (d && d.detail) || ''; return; }
  DR_ROOT = d.documents_root || '';
  $('drnow').textContent = d.documents_root ? "Every account's documents go to " + d.documents_root + ', unless one has a folder of its own.'
    : "No Documents folder. Each account keeps its documents in its provider's folder, or a folder of its own set below.";
  if (document.activeElement !== $('drinput')) $('drinput').value = d.documents_root || '';
  $('drclear').hidden = !d.documents_root;
  $('dcnow').textContent = d.documents_dir
    ? (d.follows ? 'From the Documents folder, documents' : 'Set for them alone, documents') +
      ' go to ' + d.documents_dir + '. Download history stays in ' + d.output_dir + '.'
    // One added since the folder was saved gets it as its next download
    // starts, unless that run would refuse it, which is said instead.
    : d.follows && d.in_root && d.in_root_refused ? 'Documents and download history both stay in ' + d.output_dir +
      ', since their download runs will not use ' + d.in_root + '. ' + d.in_root_refused
    : d.follows && d.in_root ? 'From the Documents folder, documents go to ' + d.in_root +
      ' from their next download. Download history stays in ' + d.output_dir + '.'
    : 'Documents and download history both stay in ' + d.output_dir + '.';
  if (document.activeElement !== $('dcinput')) $('dcinput').value = d.documents_dir || '';
  const isUnix = SERVER || Boolean(META.apps_root && META.apps_root.startsWith('/'));
  $('dcinput').placeholder = d.in_root || (SERVER ? '/data/Documents' : (isUnix ? '/Users/you/Documents/Statements' : 'C:\\Users\\you\\Documents\\Statements'));
  $('dcfollow').hidden = !d.documents_root || d.follows;
  // Each one Apply to every account would change, named before it is pressed.
  const own = d.documents_root ? (d.own || []) : [];
  $('drown').hidden = !own.length;
  // Named as Accounts names them, as the picker below is. The server names
  // each by its folder, and its person when not the first.
  const named = o => {
    const r = (ROWS || []).find(x => (x.account === 'primary' ? x.app : x.app + ', ' + x.account) === o.who);
    return r ? r.provider + (whoOf(r) ? ', ' + whoOf(r) : '') : o.who;
  };
  $('drownlist').innerHTML = own.map(o => '<li>' + esc(named(o)) + ' keeps ' +
    esc(o.folder || "its provider's folder") + '</li>').join('');
  $('drapplyall').hidden = !own.length;
  $('dcleft').hidden = !d.left && !d.left_unknown && !d.aliases_refused;
  // A map every saving run refuses moves nothing, so Preview and Move are
  // not offered while it stands (#281).
  $('dcleftacts').hidden = Boolean(d.aliases_refused);
  $('dclefttext').textContent = d.aliases_refused ? d.aliases_refused
    // Not counted when an earlier folder lies inside a documents folder, so
    // no number is said, even beside a count of the rest, and no folder is
    // named as where they go, since an account may have its own (#281).
    : d.left_unknown
      ? 'Some documents may still be in ' + d.output_dir + ' or an earlier documents folder ' +
        'that now lies inside a documents folder. PaperPull still finds them there. ' +
        'Preview shows which ones the Move would take and where it would put them.'
    : !d.left ? ''
    : d.documents_dir && d.kind_folders === false
      ? many(d.left, 'document') + (d.left === 1 ? ' is' : ' are') + ' still in a folder of ' +
        (d.left === 1 ? 'its' : 'their') + ' kind, in ' + d.output_dir + ', ' + d.documents_dir +
        ' or an earlier documents folder. PaperPull still finds them there. ' +
        'Preview, then Move, to bring them out into ' + d.documents_dir + '.'
    : d.documents_dir ? many(d.left, 'document') + (d.left === 1 ? ' is' : ' are') + ' still in ' +
      d.output_dir + ' or an earlier documents folder. PaperPull still finds them there. ' +
      'Preview, then Move, to bring them to ' + d.documents_dir + '.'
    : many(d.left, 'document') + (d.left === 1 ? ' is' : ' are') + ' in an earlier documents folder. ' +
      'Preview, then Move, to bring them back to ' + d.output_dir + '.';
}
async function drSave(how) {
  const clear = how === 'clear';
  const applyAll = how === 'all';
  const folder = clear ? '' : applyAll ? DR_ROOT : $('drinput').value.trim();
  $('drmsg').textContent = '';
  if (!clear && !folder) {
    $('drmsg').textContent = 'Paste the folder path first, or press ' + $('drclear').textContent + '.';
    return;
  }
  let d;
  try { d = await postJSON('/api/documents/root', {folder, all: applyAll}); }
  catch (e) { $('drmsg').textContent = e.message; return; }
  $('drinput').value = d.documents_root || '';
  await dcLoad();
  if (!d.documents_root) {
    $('drmsg').textContent = !d.written ? 'Nothing to change.' : "Each account keeps its documents in its provider's folder.";
    return;
  }
  if (!d.written) {
    $('drmsg').textContent = 'Nothing to change.';
    return;
  }
  const own = d.own || [];
  let msg = 'Saved. ' + (own.length
    ? many(d.following, 'account uses', 'accounts use') + ' it now, and ' +
      many(own.length, 'keeps', 'keep') + ' a folder of its own, listed below.'
    : !d.following ? 'Each account gets its folder there when its next download starts.'
    : d.following === 1 ? 'The one account uses it now.'
    : 'All ' + d.following + ' accounts use it now.');
  if (applyAll && d.configs) {
    msg += " Each one's old setting is kept in its Backups folder.";
  }
  if (d.missed && d.missed.length) {
    msg += ' ' + d.missed.join(' and ') + ' could not be changed. Close any program that has their config.json open, then save again.';
  }
  $('drmsg').textContent = msg;
}
async function dcSave(how) {
  const p = dcPick();
  if (!p) return;
  const folder = how === 'save' ? $('dcinput').value.trim() : '';
  if (how === 'save' && !folder) { $('dcmsg').textContent = "Paste the folder path first, or press Keep documents in the provider's folder."; return; }
  let d;
  try { d = await postJSON('/api/documents', Object.assign({folder, follow: how === 'follow'}, p)); }
  catch (e) { $('dcmsg').textContent = e.message; return; }
  await dcLoad();
  $('dcmsg').textContent = d.written ? 'Saved. New downloads go there.' : 'Nothing to change.';
}
function dcMove(apply) {
  const p = dcPick();
  if (!p || (apply && !DC_PREVIEWED)) return;
  const r = rowFor(p.app, p.account) || {app: p.app, account: p.account, provider: p.app, kind: ''};
  $('dcprevbtn').disabled = true; $('dcmovebtn').disabled = true;
  $('dcstate').textContent = apply ? 'Moving\u2026' : 'Previewing\u2026';
  const done = code => {
    $('dcprevbtn').disabled = false;
    if (code !== undefined && code !== '0') { $('dcstate').textContent = 'That did not finish. The list below says why.'; return; }
    if (apply) { $('dcstate').textContent = 'Moved. The list below names each file.'; DC_PREVIEWED = false; dcLoad(); return; }
    DC_PREVIEWED = !RUN.lines.includes(NO_PROPOSED_CHANGES);
    $('dcmovebtn').disabled = !DC_PREVIEWED;
    $('dcstate').textContent = DC_PREVIEWED ? 'Preview done. Read it below, then move.' : NO_PROPOSED_CHANGES;
  };
  if (!startRun(r, apply ? 'move_documents_apply' : 'move_documents', {stay: true, sink: 'dclog', onDone: done})) {
    $('dcstate').textContent = 'Wait for the run going now to finish first.';
    $('dcprevbtn').disabled = false;
  }
}
async function saveRoot() {
  const root = $('rootinput').value.trim();
  $('rootmsg').textContent = '';
  if (!root) { $('rootmsg').textContent = 'Paste the folder path first.'; return; }
  let d;
  try { d = await postJSON('/api/root', {root}); }
  catch (e) { $('rootmsg').textContent = e.message; return; }
  $('rootmsg').textContent = d.apps === 0 ? 'Saved, but no provider folders are there yet. Choose the folder that holds folders such as Chase Statements.'
    : 'Found ' + many(d.apps, 'provider') + '.';
  XL_LOADED = false;
  // Somebody sent here from the welcome, with no providers before, goes on
  // to the ones just found, since Settings has nothing more for them.
  const first = !Object.keys((META && META.apps) || {}).length || Boolean(META && META.fresh_checkout);
  await load();
  if (first && d.apps) location.hash = '#/';
}
// Answers "" once the page is in the sample, or out of it, as asked, and
// otherwise what went wrong, which it also says at the top of the page.
async function setSample(on) {
  const failed = 'Could not open or leave the sample. Reload the page and try again.';
  try { await postJSON('/api/sample', {on}); }
  catch (e) { notice(e.message || failed, 'warn'); return e.message || failed; }
  XL_LOADED = false;
  await load();
  location.hash = '#/';
  return inSample() === on ? '' : failed;
}
function applyTheme() {
  const t = store.get('theme') || 'system';
  if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
}

// -- every button --------------------------------------------------------------------
const DO = {
  'menu': el => openMenu(el),
  'nav': el => { const r = rowByKey(el.dataset.key); if (r) location.hash = accountHash(r); },
  'run': el => {
    const r = rowByKey(el.dataset.key);
    if (!r) return;
    const scope = el.dataset.saved ? scopeFromSaved()
      : el.dataset.start || el.dataset.year || el.dataset.end
      ? {year: el.dataset.year || '', start: el.dataset.start || '', end: el.dataset.end || ''} : null;
    // The sign-in on a finished run's page keeps the run that page offered
    // after it, for the sign-in's own page to offer next (signinThen).
    const then = el.dataset.then && RUN.state === 'done' && RUN.app === r.app && RUN.account === r.account
      ? signinThen(RUN) : null;
    const opts = Object.assign(scope ? {scope} : {}, then ? {then} : {});
    if (UBUNTU && el.dataset.action === 'login') opts.signinButton = el.textContent.trim();
    startRun(r, el.dataset.action, opts);
  },
  'restore': el => { const r = rowByKey(el.dataset.key); closeMenus(); if (r) openRestore(r); },
  'rename': el => { const r = rowByKey(el.dataset.key); closeMenus(); if (r) openRename(r); },
  'review': el => { const r = rowByKey(el.dataset.key); closeMenus(); if (r) openReview(r); },
  // Record steps is a section of Get help, so its step opens that sheet.
  'record': el => DO.support(el),
  'support': el => {
    DLG_ROW = rowByKey(el.dataset.key); closeMenus();
    if (!DLG_ROW) return;
    $('sp-signsay').textContent = 'Sign in to the provider first and leave its window on the page that has your ' +
      'documents, so the report reads the right page.';
    offerFailure(DLG_ROW);
    // PaperPull Server's sign-in window is docked in this page, and nothing
    // outside a dialog that is open can be pressed, so there the dialog
    // offers no sign-in of its own.
    $('sp-signrow').hidden = SERVER;
    $('sp-log').hidden = true;
    $('sp-log').textContent = '';
    $('dlg-support').showModal();
  },
  'person': el => { const r = rowByKey(el.dataset.key); closeMenus(); if (r) openPerson(r); },
  'owner': el => { const r = rowByKey(el.dataset.key); closeMenus(); if (r) openOwner(r); },
  'password-manager': el => { const r = rowByKey(el.dataset.key); closeMenus(); if (r) openPasswordManager(r); },
  'pm-open': () => openPasswordManager(rowByKey($('pmpick').value)),
  'browser': el => { const r = rowByKey(el.dataset.key); closeMenus(); if (r) openBrowserDlg(r); },
  'mark-done': async el => {
    const r = rowByKey(el.dataset.key);
    closeMenus();
    if (!r) return;
    try { await postJSON('/api/account/done', {app: r.app, account: r.account, done: !r.marked_done}); }
    catch (e) { notice(e.message, 'warn'); return; }
    await loadAccounts();
    renderAll();
  },
  'check-open': async el => {
    const r = rowByKey(el.dataset.key);
    if (!r) return;
    try { await postJSON('/api/account/check/open', {app: r.app, account: r.account, id: el.dataset.id}); }
    catch (e) { notice(e.message, 'warn'); }
  },
  'check-done': async el => {
    const r = rowByKey(el.dataset.key);
    if (!r) return;
    try { await postJSON('/api/account/check', {app: r.app, account: r.account, id: el.dataset.id, checked: Boolean(el.dataset.checked)}); }
    catch (e) { notice(e.message, 'warn'); return; }
    await loadAccounts();
    renderAll();
  },
  'gap-accept': el => {
    const r = rowByKey(el.dataset.key), g = r && r.gaps[Number(el.dataset.i)];
    const x = g && (g.series || [])[Number(el.dataset.s)];
    if (x) openGap(r, g, x);
  },
  'gap-undo': async el => {
    const r = rowByKey(el.dataset.key), g = r && (r.accepted_gaps || [])[Number(el.dataset.i)];
    const x = g && (g.series || [])[Number(el.dataset.s)];
    if (!x) return;
    try { await postJSON('/api/account/gap', {app: r.app, account: r.account, keys: [x.key], accepted: false}); }
    catch (e) { notice(e.message, 'warn'); return; }
    await loadAccounts();
    renderAll();
  },
  'remove': el => { const r = rowByKey(el.dataset.key); closeMenus(); if (r) openRemove(r); },
  'reveal': async el => {
    const r = rowByKey(el.dataset.key);
    closeMenus();
    if (!r) return;
    // What to show, the documents unless the button names another folder.
    const what = el.dataset.what || 'documents';
    try { await postJSON('/api/reveal', {app: r.app, account: r.account, what}); } catch (e) { notice(e.message, 'warn'); }
  },
  'queue': () => startQueue(),
  'queue-retry': () => queueRun(),
  'queue-skip': () => { QUEUE.items[QUEUE.i].said = 'skipped'; QUEUE.i++; queueRun(); },
  'queue-end': () => { QUEUE = null; renderAll(); },
  'stop-run': () => stopRun(),
  'stop-sign-in-wait': () => { endSignInWait(); renderAll(); },
  'stop-recording': () => stopRecording(),
  'failure': () => revealFailure(),
  'report-download': el => {
    const r = rowByKey(el.dataset.key);
    if (r) fetchDownload('/api/diagnostics/download?' + new URLSearchParams({app: r.app, account: r.account,
      action: el.dataset.action}).toString());
  },
  'aside-download': el => {
    const r = rowByKey(el.dataset.key);
    if (r) fetchDownload('/api/aside/download?' + new URLSearchParams({app: r.app, account: r.account}).toString());
  },
  'rs-go': () => rsGo(),
  'ps-go': () => psGo(),
  'on-go': () => onGo(),
  'bw-go': () => bwGo(),
  'br-save': () => brSave(),
  'rm-go': () => rmGo(),
  'gp-go': () => gpGo(),
  'rn-preview': () => rnRun(false),
  'rn-apply': () => rnRun(true),
  'rv-go': () => rvGo(),
  'tm-sample': () => tmSample(),
  'sp-go': () => { $('dlg-support').close(); startRun(DLG_ROW, 'diagnose'); },
  // The report reads a signed-in page, so the dialog that says to sign in
  // first opens the sign-in window itself, and stays open for the report.
  // The run's own page is behind the dialog, so the dialog says what the
  // sign-in came to when it ends, with the app's words below when no window
  // opened.
  // The same sign-in window as Get help's, opened with no watcher and no Get new documents after it.
  // Nothing the launcher prints is shown here, only the outcome's own words and, when the launcher says
  // it reused a browser already on the port, a plain warning about that.
  'pm-signin': el => {
    if (SERVER || !PM_ROW) return;
    const showing = PM_SHOWING, key = keyOf(PM_ROW);
    const said = () => {
      const lines = RUN.lines || [];
      // The launcher's own warning that other configs name this port, whatever the row last said. Kept for the
      // account, so reopening the guide shows it, until a later launch prints none. A lost stream proves nothing.
      pmNoteLogin(key, lines, RUN.code);
      // An open that ends after the guide was closed or shown for another account says nothing here.
      if (showing !== PM_SHOWING || !$('dlg-pm').open) return;
      const o = RUN.outcome || {};
      // What the launcher prints when it joins a browser already on the port, and when it got the page open there.
      const reused = lines.some(l => /already listening on port/i.test(l));
      const tab = lines.some(l => /sign-in page is open in a new tab there/i.test(l));
      // The panel's own short reason, without a pointer to details this dialog does not show.
      const reason = [o.title, o.say].filter(Boolean).join('. ').split(/\.\s+/).map(x => x.replace(/\.$/, ''))
        .filter(x => x && !/technical details|\bbelow\b|\babove\b|no sign-in window opened/i.test(x))
        .map(x => x + '.').join(' ');
      const warn = '';
      if (RUN.code === 'lost') {
        $('pm-signsay').textContent = 'PaperPull lost contact with the sign-in window. Check whether a window opened before trying again.' + warn;
        return;
      }
      $('pm-signsay').textContent = (!o.opened ? ('The sign-in window did not open.' + (reason ? ' ' + reason : ''))
        : reused && tab ? 'A browser was already open for this sign-in, so the page opened in it. It may belong to ' +
          'another account. Check its tabs and the account it shows before you install anything.'
        : reused ? 'A browser was already open for this sign-in, and PaperPull could not open the page in it. Look ' +
          "in that browser for this account's sign-in page, or close it and try again."
        : 'The sign-in window opened.') + warn;
    };
    if (startRun(PM_ROW, 'login', {stay: true, watch: false, onDone: said, signinButton: (el || $('pm-signin')).textContent.trim()})) {
      $('pm-signsay').textContent = 'Opening the sign-in window. Wait here until it is open.';
    }
  },
  'sp-signin': el => {
    if (SERVER) return;
    const said = () => {
      const o = RUN.outcome || {};
      $('sp-signsay').textContent = o.opened ? 'The sign-in window opened. Sign in there and go to the page that has ' +
        'your documents, then make the report.' : [o.title || 'The sign-in window did not open', o.say].filter(Boolean).join('. ');
      $('sp-log').hidden = Boolean(o.opened);
    };
    if (startRun(DLG_ROW, 'login', {stay: true, sink: 'sp-log', watch: false, onDone: said, signinButton: (el || $('sp-signrow')).textContent.trim()})) {
      $('sp-signsay').textContent = 'Opening the sign-in window. Wait here until it is open.';
    }
  },
  'report-reveal': async el => {
    const r = rowByKey(el.dataset.key);
    if (!r) return;
    try { await postJSON('/api/failure/reveal', {app: r.app, account: r.account, kind: el.dataset.kind}); }
    catch (e) { notice(e.message, 'warn'); }
  },
  'rc-go': () => { $('dlg-support').close(); startRun(DLG_ROW, 'record'); },
  'sp-failure': () => { if (DLG_ROW) revealFailure(DLG_ROW.app, DLG_ROW.account); },
  'tm-go': () => tmGo(),
  'ubuntu-quit': () => ubuntuQuit(),
  'chrome-check': () => checkUbuntuChrome(),
  'chrome-cancel': () => $('dlg-ubuntu-chrome').close(),
  'request': el => openRequest(el.dataset.kind, el.id === 'w-request' ? W.search.trim() : ''),
  'rq-close': () => $('dlg-request').close(),
  'upd-toggle': () => updSetting(!(UPD && UPD.enabled)),
  'upd-check': () => updCheck(),
  'upd-install': () => updInstall(),
  'upd-restart': el => { el.disabled = true; updRestart(); },
  'upd-later': () => { UPD_HIDDEN = true; updRender(); },
  'dock-close': () => closeDock(),
  'dismiss-notice': () => notice('', ''),
  'find-clear': () => clearFind(),
  'open-sample': () => setSample(true),
  'leave-sample': () => setSample(false),
  'add-provider': () => { location.hash = '#/add'; },
  'settings-folder': () => { location.hash = '#/settings'; setTimeout(() => { $('existing').hidden = false; $('rootinput').focus(); }, 50); },
  'save-root': () => saveRoot(),
  'hx-export': () => exportHistory(),
  'hx-import': () => importHistory(),
  'w-import': () => { placeMove(true); $('hxfile').focus(); },
  'w-next': async () => {
    if (W.step === 1 && !$('newroot').value.trim()) { $('newroot').focus(); return; }
    if (W.step === 1 && !SERVER && !(await rootChecked())) return;
    W.step = Math.min(3, W.step + 1); wShow();
    const h = $(W.step === 2 ? 'w-title2' : 'w-title3'); if (h) h.focus();
  },
  'w-use-root': () => useFoundRoot(),
  'w-back': () => {
    if (W.add && W.step === 2) { location.hash = '#/'; return; }
    W.step = Math.max(1, W.step - 1); wShow();
  },
  'w-group': el => { W.group = el.dataset.group; renderTiles(); },
  'w-country': el => { W.country = el.dataset.country; renderTiles(); },
  'w-create': () => wCreate(),
  'xl-build': () => buildSpreadsheet(),
  'tx-build': () => buildTransactions(),
  'sheet-reveal': () => revealSpreadsheet(),
  'nm-save': () => nmSave(),
  'nm-default': () => { $('nmpattern').value = NM ? NM.default : ''; nmFromText(); },
  'nm-clear': () => { $('nmpattern').value = ''; NM_PARTS = {parts: [], sep: $('nmsep').value || ' '}; renderParts(); $('nmtext').open = true; $('nmpattern').focus(); nmChanged(); },
  'nmk-add': () => nmkAdd(),
  'nmk-save': () => nmkSave(),
  'nm-add': el => openPicklist(el),
  'nm-pick': el => nmPick(el.dataset.field),
  'nm-remove': el => { NM_PARTS.parts.splice(+el.dataset.i, 1); nmToText(); },
  'nm-move': el => {
    const i = +el.dataset.i, j = i + (+el.dataset.by), parts = NM_PARTS.parts;
    if (j < 0 || j >= parts.length) return;
    [parts[i], parts[j]] = [parts[j], parts[i]];
    // A name starts with its first part, never with a separator.
    nmToText();
  },
  'nm-preview': () => nmRename(false),
  // Enabled only once a preview of the same providers finished cleanly,
  // which is what makes pressing it a decision rather than a guess.
  'nm-apply': () => nmRename(true),
  'nm-notnow': () => nmOffer(null),
  'dc-save': () => dcSave('save'),
  'dc-clear': () => dcSave('own'),
  'dc-follow': () => dcSave('follow'),
  'dr-save': () => drSave('save'),
  'dr-clear': () => drSave('clear'),
  'dr-apply-all': () => drSave('all'),
  'dc-preview': () => dcMove(false),
  // Enabled only once a preview of the same person finished cleanly.
  'dc-move': () => dcMove(true),
};
document.addEventListener('click', e => {
  const el = e.target.closest('[data-do]');
  if (!el || el.disabled) return;
  const fn = DO[el.dataset.do];
  if (!fn) return;
  if (el.tagName === 'A' && el.dataset.do !== 'queue-end') e.preventDefault();
  fn(el, e);
});
document.addEventListener('change', e => {
  const t = e.target;
  if (t.closest('#providers') && t.type === 'checkbox') {
    if (t.checked) W.picked.add(t.value); else W.picked.delete(t.value);
    wPicked();
  } else if (t.dataset && t.dataset.storeFor) W.stores[t.dataset.storeFor] = t.value;
  else if (t.name === 'rsby') rsBy();
  else if (t.id === 'rs-year' || t.id === 'rs-start' || t.id === 'rs-end') rsLabel();
  else if (t.name === 'theme') { store.set('theme', t.value); applyTheme(); }
  else if (t.id === 'dcpick') dcLoad();
  else if (t.id === 'brpick' && BR) brNote(t.value, BR.browser, $('brnote'));
  else if (t.id === 'pm-accept') pmShow();
  else if (t.id === 'bw-pick') brNote(bwPicked(), t.dataset.was, $('bw-note'));
  else if (t.id === 'hxfile') planHistory();
  else if (t.id === 'nmapp') loadNaming();
  else if (t.id === 'txprovider') loadTransactionAccounts();
  else if (t.name === 'txaccount') txAccountsSaid();
  else if (t.name === 'nmscope') { if (NM) { $('nmpattern').value = (nmScopeValue() === 'own' ? NM.own : '') || NM.shared || NM.default; nmFromText(); } }
  else if (t.name === 'nmkscope') { if (NM) { nmkFill(); nmChanged(); } }
  else if (t.id === 'nmsep' && NM_PARTS) { NM_PARTS.sep = t.value; nmToText(); }
  else if (t.id === 'nmdate' && NM_PARTS) { for (const p of NM_PARTS.parts) if (p.field === 'date') p.fmt = t.value; nmToText(); }
});
document.addEventListener('input', e => {
  if (e.target.id === 'w-search') { W.search = e.target.value; renderTiles(); }
  else if (e.target.id === 'h-find') applyFind();
  else if (e.target.dataset && e.target.dataset.nmk) { NMK[+e.target.dataset.nmk][1] = e.target.value; NMK_TYPED = true; nmChanged(); }
  else if (e.target.id === 'nmpattern') { NM_PARTS = nmParse(e.target.value); $('nmtextonly').hidden = Boolean(NM_PARTS) || !e.target.value;
    $('nmsep').disabled = $('nmdate').disabled = !NM_PARTS; renderParts(); nmChanged(); }
});
// A page the browser brings back from its back and forward cache keeps what
// it was showing, and nothing in it may still look like it is running.
window.addEventListener('pageshow', e => { if (e.persisted) location.reload(); });

// On the server the documents folder is the shared folder the container was
// given, so it is shown and not asked for, and what would open a folder on
// this computer downloads the file instead.
function serverPage() {
  if (!SERVER) return;
  const btn = $('screenbtn');
  if (btn) btn.addEventListener('click', e => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
    e.preventDefault();
    openDock(RUN.state === 'running' ? RUN.provider : '');
  });
}
// The terms of use, the first time the panel opens and again when they
// change. Only I understand ends the dialog, and only the sample sets it
// aside. Escape, or anything else that closes it, brings it straight back.
// Once I understand is pressed the page goes on, and an
// answer that could not be saved is said, so the terms come back next time.
let TERMS_OK = !TERMS_DUE;
// The sample is invented data and runs nothing, so somebody only looking
// can open it before the terms. Only I understand reaches a real account.
// The dialog waits only while the panel itself says it is looking at the
// sample, and the panel refuses everything else until then (_terms_first).
let TERMS_WAITING = false;
function openTerms() {
  const d = $('dlg-terms');
  d.addEventListener('cancel', e => e.preventDefault());
  d.addEventListener('close', () => { if (!TERMS_OK && !TERMS_WAITING) d.showModal(); });
  d.showModal();
}
// Each time the accounts are read. The sample is offered only to somebody
// with none yet. A page in the sample goes on without the dialog, and a
// page that is not, having left it here, in another tab or by the panel
// starting again, has the dialog back.
function termsStand() {
  if (!TERMS_DUE || TERMS_OK || !META) return;
  const d = $('dlg-terms');
  $('tm-sample').hidden = Boolean(Object.keys(META.apps).length) && !META.fresh_checkout && !inSample();
  TERMS_WAITING = inSample();
  if (TERMS_WAITING && d.open) d.close();
  else if (!TERMS_WAITING && !d.open) d.showModal();
}
// The dialog closes only once the sample is open, and says why when it
// could not be.
async function tmSample() {
  const say = $('tm-say');
  say.hidden = true;
  const why = await setSample(true);
  if (why && $('dlg-terms').open) { say.textContent = why; say.hidden = false; }
}
async function tmGo() {
  TERMS_OK = true;
  $('dlg-terms').close();
  let unsaved = null;
  try { await postJSON('/api/terms', {accepted: TERMS_VERSION}); }
  catch (e) { unsaved = e; }
  // Until now the panel answered only what the page needed to draw itself
  // behind the dialog, so the page reads everything again.
  await load();
  updLoad();
  if (unsaved) notice('Your answer to the terms could not be saved, so they will be shown again next time. ' + unsaved.message, 'warn');
}
// Updates (gui/updater.py). Opening the page asks nobody: it reads what the
// panel already knows. The check is off until the person turns it on in
// Settings, and turning it on asks nobody either. The one request is the one
// Check github.com for an update starts. A Mac installed from the disk image,
// and Windows installed by setup.exe, can then download and check the new
// version, and wait to be told to restart. PaperPull Server is given the
// steps that take the new image, since a container cannot replace its own.
// Every other copy is pointed at the release page. The Store edition shows
// none of it, since the panel answers it nothing.
let UPD = null;
let UPD_HIDDEN = false;
let UPD_TIMER = null;
const UPD_ERR = 'Could not do that. ';
const SERVER_IMAGE = 'ghcr.io/rheeloaded/paperpull-server';
function updHide() { if ($('g-updcard')) $('g-updcard').hidden = true; if ($('updatebar')) $('updatebar').hidden = true; }
async function updLoad() {
  try { UPD = await getJSON('/api/update'); }
  catch (e) { updHide(); return; }
  updRender();
}
// The steps of "Updating" in SERVER.md, for the version found.
function updServerSteps(v) {
  return '<ol class="small">' +
    '<li>In <code>compose.yaml</code>, or <code>compose.https.yaml</code> if you use that one, change the <code>image:</code> line that names <code>paperpull-server</code> to <code>image: ' + SERVER_IMAGE + ':' + esc(v) + '</code>. A line that ends in <code>:latest</code> stays as it is.</li>' +
    '<li>In the folder that holds that file, run <code>docker compose pull</code>.</li>' +
    '<li>Then run <code>docker compose up -d</code>.</li></ol>' +
    '<p class="hint">With <code>compose.https.yaml</code>, add <code>-f compose.https.yaml</code> to both commands. A NAS’s Docker app does the same from its project page. The image is published a little after the release, so if the pull says the version is not found, try again later. An image you build yourself is built again from the new release instead. Your accounts, sign-ins and documents are in the volumes and stay. A release can also bring new lines for the compose file, and its notes name them. ' +
    '<a href="https://github.com/rheeloaded/paperpull/blob/main/SERVER.md#updating-backing-up-and-removing" target="_blank" rel="noopener">Updating, in SERVER.md</a></p>';
}
async function updCheck() {
  $('updmsg').textContent = 'Asking github.com…';
  try { UPD = await postJSON('/api/update/check', {}); }
  catch (e) { $('updmsg').textContent = e.message; return; }
  UPD_HIDDEN = false;
  $('updmsg').textContent = UPD.newer || UPD.ubuntu_missing ? '' : 'PaperPull is up to date.';
  updRender();
}
async function updSetting(on) {
  try { UPD = await postJSON('/api/update/setting', {check: on}); }
  catch (e) { notice(UPD_ERR + e.message, 'warn'); return; }
  $('updmsg').textContent = '';
  updRender();
}
async function updInstall() {
  try { UPD = await postJSON('/api/update/install', {}); }
  catch (e) { notice(UPD_ERR + e.message, 'warn'); return; }
  updRender();
}
async function updRestart() {
  try { await postJSON('/api/update/restart', {}); }
  catch (e) { notice(UPD_ERR + e.message, 'warn'); updLoad(); return; }
  $('updatetext').textContent = UPD && UPD.edition === 'windows'
    ? 'PaperPull is closing. The installer shows its progress, then PaperPull opens again in a new window. You can close this tab.'
    : 'PaperPull is closing and will open again in a moment. You can close this tab.';
  $('updatebtns').innerHTML = '';
}
function updRender() {
  if (!UPD) return;
  const bar = $('updatebar'), txt = $('updatetext'), btns = $('updatebtns');
  const inst = UPD.install || {};
  const win = UPD.edition === 'windows';
  const name = SERVER ? 'PaperPull Server ' : 'PaperPull ';
  const link = '<a class="btn btn-s btn-sm" href="' + esc(UPD.page) + '" target="_blank" rel="noopener">' +
    (UBUNTU ? 'Open release' : 'What’s new') + '</a>';
  const btn = (act, label, cls) => '<button class="btn ' + (cls || 'btn-s') + ' btn-sm" type="button" data-do="' + act + '">' + label + '</button>';
  let text = '', html = '', tone = '';
  if (inst.phase === 'downloading') {
    const pct = inst.total ? Math.floor(100 * inst.done / inst.total) : 0;
    text = 'Downloading PaperPull ' + (inst.version || '') + ' from github.com… ' + pct + '%';
  } else if (inst.phase === 'checking') {
    text = 'Checking that PaperPull ' + (inst.version || '') + ' is the genuine release…';
  } else if (inst.phase === 'restarting') {
    text = win ? 'PaperPull is closing so its installer can put version ' + (inst.version || '') + ' in place…'
      : 'PaperPull is closing to put version ' + (inst.version || '') + ' in place…';
  } else if (inst.phase === 'ready') {
    text = win ? 'PaperPull ' + (inst.version || '') + ' is ready. PaperPull closes, its installer runs, and PaperPull opens again when it is done.'
      : 'PaperPull ' + (inst.version || '') + ' is ready. PaperPull closes and opens again to finish.';
    html = btn('upd-restart', 'Restart and update', 'btn-p');
    tone = 'ok';
  } else if (inst.phase === 'error') {
    // The panel's reasons start in lower case and end without a full stop,
    // and some are two sentences, so each is said as sentences of its own.
    const why = (inst.error || 'something went wrong').replace(/\.$/, '');
    text = 'The update did not install. ' + why.charAt(0).toUpperCase() + why.slice(1) + '. Nothing was changed.';
    html = (UPD.can_install ? btn('upd-install', 'Try the download from github.com again') : '') + link;
    tone = 'warn';
  } else if (UPD.ubuntu_missing && !UPD_HIDDEN) {
    text = 'PaperPull ' + UPD.latest + ' has no Ubuntu package. You have ' + UPD.current + '.';
    html = link + btn('upd-later', 'Later');
  } else if (UPD.newer && !UPD_HIDDEN) {
    text = name + UPD.latest + ' is available. You have ' + UPD.current + '.' +
      (UBUNTU ? ' ' + UPD.why : SERVER ? ' Settings, under Updates, has the steps that take it.' : '');
    html = (UPD.can_install ? btn('upd-install', 'Download from github.com', 'btn-p') : '') +
      (SERVER ? '<a class="btn btn-s btn-sm" href="#/settings">The steps</a>' : '') + link + btn('upd-later', 'Later');
  }
  txt.textContent = text;
  btns.innerHTML = html;
  bar.className = 'notice' + (tone ? ' ' + tone : '');
  bar.hidden = !text;
  // Settings: the switch, and the one button that asks github.com.
  const st = $('updstatus');
  if ($('g-updcard')) $('g-updcard').hidden = false;
  if (SERVER && $('updhint')) $('updhint').textContent = 'PaperPull Server can ask github.com, where its releases are published, ' +
    'whether a newer version exists. It is off until you turn it on, and even then it asks only when you press the button, ' +
    'never on its own. The request goes from this server and carries nothing about you or your accounts beyond what any ' +
    'request reveals, such as the server’s address. A container cannot replace its own image, so when there is a newer ' +
    'one this card gives the steps that take it.';
  if (st) {
    st.textContent = UPD.enabled ? (UPD.newer ? name + UPD.latest + ' is available. You have ' + UPD.current + '.'
        : 'You have ' + name + UPD.current + '. The check is on, and asks only when you press the button.')
      : 'You have ' + name + UPD.current + '. The check is off.';
    $('updtoggle').textContent = UPD.enabled ? 'Turn the check off' : 'Turn the check on';
    $('updcheck').hidden = !UPD.enabled;
  }
  // What to do with a newer version this copy cannot install itself.
  const how = $('updhow');
  if (how) {
    const newer = UPD.enabled && UPD.newer && !UPD.can_install;
    how.innerHTML = !newer ? '' : SERVER ? updServerSteps(UPD.latest) : (UPD.why ? '<p class="hint">' + esc(UPD.why) + '</p>' : '');
    if (UBUNTU && (UPD.newer || UPD.ubuntu_missing)) {
      how.innerHTML = '<p class="hint">' + (UPD.ubuntu_missing
        ? 'This release has no Ubuntu package.' : esc(UPD.why)) + '</p>' + link;
    }
    how.hidden = !how.innerHTML;
  }
  clearTimeout(UPD_TIMER);
  if (inst.phase === 'downloading' || inst.phase === 'checking') UPD_TIMER = setTimeout(updLoad, 700);
}
if (UBUNTU) {
  for (const button of document.querySelectorAll('[data-do="ubuntu-quit"]')) button.hidden = false;
}
applyTheme();
if (UBUNTU) watchUbuntuInstall();
serverPage();
placeMove(false);
load();
if (TERMS_DUE) openTerms();
updLoad();
