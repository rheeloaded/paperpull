"""What the person did, so an app can be written to do the same.

A survey describes a page. It is a good description and it is still a
guess, because it cannot know which control the account holder would
click, or in what order, or what the site does in between. AT&T took
seven rounds of guessing. This records the answer instead.

The tester signs in themselves, presses Record, clicks their way to a
statement once, and presses Stop. What comes out is a list of steps and
the requests each step caused. The tester checks the recording for private
details before attaching it to the provider's issue.

    from paperpull_core.recorder import Recorder

    rec = Recorder(page, is_safe_url=site.is_safe_url,
                   looks_signed_out=site.looks_signed_out,
                   owner=config.get("owner", ""))
    rec.start()
    input("Click through to a statement, then press Enter... ")
    report = rec.stop()

WHAT IS RECORDED

    a click            on a control, named the way a person reads it
    a selection        a dropdown, and which option was chosen
    a checkbox         and whether it ended up checked
    a navigation       when the address changed
    a new tab          and whether it was still on the provider's site
    a download         that a step set off, and the shape of the address it
                       came from, never the values of its parameters
    a print            when a step made the page ask to print
    the requests       each step caused, as names and shapes, each call of
                       a batch on its own, and a call the provider's page
                       made to another host named by the provider's name,
                       marked as off the site, its parameters named only

WHAT IS NOT, AND CANNOT BE

No keystrokes. Not filtered afterwards, not masked, not collected at
all. There is no keydown or input listener in this module, so a
password, a card number or a search term has nothing to be captured by.
A typed field that changes is recorded as having been typed into, and
its value is the word [REDACTED], which is a constant in this file and
never the field's contents.

No cookies or storage. The recorder uses a request's content type to
recognize forms and leaves request headers out of the report.

The recorder reads control labels and looks for sign-in prompts. Text leaves
as it was only when it is a word on the fixed list in
paperpull_core.words. Any other word is written as its shape, every
letter as a and every digit as 9, the name of a file it downloaded, an
address, a test id and a key in an answer included. Redaction was the
rule here, and it masks runs of digits, so an account's id made mostly
of letters in a downloaded file's name went out as it was.

WHERE IT REFUSES TO RUN

Before the account holder is signed in. start() checks the page is on
the provider's own host, that the app does not think it is signed out,
and that there is no password field on it. A recorder that can be
switched on at a sign-in screen is a keylogger with good intentions, so
this one cannot be. Consorsbank keeps a sign-in window in every page and
draws it only when asked, so counting it refused every page of the bank
(#178). A site module like that one sets PASSWORD_FIELD, and only the
fields its pages draw are counted.

HOW A CONTROL IS NAMED

Role and accessible name first, "the link called Bill and payment
history", because that is what survives a site's next deploy. Then a
test id, an aria-label, a stable id, a name attribute, then the visible
text. Never a class, never a position among siblings. A control that
answers to none of those is recorded as unresolved, which tells the
maintainer this provider needs a different approach.
"""
from __future__ import annotations

import re
import time
from typing import Callable, Optional

from . import api_census
from .api_census import kind_of as _kind_of, query_keys as _query_keys
from .browser import can_ask
from .characters import whole_json
from .failure import SAFE_TAGS as _SAFE_TAGS
from .failure import _count
from .urls import host_of, is_safe_url, sign_in_address
from .words import (Fixed, shape, shape_label, shape_name, shape_tree,
                    shape_recorded_label, shape_url, words_for)

# The only thing a typed value is ever recorded as.
REDACTED = "[REDACTED]"

# Two clicks on the same control this close together are one click.
_REPEAT_MS = 400

# A click on one of these that did not resolve to a role is the mouse
# landing on the page rather than on a control. A heading, a paragraph,
# a cell. If such an element carries a role or a test id the walk-up in
# the page finds it and the locator is not "text", so this never drops a
# real control that happens to be a div.
_NOT_A_CONTROL = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "span", "div",
                  "li", "td", "th", "tr", "section", "article", "main",
                  "header", "footer", "label", "strong", "em", "small"}

# How the capture script can say it found a control, in its order of
# preference. Anything else the page sends is "unresolved".
_HOWS = ("role", "testid", "label", "id", "name", "text", "unresolved")

# The methods a request can carry. A page can send any word as a method,
# and one that is not here is written "other".
_METHODS = frozenset(("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"))

_MAX_STEPS = 400
_MAX_REQUESTS = 300

# Reading a response body is a round trip to the browser, and it happens
# while the person is still clicking. A transaction list can be megabytes,
# and its shape is the same as a small one's, so anything over this is
# recorded as having been too large to read rather than fetched.
_MAX_BODY_BYTES = 2_000_000

# How many calls of a batch are described one by one. Scalable Capital
# sends its GraphQL calls as a JSON array, two or four at a time, and a
# recording that read only an object kept no keys for any of them (#170).
# A page can send any array, so the rest are counted, not described.
_BATCH_MOST = 10

# What a call in a batch is when it is not an object, in words of ours.
_KINDS = {list: "list", dict: "dict", str: "str", int: "int", float: "float",
          bool: "bool", type(None): "NoneType"}

# The request kinds a page's own script makes. An answer from a host the app
# does not list is kept only for one of these, asked by the provider's own
# page from a host named by the provider's own name, since that is where a
# provider's API lives when it has a host of its own (BBVA's list, messages
# and PDFs). A navigation, a script or an image from another host is not the
# provider's API, and stays counted.
_PAGE_CALLS = frozenset(("xhr", "fetch"))

_CAMEL_WORD = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_SECRET_WORDS = (r"pass[\s_-]*(?:words?|wd|codes?|wort|phrase)|pw|pwd|kennwort|credentials?|"
                 r"memorable(?:[\s_-]*word)?s?|security[\s_-]*(?:questions?(?:[\s_-]*answers?)?|answers?)")
_AMBIGUOUS_SECRET_WORDS = r"pin(?:[\s_-]*code)?s?|otp(?:[\s_-]*code)?s?|secrets?"


def _secret_pattern(words):
    return r"(^|[^a-z])(?:" + words + r")(?![a-z])"


_AMBIGUOUS_KEY = re.compile(_secret_pattern(_AMBIGUOUS_SECRET_WORDS + r"|answers?"), re.I)
_SIGN_IN_KEY = re.compile(_secret_pattern(_SECRET_WORDS + r"|account[\s_-]*pin|client[\s_-]*secrets?"), re.I)
_SECRET_FIELD = _secret_pattern(_SECRET_WORDS + r"|account[\s_-]*(?:pin|secrets?)|client[\s_-]*secrets?")
# A hidden field has no prompt. Match the whole name of a credential or its encoded form.
_HIDDEN_SECRET = (r"^(?:(?:log|sign)[\s_-]*in[\s_-]*)?(?:" + _SECRET_WORDS +
                  r"|encrypted[\s_-]*pass[\s_-]*(?:word|code|phrase)|j_password"
                  r"|pin(?:[\s_-]*block)?|otp(?:[\s_-]*code)?|secret"
                  r"|account[\s_-]*(?:pin|secret)|client[\s_-]*secret)$")
# A bare PIN, an answer or a numbered credential needs a field identifying the signer.
_CREDENTIAL_KEY = re.compile(r"(?:user|login)(?:[\s_-]*(?:name|id))?|email(?:[\s_-]*address)?", re.I)
_SIGN_IN_OPERATION = re.compile(r"(?<![a-z])(?:(?:log|sign)[ _-]*in|authenticate)(?![a-z])", re.I)
_FORM_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")


# A key ending in the credential can hold one, as in loginPassword,
# security_answer or password1. showPasswordHelp only mentions one.
_CREDENTIAL_LAST = re.compile(r"(?:^|[^a-z])(?:" + _SECRET_WORDS +
                              r"|account[\s_-]*pin|client[\s_-]*secrets?)"
                              r"(?P<number>[\s_-]*[0-9]+)?\s*$", re.I)


def _sign_in_level(keys) -> int:
    """2 when the names are a sign-in's, 1 when one only mentions a
    credential, which keeps that request unread and no other, and 0."""
    level = 0
    identifies_signer = ambiguous = False
    for key in keys:
        words = _CAMEL_WORD.sub(" ", key)
        if _SIGN_IN_KEY.search(words):
            credential = _CREDENTIAL_LAST.search(words)
            if credential and credential["number"] is None:
                return 2
            ambiguous = ambiguous or bool(credential)
            level = 1
        identifies_signer = identifies_signer or bool(_CREDENTIAL_KEY.fullmatch(words))
        ambiguous = ambiguous or bool(_AMBIGUOUS_KEY.search(words))
        if identifies_signer and ambiguous:
            return 2
    return level


def _form_keys(body: bytes, media_type: str, content_type: str):
    """Read field names. Only the disposition headers of multipart fields
    and the part of an encoded pair before the equals sign can name one."""
    if media_type == "application/x-www-form-urlencoded":
        from urllib.parse import unquote_plus
        for found in re.finditer(rb"(?:\A|&)([^=&]+)(?==|&|\Z)", body):
            yield unquote_plus(found[1].decode("ascii", errors="replace"))
        return

    from email.message import Message
    from email.parser import BytesHeaderParser
    header = Message()
    header["Content-Type"] = content_type
    boundary = header.get_boundary()
    if not boundary:
        raise ValueError("a multipart body without a boundary")
    mark = rb"(?:\A|\r\n)--" + re.escape(boundary.encode("ascii"))
    # A header may go on over more lines, each starting with a space or a tab.
    head = mark + rb"\r\n((?:[\w-]+:[^\r\n]*\r\n(?:[ \t][^\r\n]*\r\n)*)+)\r\n"
    parts = len(re.findall(mark + rb"[ \t]*\r?\n", body))
    heads = list(re.finditer(head, body))
    if len(heads) != parts:
        raise ValueError("a part whose names cannot be told")
    parser = BytesHeaderParser()
    for found in heads:
        part = parser.parsebytes(found[1])
        if part.get_content_disposition() == "form-data":
            key = part.get_param("name", header="content-disposition")
            if isinstance(key, tuple):              # name*=utf-8''...
                from email.utils import collapse_rfc2231_value
                key = collapse_rfc2231_value(key)
            if not isinstance(key, str):
                raise ValueError("a field whose name cannot be told")
            yield key

# A body whose names cannot be told is not read.
UNCHECKED = "unchecked"
# A body with a name that mentions a credential, showPasswordHelp, is not read
# either, and no other request is held back for it.
_MENTIONS_ONE = "mentions a credential"
_JSON_TOKEN = re.compile(rb'[ \t\r\n]*+(?:([{}\[\]:,])|(")|(-?(?:0|[1-9][0-9]*+)(?:\.[0-9]++)?'
                         rb'(?:[eE][+-]?[0-9]++)?)|(true|false|null))')
_JSON_STRING_END = re.compile(rb'[^"\\]*+(?:\\.[^"\\]*+)*+"', re.S)
_JSON_NAME_MOST = 1000      # bytes of a key or an operation name, which are short
_JSON_NEST_MOST = 512


def _json_names(body: bytes):
    """The names in a JSON body, every object's keys and every GraphQL
    operation name, with the outer value's kind, its keys or, for an array,
    the kind and names of its first items. A string that is a value is
    passed over by finding where it ends and is never decoded, so a typed
    search or a password in a body never becomes text here. Only a key, and
    the value of a key called operationName, is decoded. None when the body
    is not one JSON object or array, so its names cannot be told. Otherwise
    the outer value, every key and every operation name. An operation's
    name is decoded only for a call, the outer object or an item of an outer
    array, that also has a query, variables or extensions, as a GraphQL call
    does. A form's own field of that name holds what somebody typed."""
    import json as _json
    keys, operations = [], []
    stack = []                # [kind, info, the key a value is for]
    state, pos, top = "first", 0, None

    def name(start, end):
        if end - start > _JSON_NAME_MOST:
            return None
        return whole_json(_json.loads(body[start:end]))

    while True:
        m = _JSON_TOKEN.match(body, pos)
        if m is None:
            break
        pos = m.end()
        mark = m.group(1)
        if state == "done":
            return None
        if state in ("first", "value", "item"):
            if mark == b"]" and state == "item":
                info = stack.pop()[1]
            elif mark == b"{":
                if len(stack) >= _JSON_NEST_MOST:
                    return None
                stack.append(["dict", {"kind": "dict", "keys": []}, None])
                state = "key_or_close"
                continue
            elif mark == b"[":
                if len(stack) >= _JSON_NEST_MOST:
                    return None
                stack.append(["list", {"kind": "list", "items": [], "count": 0}, None])
                state = "item"
                continue
            elif mark is not None or state == "first":
                return None   # the body is one object or array
            elif m.group(2) is not None:
                end = _JSON_STRING_END.match(body, pos)
                if end is None:
                    return None
                start, pos = pos - 1, end.end()
                info = {"kind": "str"}
                # Only a call's own, the outer object's or a batch item's. It
                # is read once the call is known to be GraphQL's, below.
                call = len(stack) == 1 or (len(stack) == 2 and stack[0][0] == "list")
                if call and stack[-1][0] == "dict" and stack[-1][2] == "operationName":
                    stack[-1][1]["operation_at"] = (start, pos)
            elif m.group(3) is not None:
                info = {"kind": "float" if re.search(rb"[.eE]", m.group(3)) else "int"}
            else:
                info = {"kind": "NoneType" if m.group(4) == b"null" else "bool"}
        elif state in ("key", "key_or_close"):
            if mark == b"}" and state == "key_or_close":
                info = stack.pop()[1]
            elif m.group(2) is not None:
                end = _JSON_STRING_END.match(body, pos)
                if end is None:
                    return None
                start, pos = pos - 1, end.end()
                key = name(start, pos)
                if not isinstance(key, str):
                    return None
                keys.append(key)
                stack[-1][1]["keys"].append(key)
                stack[-1][2] = key
                state = "colon"
                continue
            else:
                return None
        elif state == "colon":
            if mark != b":":
                return None
            state = "value"
            continue
        else:                 # after a value inside an object or an array
            kind = stack[-1][0]
            if mark == b",":
                state = "key" if kind == "dict" else "value"
                continue
            if mark != (b"}" if kind == "dict" else b"]"):
                return None
            info = stack.pop()[1]
        # A value is complete. A form's own "operationName" is what somebody
        # typed, so the name is read only beside a GraphQL query, its
        # variables or its extensions.
        at = info.pop("operation_at", None) if info.get("kind") == "dict" else None
        if at is not None and {"query", "extensions", "variables"} & set(info["keys"]):
            operation = name(*at)
            if operation is None:
                return None   # a sign-in's name may be in it
            info["operation"] = operation
            operations.append(operation)
        if not stack:
            top, state = info, "done"
            continue
        parent = stack[-1]
        if parent[0] == "list":
            parent[1]["count"] += 1
            if len(stack) == 1 and len(parent[1]["items"]) < _BATCH_MOST:
                parent[1]["items"].append(info)
        state = "after"
    if state != "done" or body[pos:].strip(b" \t\r\n"):
        return None
    return top, keys, operations

# ---------------------------------------------------------------------------
# The shape of the page around a step
# ---------------------------------------------------------------------------
# What a maintainer writes a selector from is structure. Which element the
# control sits in, what its neighbors are, whether the list beside it is
# twelve rows of the same shape, whether any of it is inside a shadow root.
# None of that needs a word off the page, so none is taken.
#
# Every field of a node is one of these. A tag from the list, "custom"
# for an element a site defined, "other" for anything else. A role from
# the ARIA list. Attribute names from the list below and never a value,
# with every other attribute counted rather than named, because a site
# chooses its own attribute names and one could carry a customer number.
# Counts and booleans for the rest. Nothing is removed from a copy of the
# page. Each node is built from these lists, in the page and again here,
# and here is the one that counts, because any script on the provider's
# page can call the binding and send whatever it likes.
STRUCTURE_TAGS = frozenset(_SAFE_TAGS | set("""
html head title meta link script style address blockquote br code form
frame frameset main menu meter nav noscript object progress q s search
slot source template track wbr
""".split()) | {"custom", "other"})

STRUCTURE_ROLES = frozenset("""
alert alertdialog application article banner button cell checkbox
columnheader combobox complementary contentinfo definition dialog
directory document feed figure form grid gridcell group heading img link
list listbox listitem log main marquee math menu menubar menuitem
menuitemcheckbox menuitemradio navigation none note option presentation
progressbar radio radiogroup region row rowgroup rowheader scrollbar
search searchbox separator slider spinbutton status switch tab table
tablist tabpanel term textbox timer toolbar tooltip tree treegrid
treeitem other
""".split())

STRUCTURE_ATTRS = frozenset("""
id class href src alt title name type value role for action method target
rel tabindex disabled hidden checked selected readonly required
placeholder lang style colspan rowspan scope download open multiple
data-testid data-test-id data-test data-qa data-cy data-automation-id
aria-label aria-labelledby aria-describedby aria-controls aria-expanded
aria-selected aria-hidden aria-current aria-disabled aria-haspopup
aria-modal aria-live aria-pressed aria-checked aria-owns aria-sort
""".split())

# How much one step carries. A page of a thousand rows is summarized as
# the rows beside the control and a count of the rest, which is the part a
# selector is written from.
_SHAPE_MAX_NODES = 300
_SHAPE_MAX_SIBLINGS = 25
_SHAPE_MAX_DEPTH = 80
# The deepest an app may ask a JSON answer's keys to be kept (Recorder).
_JSON_DEPTH_MOST = 8
_SHAPE_TARGET_DEPTH = 3
# Steps that carry one. A recording is fourteen steps as a rule, and one
# that runs to hundreds does not need a picture of every page.
_SHAPE_MAX_STEPS = 80


# ---------------------------------------------------------------------------
# What runs in the page
# ---------------------------------------------------------------------------
# Capture-phase listeners for click, change and submit, and nothing else.
# It names the control it fired on and posts that back. It reads no page
# text beyond the control's own label, and never reads an input value.
_CAPTURE_JS = r"""
(bindingName, fresh) => {
  if (window.__ppRecorderInstalled) {
    // The same document in a later recording, which looks for itself.
    if (window.__ppRecorderAgain) window.__ppRecorderAgain(fresh);
    return "already";
  }
  window.__ppRecorderInstalled = true;
  let post = window[bindingName];

  // An id a build generates, which changes with every deploy. The framework
  // prefixes count only at the start. Anywhere in the value they took
  // "billing-nav" for Angular's ng- and "desc-field" for styled-components'
  // sc-, and a site's own test id was thrown over for its words (#45).
  const HASHY = /(?:[0-9]{6,})|(?:^|[-_])[a-f0-9]{8,}(?:$|[-_])|^(?:ng-|css-|sc-|jsx-|emotion-)/i;
  const stable = (v) => !!v && v.length < 80 && !HASHY.test(v);
  const nameWords = (s) => s.replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/([A-Z])([A-Z][a-z])/g, "$1 $2");
  const EDITABLE = '[contenteditable]:not([contenteditable="false" i]), ' +
    '[role~="textbox" i], [role~="searchbox" i], [role~="combobox" i]';
  const FIELDS = "input, textarea, select, " + EDITABLE;
  const LABEL_SKIP = FIELDS + ", button, option, output, meter, progress, object";
  // A part of the page that announces what changes, a status line, an alert,
  // a log. A search echoes what was typed into one, so the look for a
  // sign-in never reads its words, and neither does a label wrapped around
  // one with its field.
  const LIVE = 'output, [role~="status" i], [role~="alert" i], [role~="log" i], ' +
    '[role~="marquee" i], [role~="timer" i], [aria-live]:not([aria-live="off" i])';
  const SECRET = new RegExp(__SECRET_FIELD__, "i");
  const HIDDEN_SECRET = new RegExp(__HIDDEN_SECRET__, "i");
  const namedSecret = (el, rule) => ["name", "id"].some(attr =>
    rule.test(nameWords(el.getAttribute(attr) || "").trim()));

  const secretInput = (el) => {
    if (!el || el.localName !== "input") return false;
    if ((el.getAttribute("type") || "").toLowerCase() === "password") return true;
    const completion = el.getAttribute("autocomplete") || "";
    if (/(^|\s)(current-password|new-password|one-time-code)(\s|$)/i.test(completion))
      return true;
    return namedSecret(el, el.type === "hidden" ? HIDDEN_SECRET : SECRET);
  };

  const roleOf = (el) => {
    const explicit = el.getAttribute("role");
    if (explicit) return explicit.trim().split(/\s+/)[0];
    const tag = el.tagName.toLowerCase();
    if (tag === "a") return el.hasAttribute("href") ? "link" : null;
    if (tag === "button") return "button";
    if (tag === "select") return "combobox";
    if (tag === "textarea") return "textbox";
    if (tag === "summary") return "button";
    if (tag === "input") {
      const t = (el.getAttribute("type") || "text").toLowerCase();
      if (t === "checkbox") return "checkbox";
      if (t === "radio") return "radio";
      if (t === "submit" || t === "button" || t === "reset") return "button";
      return "textbox";
    }
    if (el.matches(EDITABLE)) return "textbox";
    return null;
  };

  // A label can wrap the very field it names. Pass over the whole field
  // before visiting any of its text nodes.
  const hiddenText = (el) => {
    const style = getComputedStyle(el);
    return style.display === "none" || style.visibility === "hidden";
  };
  // Each question is compiled once. A keypad asks one of every key.
  const compiledTests = new Map();
  const domTest = (node, expression) => {
    let compiled = compiledTests.get(expression);
    if (!compiled) {
      compiled = document.createExpression(expression, null);
      compiledTests.set(expression, compiled);
    }
    return compiled.evaluate(node, XPathResult.BOOLEAN_TYPE, null).booleanValue;
  };
  // XPath only normalizes XML whitespace. A key face can also have
  // Unicode spaces around it, including a nonbreaking space, and
  // characters that take no room at all, which a face can be padded with.
  const SPACES = "\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008" +
    "\u2009\u200a\u2028\u2029\u202f\u205f\u3000";
  const UNSEEN = "\u200b\u200c\u200d\u2060\ufeff\u00ad";
  const tidy = (of) => "normalize-space(translate(" + of + ", '" + SPACES + UNSEEN + "', '" +
    " ".repeat(SPACES.length) + "'))";
  const trimmed = tidy(".");
  const hasText = node => domTest(node, trimmed + " != ''");
  const textNodes = (el, skip, visible) =>
    document.createTreeWalker(el, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT,
      { acceptNode(node) {
        if (node.nodeType === 3) return NodeFilter.FILTER_ACCEPT;
        if (node.matches(skip + ", script, style") || (visible && hiddenText(node)))
          return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_SKIP;
      } });
  const textOutside = (el, skip, most = Infinity, visible = false) => {
    if (!el || el.closest(skip) || (visible && hiddenText(el))) return "";
    const walk = textNodes(el, skip, visible);
    let text = "";
    while (walk.nextNode()) {
      text += walk.currentNode.data;
      if (text.length > most) break;
    }
    return text;
  };
  // A label's words, never a live region's inside it. A label that is itself
  // inside one, a form in a panel the page announces, keeps its own.
  const labelText = (el) => {
    if (!el || el.closest(LABEL_SKIP) || el.matches(LIVE)) return "";
    const walk = textNodes(el, LABEL_SKIP + ", " + LIVE, false);
    let text = "";
    while (walk.nextNode()) text += walk.currentNode.data;
    return text;
  };
  const ownText = (el, most = Infinity, visible = false) => {
    if (!el || el.closest(FIELDS)) return "";
    if (el.querySelector(FIELDS)) return textOutside(el, FIELDS, most, visible);
    return el.innerText || (!visible && el.textContent) || "";
  };

  // The accessible name, the way a screen reader would say it.
  const nameOf = (el) => {
    const label = el.getAttribute("aria-label");
    if (label && label.trim()) return label.trim();
    const by = el.getAttribute("aria-labelledby");
    if (by) {
      // Inside a shadow root the label is in that root, not the document.
      const root = (el.getRootNode && el.getRootNode().getElementById) ? el.getRootNode() : el.ownerDocument;
      const parts = by.split(/\s+/)
        .map((id) => labelText(root.getElementById(id)))
        .join(" ").trim();
      if (parts) return parts;
    }
    const tag = el.tagName.toLowerCase();
    const typed = (tag === "input" || tag === "textarea" || tag === "select");
    if (typed && el.labels && el.labels.length)
      return labelText(el.labels[0]).trim();
    if (!typed && el.matches(EDITABLE)) return "";
    const alt = el.getAttribute("alt");
    if (alt && alt.trim()) return alt.trim();
    const title = el.getAttribute("title");
    if (title && title.trim()) return title.trim();
    // Not for a field. A textarea's text content is whatever was in it,
    // which on a server-rendered page is the account holder's own words,
    // and a field is named by its label or it is not named at all.
    const text = typed ? "" : ownText(el).trim();
    if (text) return text.replace(/\s+/g, " ");
    // A button's own caption, never a text field's contents. The value
    // attribute, not the property, so what somebody typed is not in it
    // even for the kinds of field that are allowed through here.
    const kind = (el.getAttribute("type") || "").toLowerCase();
    if (tag === "input" && (kind === "submit" || kind === "button" || kind === "reset"))
      return (el.getAttribute("value") || "").trim().replace(/\s+/g, " ");
    return "";
  };

  // The attributes a site's own tests find its controls by. A control can
  // carry one of these and nothing else, no role and no link. American
  // Family marks its controls with data-cy alone, and a click on the words
  // inside one was taken for the mouse wandering and thrown away, so his
  // recording of the billing tab kept one click of seven (#45).
  const TEST_IDS = ["data-testid", "data-test-id", "data-test", "data-qa",
                    "data-cy", "data-automation-id"];
  const testIdOf = (el) => {
    for (const a of TEST_IDS) {
      const v = el.getAttribute(a);
      if (v) return v;
    }
    return null;
  };

  // The roles of a control a person presses or types in. Anything else with
  // a role, a row, a list item, a region, holds other things, and its name
  // is every word inside it.
  const CONTROL_ROLES = new Set(["button", "link", "menuitem", "menuitemcheckbox",
    "menuitemradio", "tab", "checkbox", "radio", "option", "combobox", "textbox",
    "searchbox", "switch", "slider", "spinbutton", "treeitem"]);

  // Whether an element may be named by its own words. A control may, and so
  // may an element nothing marks. A container may not, one a site marks with
  // a test id or one whose role is not a control, since its words can be a
  // whole section of an account page, names, a policy number, an address
  // (review of 0.41.0). It is found by its test id or its role instead.
  const speaks = (el) => {
    const role = roleOf(el);
    if (role) return CONTROL_ROLES.has(role);
    return !testIdOf(el);
  };

  // A control's own marker, a test id, an id or a name, that is a key's
  // character or names one ("Q", "key-7", "btn7"). Asked as a yes or no.
  // A field a person types in keeps its own, which says nothing they typed.
  const TYPED = 'textarea, select, input:not([type="radio" i]):not([type="checkbox" i])' +
    ':not([type="button" i]):not([type="submit" i]):not([type="reset" i]):not([type="image" i])';
  const keyMarker = (el, attr) => !el.matches(TYPED) && !el.matches(EDITABLE) &&
    domTest(el, "@" + attr + "[" + keyTest().marker + "]");
  const testIdAttr = (el) => TEST_IDS.find((a) => el.getAttribute(a)) || "";

  // In preference order. Never a class, never a position among siblings.
  const locate = (el, words = speaks(el) ? nameOf(el) : "") => {
    const role = roleOf(el);
    const talk = speaks(el);
    const name = words.slice(0, 80);
    if (role && name) return { how: "role", role: role, name: name };
    const testid = testIdOf(el);
    if (stable(testid) && !keyMarker(el, testIdAttr(el))) return { how: "testid", value: testid };
    // A container's aria-label is its words too. A section marked with a
    // test id a build generates fell through to "Auto policy for" and the
    // policyholder's name (second review of 0.41.0).
    const label = talk ? el.getAttribute("aria-label") : "";
    if (label && label.trim()) return { how: "label", value: label.trim().slice(0, 80) };
    if (stable(el.id) && !keyMarker(el, "id")) return { how: "id", value: el.id };
    const nm = el.getAttribute("name");
    if (stable(nm) && !keyMarker(el, "name")) return { how: "name", value: nm };
    if (name) return { how: "text", value: name };
    if (role) return { how: "role", role: role };   // a container, by its role and never its words
    return { how: "unresolved", tag: el.tagName.toLowerCase() };
  };

  // One step up, out of a shadow root when there is no parent inside it.
  const up = (el) => el.parentElement ||
    (el.getRootNode && el.getRootNode() !== document ? el.getRootNode().host : null) || null;

  // Up from what was really clicked to the thing a person would say they
  // clicked, across shadow roots.
  const control = (start) => {
    // A child of a rich text field may have a role of its own.
    for (let el = start; el; el = up(el))
      if (el.nodeType === 1 && el.matches(EDITABLE)) return el;
    let el = start;
    for (let i = 0; el && i < 6; i++) {
      if (el.nodeType === 1 && (roleOf(el) || testIdOf(el)))
        return el;
      el = up(el);
    }
    return start && start.nodeType === 1 ? start : null;
  };

  // What was really clicked. The event's target is retargeted to the
  // outermost component when the click lands inside a shadow root, and
  // that component has no role and no text of its own, so every click on
  // a page built from components was thrown away as unnameable. His
  // recording of American Family's billing tab is six clicks long and
  // kept none of them (#45).
  const clicked = (ev) => {
    const path = ev.composedPath ? ev.composedPath() : [];
    let el = path.length ? path[0] : ev.target;
    if (el && el.nodeType !== 1) el = el.parentElement || (el.parentNode && el.parentNode.host) || ev.target;
    return el;
  };
  const inFrame = () => { try { return window !== window.top; } catch (e) { return true; } };

  // The shape of the page from the body down to the control, the
  // control's neighbors at every level, and a little of what is inside
  // it. Every field comes off a list or is a count or a yes or no. The
  // only look at text is whether a node has any, and only the yes or no
  // leaves this function.
  const SHAPE_TAGS = new Set(__SHAPE_TAGS__);
  const SHAPE_ROLES = new Set(__SHAPE_ROLES__);
  const SHAPE_ATTRS = new Set(__SHAPE_ATTRS__);
  // For a key, each level keeps only the way down to it and a count of the
  // rest, so where it sits among the other keys, which would tell which
  // key it is on a pad of a fixed order, is not recorded.
  const shapeOf = (ev, target, key = false) => {
    try {
      let budget = __SHAPE_MAX_NODES__, truncated = false;
      const down = (ev.composedPath ? ev.composedPath() : [])
        .filter((n) => n && n.nodeType === 1).reverse();
      const start = down.findIndex((n) => n.tagName.toLowerCase() === "body");
      if (start < 0 || down.indexOf(target) < 0) return null;
      // A slot's children are its fallback. What a person sees in it,
      // and what a click inside a web component lands on, is what was
      // assigned to it, and walking the fallback lost the path there.
      const kids = (el) => {
        if (el.tagName.toLowerCase() === "slot" && el.assignedElements) {
          const given = el.assignedElements({ flatten: true });
          if (given.length) return given;
        }
        return Array.from(el.shadowRoot ? el.shadowRoot.children : el.children);
      };
      let reached = false;
      const describe = (el) => {
        budget--;
        const tag = el.tagName.toLowerCase();
        const node = { tag: SHAPE_TAGS.has(tag) ? tag
                            : (tag.indexOf("-") > 0 ? "custom" : "other") };
        const role = (el.getAttribute("role") || "").trim().split(/\s+/)[0]
          .toLowerCase();
        if (role) node.role = SHAPE_ROLES.has(role) ? role : "other";
        const attrs = [];
        let dataOther = 0, other = 0;
        for (const a of el.getAttributeNames()) {
          if (SHAPE_ATTRS.has(a)) attrs.push(a);
          else if (a.startsWith("data-")) dataOther++;
          else other++;
        }
        node.attrs = attrs.sort();
        if (dataOther) node.data_other = dataOther;
        if (other) node.other_attrs = other;
        node.child_count = kids(el).length;
        if (el.shadowRoot) node.shadow = true;
        const box = el.getBoundingClientRect();
        const style = getComputedStyle(el);
        node.visible = box.width >= 1 && box.height >= 1
          && style.display !== "none" && style.visibility !== "hidden";
        node.text = !el.closest(FIELDS) && Array.from(el.childNodes).some(
          (c) => c.nodeType === 3 && hasText(c));
        return node;
      };
      const inside = (el, depth) => {
        const node = describe(el);
        const list = kids(el);
        const children = [];
        if (depth > 0) {
          for (const c of list.slice(0, __SHAPE_MAX_SIBLINGS__)) {
            if (budget <= 0) { truncated = true; break; }
            children.push(inside(c, depth - 1));
          }
        }
        if (children.length) node.children = children;
        if (list.length > children.length) node.more = list.length - children.length;
        return node;
      };
      const walk = (i) => {
        const el = down[i];
        if (el === target) {
          const node = inside(el, __SHAPE_TARGET_DEPTH__);
          node.target = true;
          reached = true;
          return node;
        }
        const node = describe(el);
        const list = kids(el);
        // How many a level holds would tell a key's row on a pad, the 0
        // alone on the last one.
        if (key) delete node.child_count;
        let next = -1;
        for (let j = i + 1; j < down.length && next < 0; j++)
          if (list.indexOf(down[j]) >= 0) next = j;
        const children = [];
        let shown = 0;
        for (const c of list) {
          if (next >= 0 && c === down[next]) {
            if (next - start > __SHAPE_MAX_DEPTH__) { truncated = true; continue; }
            children.push(walk(next));
            continue;
          }
          if (key) continue;
          if (budget <= 0) { truncated = true; continue; }
          if (shown >= __SHAPE_MAX_SIBLINGS__) continue;
          shown++;
          children.push(describe(c));
        }
        if (children.length) node.children = children;
        if (!key && list.length > children.length) node.more = list.length - children.length;
        return node;
      };
      const root = walk(start);
      // A shape that never reached the control says so, rather than
      // reading as a whole page with nothing pressed in it.
      return { root: root, nodes: __SHAPE_MAX_NODES__ - budget,
               truncated: truncated || !reached };
    } catch (e) {
      return null;
    }
  };

  const send = (record) => { try { post(record); } catch (e) {} };
  const unnamedStep = (action) => send({ action: action, at: Date.now() });
  const secretStep = (action) => send({ action: action,
    locator: { how: "unresolved", tag: "input" }, tag: "input",
    label: "Password", at: Date.now() });

  // A download run replaces window.print so it can keep the HTML the
  // print view would have rendered, and it does that for every page in
  // the browser. During a recording that means the person presses the
  // site's Print button and nothing at all happens, which reads as a
  // broken tool and steers them away from the one control that matters
  // most on a receipt. So the real one goes back for the duration, and
  // the fact that the page asked to print is kept, because for a receipt
  // that is the single most useful thing a maintainer can be told.
  try {
    const realPrint = window.__paperpullOriginalPrint || window.print;
    window.print = function () {
      send({ action: "print", at: Date.now() });
      try { return realPrint.apply(window, arguments); } catch (e) {}
    };
  } catch (e) {}

  document.addEventListener("click", (ev) => {
    // The window's capture listener looks for a sign-in before this runs.
    if (told) { unnamedStep("click"); return; }
    const target = clicked(ev);
    if (secretInput(target)) { secretStep("click"); return; }
    let el = control(target);
    if (!el) return;
    // A phone key's small caption can carry its own test id.
    const button = el.parentElement?.closest(KEYS);
    if (button && !el.closest(FIELDS) && singleKey(button)) el = button;
    const tag = el.tagName.toLowerCase();
    if (tag === "html" || tag === "body") return;   // a click on nothing
    // A lone key can be the password even on a page with no prompt.
    const face = singleKey(el, true);
    const label = !face && speaks(el) ? nameOf(el) : "";
    const key = face || keyLabel(label) || padPicture(el);
    const role = roleOf(el);
    const loc = key ? (role ? { how: "role", role } : { how: "unresolved", tag })
                    : locate(el, label);
    // A key that had only an id or label still counts as a control.
    const marked = testIdOf(el) || (key && (stable(el.id) ||
      stable(el.getAttribute("name")) || el.getAttribute("aria-label")?.trim()));
    send({ action: "click", locator: loc, tag: tag, key: key,
           label: key ? "" : label.slice(0, 120), at: Date.now(),
           marked: !!marked,
           in_shadow: !!(el.getRootNode && el.getRootNode() !== document),
           in_frame: inFrame(),
           structure: shapeOf(ev, el, key) });
  }, true);

  document.addEventListener("change", (ev) => {
    const el = ev.target;
    if (!el || el.nodeType !== 1) return;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute("type") || "text").toLowerCase();
    const check = type === "checkbox" || type === "radio";
    if (tag === "select" || check) {
      if (!told && tag === "select" && secretSelect(el)) tell();
      look();
      if (told) { unnamedStep(tag === "select" ? "select" : "check"); return; }
    }
    if (secretInput(el)) { secretStep("fill"); return; }
    // A choice of one letter or digit, a radio of a letter picker, is a key
    // as a click on it is, and keeps no name.
    const key = check && singleKey(el);
    const loc = key ? { how: "role", role: roleOf(el) } : locate(el);
    const label = key ? "" : nameOf(el).slice(0, 120);
    const structure = shapeOf(ev, el, key);
    if (tag === "select") {
      const opt = el.options && el.options[el.selectedIndex];
      // The option's visible label. A statement picker's options are
      // dates and years, which is the signal, and it is redacted in
      // Python on the way out like everything else.
      send({ action: "select", locator: loc, label: label,
             option: opt ? (opt.textContent || "").trim().slice(0, 60) : "",
             at: Date.now(), structure: structure });
      return;
    }
    if (check) {
      send({ action: "check", locator: loc, label: label,
             checked: !!el.checked, at: Date.now(), structure: structure });
      return;
    }
    // A typed field. That it was typed into is the fact worth keeping.
    // What was typed is never read.
    send({ action: "fill", locator: loc, label: label, at: Date.now(),
           structure: structure });
  }, true);

  // That this document shows a field for a password or a code, told by the
  // field's type and by its names, its labels and the few words around it,
  // once and before it can be sent. No key and nothing typed or filled in is
  // seen. It is not a step.
  let told = false;
  const PHRASE = "passcode|usage unique|(one.?time|einmal).?(code|pass|pin)|sms.?(code|tan)|" +
    "(verification|security|authentication|authorization|confirmation|sicherheits|best.{1,2}tigungs).?code|" +
    "code (de|d.)? ?(v.{1,2}rification|s.{1,2}curit|acc.{1,2}s|confirmation)";
  const CODE = new RegExp("passw|" + PHRASE +
    "|(^|[^a-z])(totp|mfa|2fa|tan)([^a-z]|$)");
  const NEAR = new RegExp(PHRASE + "|(^|[^a-z])(pin|tan|code)([^a-z].{0,20})?.ein(geben)?([^a-z]|$)|" +
    "(^|[^a-z])(tan|code)[^a-z].{0,30}(geschickt|gesendet)|" +
    "enter.{1,20}[^a-z]pin([^a-z]|$)|enter (the|your|this)( [a-z0-9-]+)? code|" +
    "code (that )?(we|was|has been).{0,20}sent|sent.{1,30}[^a-z]code([^a-z]|$)|digit code");
  // Codes for trips, orders, addresses and the back of a card.
  const OTHER = new RegExp("booking|reservation|[^a-z]trip|flight|order(?! to)|buchung|" +
    "bestell|cvv|cvc|credit.?card|debit.?card|card.?number|promo|coupon|voucher|gift|" +
    "discount|referral|redeem|gutschein|rabatt|zip|postal|postleit|pin[ _-]*codes?|country|area.?code|" +
    "swift|(^|[^a-z])bic|sort.?code|bank.?code|branch|invite|product|item|model|tax");
  const OTHER_WORDS = ["booking", "reservation", "trip", "flight", "order", "buchung", "bestell",
    "cvv", "cvc", "credit", "debit", "card", "promo", "coupon", "voucher", "gift", "discount",
    "referral", "redeem", "gutschein", "rabatt", "zip", "postal", "postleit", "pin", "country",
    "area", "swift", "bic", "sort", "bank", "branch", "invite", "product", "item", "model", "tax"];
  // One that is nothing else, whatever it is said to be for.
  const SURE = new RegExp("(one.?time|einmal)((?!promo|coupon|voucher|gift|discount).){0,40}?" +
    "(codes?|pass(code|word|wort)?|pin)([^a-z]|$)|sms.?(code|tan)([^a-z]|$)|usage unique");
  const says = (rule, text) => {
    const t = text.replace(/\s+/g, " ").toLowerCase();
    return SURE.test(t) || (rule.test(t) && !OTHER.test(t));
  };
  // Whether a text has any of these in it, as a yes or no, and whether any
  // text an element shows does, not a script's or a text field's.
  const lowerText = "translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')";
  const mentions = (stems, text = lowerText) => stems.map(
    (w) => "contains(" + text + ", '" + w + "')").join(" or ");
  const shows = (stems) => ".//text()[not(ancestor::script or ancestor::style or " +
    "ancestor::textarea)][" + mentions(stems) + "]";
  // What a prompt for a code or a credential has in it (NEAR, SIGN_IN, SECRET
  // and QUESTION all need one of these).
  // "pass" only as the start of a password, a passcode or a passphrase, so a
  // line that repeats "boarding pass" is not read.
  const NEAR_WORDS = ["pin", "tan", "code", "passw", "passc", "passp", "pass w", "pass c",
    "pass p", "pass-w", "pass-c", "pass_w", "pass_c", "unique", "sign", "log", "authent", "verify",
    "pw", "kennwort", "credential", "memorable", "security", "secret", "answer", "what"];
  // A live region can ask for a code or echo what was typed. Ask only for
  // a yes or no, so its text never becomes a string in the recorder.
  const liveText = "concat(' ', " + tidy("translate(" + lowerText + ", '-_:,?!.()', '         ')") + ", ' ')";
  const liveHas = (stems) => "(" + mentions(stems, liveText) + ")";
  const LIVE_PROMPT = liveHas(["usage unique", "sms code", "sms tan", "smscode", "smstan"]) + " or (" +
    liveHas(["code", " pin ", " tan ", " pass"]) + " and " + liveHas(["one time", "onetime", "einmal"]) +
    " and not(" + liveHas(["promo", "coupon", "voucher", "gift", "discount"]) + ")) or ((" +
    liveHas(["passcode"]) + " or (" + liveHas(["code", " pin ", " tan "]) + " and " +
    liveHas(["enter ", "sent ", "digit ", "rification", "security", "authentication",
      "authorization", "confirmation", "sicherheits", "tigungs", "curité", "accès", " ein",
      "geschickt", "gesendet"]) + ")) and not(" +
    liveHas(["postal", "postleit", "zip ", "promo", "coupon", "voucher", "gift", "discount",
      "booking", "reservation", "order code", "country code", "area code", "cvv", "cvc"]) + "))";
  const liveAsks = (el, most) => {
    if (!el) return false;
    const prompt = (part) => shown(part) && !part.closest(FIELDS) && domTest(part,
      "string-length(" + liveText + ") <= " + (most + 2) + " and (" + LIVE_PROMPT + ")");
    if (el.closest(LIVE)) return prompt(el);
    if (!el.querySelector(LIVE)) return false;
    const walk = document.createTreeWalker(el, NodeFilter.SHOW_ELEMENT);
    while (walk.nextNode()) {
      if (walk.currentNode.matches(LIVE) && prompt(walk.currentNode)) return true;
    }
    return false;
  };
  // The words outside live regions, when they are few and may ask for a code.
  const words = (el, most, stems = NEAR_WORDS) => {
    if (!el || el.closest(LIVE)) return "";
    const box = el.getBoundingClientRect();
    if (!box.width || !box.height) return "";
    if (stems && !domTest(el, shows(stems))) return "";
    const t = el.querySelector(LIVE) ? textOutside(el, FIELDS + ", " + LIVE, most, true)
      : ownText(el, most, true);
    return t.length > most ? "" : t;
  };
  const fieldWords = (el) => {
    const said = ["name", "id", "placeholder", "aria-label", "title"].map(
      k => el.getAttribute(k) || "");
    for (const l of el.labels || []) said.push(labelText(l).slice(0, 200));
    for (const id of (el.getAttribute("aria-labelledby") || "").split(/\s+/)) {
      const l = id && el.getRootNode().getElementById && el.getRootNode().getElementById(id);
      if (l) said.push(labelText(l).slice(0, 200));
    }
    return nameWords(said.join(" ")).replace(/\s+/g, " ");
  };
  const PIN = /(^|[^a-z])pin(?![a-z]|[\s_-]*codes?\b)/i;
  const OTP = /(^|[^a-z])otp(?:code)?(?![a-z])/i;
  const ambiguous = (text) =>
    PIN.test(text) || OTP.test(text) || /(^|[^a-z])secrets?(?![a-z])/i.test(text);
  const SIGN_IN = /(^|[^a-z])(?:(?:log|sign)[\s_-]*in|authentication|verify your identity)(?![a-z])/i;
  const CREDENTIAL = /\b(?:pin(?![ _-]*codes?\b)|pass[ _-]*(?:word|code)|memorable[ _-]+word|secret(?:[ _-]+(?:word|answer|code))?)\b/i;
  const PIN_CODE = /\bpin[ _-]*codes?\b/i;
  const PLACE_ONLY = /^(?:[\s\d.:#()-]|\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|st|nd|rd|th|no|position|pos|of)\b)*$/i;
  const ENTRY = /\b(?:enter|type|key in|tap|provide)\b/i;
  const CHOICE = /\b(?:choose|select|pick)\b/i;
  // A choice can ask for a preference. With no other evidence, the object
  // of the choice has to be the credential itself.
  const DIRECT_CHOICE = new RegExp(CHOICE.source + " (?:the |your )?" + CREDENTIAL.source +
    "(?=\\s*(?:$|\\p{P}|(?:to|below|now|again|using|on)\\b))", "iu");
  const PART = /\b(?:characters?|letters?|digits?)\b/i;
  const ANSWER = /(^|[^a-z])answers?(?![a-z])/i;
  const ANSWER_CONTEXT = /(^|[^a-z])(?:security|secret|memorable)(?![a-z])/i;
  const secretField = (own) => SECRET.test(own) ||
    (SIGN_IN.test(own) && ambiguous(own)) || (PIN.test(own) && OTP.test(own)) ||
    (/\bquestions?\b/i.test(own) && /\bsecurity\b/i.test(own)) ||
    (ANSWER.test(own) && ANSWER_CONTEXT.test(own));
  const LETTER = "(?:characters?|letters?)";
  const SELECT_SECRET = new RegExp("(^|[^a-z0-9])(?:" + LETTER + "[ _-]*\\d+|" +
    "\\d+(?:st|nd|rd|th)?[ _-]+" + LETTER + "|secret[ _-]+" + LETTER + ")" +
    "(?![a-z0-9]|\\s*(?:-|(?:of|to)\\b))", "i");
  const secretSelect = (el) => {
    const own = fieldWords(el);
    return secretField(own) || SELECT_SECRET.test(own) || namedSecret(el, /^pin$/i) ||
      (PIN.test(own) && (ENTRY.test(own) || PART.test(own) || DIRECT_CHOICE.test(own))) ||
      /^pin$/i.test(nameOf(el).trim());
  };
  // A short personal-history question beside an answer field.
  const QUESTION = /^(?:what (?:was|is) (?:the name of )?your (?:first (?:pet|school|car|job)|mother['’]s maiden name)|in what city were you born)\b[^?]*\?$/i;
  const asks = (el) => {
    const type = (el.getAttribute("type") || "text").toLowerCase();
    if (type === "password") return true;
    // A password shown as it is typed is still one.
    if (type !== "hidden" && /(^|\s)(current-password|new-password)(\s|$)/i.test(
        el.getAttribute("autocomplete") || "")) return true;
    const security = getComputedStyle(el).getPropertyValue("-webkit-text-security");
    if (security && security !== "none") return true;
    if (["text", "tel", "number"].indexOf(type) < 0) return false;
    if (/one-time-code/i.test(el.getAttribute("autocomplete") || "")) return true;
    if (/(^| )cc-/i.test(el.getAttribute("autocomplete") || "")) return false;
    // A box for each character of a code, whatever is said of it.
    let group = el.maxLength === 1 ? el.parentElement : null;
    for (let i = 0; group && i < 4; i++, group = group.parentElement) {
      const boxes = Array.from(group.getElementsByTagName("input")).filter(
        b => b.maxLength === 1);
      if (boxes.length >= 4) return boxes.length <= 8;
    }
    const own = fieldWords(el);
    if (/^[tm]pin$/i.test(el.name)) return true;
    if (PIN.test(own) || OTP.test(own) || secretField(own) || says(CODE, own)) return true;
    // A field named for a PIN can ask for one even when it says "code".
    const pinCode = /(^|[^a-z])pin[ _-]+codes?(?![a-z])/gi;
    const withoutPin = own.replace(pinCode, "$1");
    if (withoutPin !== own && !OTHER.test(withoutPin.toLowerCase())) return true;
    // One called a code in any words, unless it is a code of another kind.
    if (/(^|[^a-z])codes?([^a-z]|$)/i.test(own)) {
      // What else is beside it is read only when it may name another kind.
      const parent = el.parentElement;
      const other = parent && !parent.closest(LIVE) && domTest(parent, shows(OTHER_WORDS))
        ? textOutside(parent, FIELDS + ", " + LIVE, 400).slice(0, 400) : "";
      if (!OTHER.test((own + " " + other).toLowerCase())) return true;
    }
    if (el.closest("[role='search']") || /search|such|recherche|filter|buscar/i.test(own))
      return false;
    // Words beside it that no label ties to it, while they are few and no
    // other field is among them but the boxes of one code.
    let at = el.parentElement;
    const isAmbiguous = ambiguous(own), isAnswer = ANSWER.test(own);
    const nearby = (text) => says(NEAR, text) || (isAmbiguous && SIGN_IN.test(text)) ||
      (isAnswer && (SECRET.test(text) || QUESTION.test(text.trim())));
    const asksNearby = (part) => nearby(words(part, 400)) || liveAsks(part, 400);
    const before = (n) => asksNearby(n.previousElementSibling);
    if (before(el)) return true;
    for (let i = 0; at && i < 3; i++, at = at.parentElement) {
      if (before(at)) return true;
      const boxes = at.getElementsByTagName("input");
      if (boxes.length > 1 && (boxes.length > 8 ||
          Array.from(boxes).some(b => b.maxLength !== 1))) break;
      if (asksNearby(at)) return true;
    }
    // Or what the page itself is headed.
    return ["h1", "h2"].some(tag => Array.from(document.getElementsByTagName(tag)).some(
      h => says(NEAR, words(h, 200)) || liveAsks(h, 200)));
  };
  const shown = (el) => {
    const box = el.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && getComputedStyle(el).visibility !== "hidden";
  };
  // A keypad may have only an instruction and buttons. Read the prompt
  // outside controls, including when part of it is in an inline element.
  const PROMPT_SKIP = LABEL_SKIP + ', a, [role~="button" i], script, style, ' + LIVE;
  const NUMBERED_LETTERS = /\b(?:provide|tap) (?:the )?letters? \d+\b/i;
  const KEYS = 'button, [role~="button" i], input[type="button" i], input[type="submit" i], a[href]';
  // A key is one letter or digit in any script, on its face, in its
  // aria-label or title, or in the picture it shows. A phone key adds a
  // caption of a few capitals ("7 PQRS", "0 +"), and a key can be named
  // as "Digit 7". Each is asked of the page as a yes or no, so the
  // character on the key is never read here. Everything in the basic
  // plane that is neither a letter nor a digit is listed once, the first
  // time a key is asked about.
  const KEY_WORDS = "|digit|key|number|num|button|btn|taste|ziffer|zahl|chiffre|touche|tecla|" +
    "numero|n\u00famero|cijfer|toets|letter|character|char|";
  // A screen reader's caption can spell the digit out.
  const SPELLED = "|zero|one|two|three|four|five|six|seven|eight|nine|";
  const PHONE_LETTERS = "|ABC|DEF|GHI|JKL|MNO|PQRS|TUV|WXYZ|+|";
  let keyTests = null;
  const keyTest = () => {
    if (keyTests) return keyTests;
    let every = "";
    for (let c = 0x21; c < 0xfffe; c++)
      if (c < 0xd800 || c > 0xdfff) every += String.fromCharCode(c);
    const marks = "concat('" + every.replace(/[\p{L}\p{N}\p{M}\s']/gu, "") + "', \"'\")";
    const one = (s) => "(string-length(" + s + ") = 1 and not(contains(" + marks + ", " + s + ")))";
    const lower = (s) => "translate(" + s + ", 'ABCDEFGHIJKLMNOPQRSTUVWXYZ\u00da', " +
      "'abcdefghijklmnopqrstuvwxyz\u00fa')";
    const word = (s) => "(" + s + " != '' and contains('" + KEY_WORDS + "', concat('|', " +
      lower(s) + ", '|')))";
    const spelled = (s) => "(" + s + " != '' and contains('" + SPELLED + "', concat('|', " +
      lower(s) + ", '|')))";
    const digit = (s) => "(" + one(s) + " or " + spelled(s) + ")";
    // Only the letters a phone key carries. "3 PDF" is a count of files.
    const caption = (s) => "(" + s + " != '' and contains('" + PHONE_LETTERS + "', concat('|', " +
      s + ", '|')))";
    const keyOf = (s) => {
      const head = "substring-before(" + s + ", ' ')", tail = "substring-after(" + s + ", ' ')";
      return "(" + digit(s) + " or (" + word(head) + " and " + digit(tail) + ") or (" +
        one(head) + " and (" + caption(tail) + " or " + spelled(tail) + " or " + word(tail) + ")))";
    };
    const key = keyOf(trimmed);
    // A marker joins its words with - _ . or : and may run them together.
    const joined = tidy("translate(., '-_.:', '    ')");
    const last = "substring(" + joined + ", string-length(" + joined + "))";
    const rest = "substring(" + joined + ", 1, string-length(" + joined + ") - 1)";
    keyTests = {
      key: key, one: digit(trimmed), word: word(trimmed),
      caption: "(" + caption(trimmed) + " or " + spelled(trimmed) + " or " + word(trimmed) + ")",
      attrs: "@aria-label[" + key + "] | @title[" + key + "] | " +
        "id(@aria-labelledby[not(contains(normalize-space(.), ' '))])[" + key + "]",
      inValue: "@value[" + key + "]",
      marker: "(" + keyOf(joined) + " or (string-length(" + joined + ") > 1 and " + one(last) +
        " and " + word(tidy(rest)) + "))",
      picture: "@alt[" + key + "] | .//img/@alt[" + key + "] | " +
        ".//*[local-name() = 'svg' or @role = 'img']/@aria-label[" + key + "]",
    };
    return keyTests;
  };
  // Whether the control shows any words at all.
  const showsText = (el) => {
    const walk = textNodes(el, FIELDS, true);
    while (walk.nextNode()) if (hasText(walk.currentNode)) return true;
    return false;
  };
  // A face of one key, with nothing after it but a phone key's caption or
  // a screen reader's "digit" or "seven".
  // "3 Documents" and the "D" of "Download" are words, not keys.
  const keyFace = (el, skip = FIELDS) => {
    const test = keyTest();
    const walk = textNodes(el, skip, true);
    let at = 0;     // 1 after "Digit", 2 after the key, 3 after its caption
    while (walk.nextNode()) {
      const node = walk.currentNode;
      if (!hasText(node)) continue;
      if (at === 0 && domTest(node, test.key)) at = 2;
      else if (at === 0 && domTest(node, test.word)) at = 1;
      else if (at === 1 && domTest(node, test.one)) at = 2;
      else if (at === 2 && domTest(node, test.caption)) at = 3;
      else return false;
    }
    return at >= 2;
  };
  // Ask for a boolean. Only buttons can contribute a value attribute.
  const singleKey = (el, useAccessibleName = false) => {
    const test = keyTest();
    // An input button's value is its face. A button's is what it sends,
    // "2" for a Next that goes to page 2, and its face is its content.
    if (el.matches('input[type="button" i], input[type="submit" i], input[type="reset" i]') &&
        domTest(el, test.inValue)) return true;
    // A radio or a checkbox is named by its own attributes or its label.
    if (el.matches('input[type="radio" i], input[type="checkbox" i]')) {
      if (domTest(el, test.attrs) || Array.from(el.labels || []).some((l) =>
          showsText(l) ? keyFace(l) : domTest(l, test.picture))) return true;
      // One nothing names, whose value or the words beside it are a key.
      if ((el.labels && el.labels.length) || nameOf(el)) return false;
      if (domTest(el, test.inValue)) return true;
      return [el.previousElementSibling, el.nextElementSibling].some((n) =>
        n && !n.matches(FIELDS) && showsText(n) && keyFace(n));
    }
    if (el.closest(FIELDS)) return false;
    if (domTest(el, test.attrs)) return true;
    // A count hidden from the accessible name can sit inside a named button.
    const named = useAccessibleName && domTest(el, "@aria-label[" + trimmed + " != ''] | " +
                                                   "id(@aria-labelledby)[" + trimmed + " != '']");
    const skip = named ? FIELDS + ', [aria-hidden="true" i]' : FIELDS;
    return showsText(el) ? keyFace(el, skip) : domTest(el, test.picture);
  };
  // A key that is only a picture nobody named, as on a pad that draws its
  // digits in a new order each time.
  const pictureKey = (el) => !el.closest(FIELDS) && !showsText(el) &&
    !domTest(el, "@aria-label[" + trimmed + " != ''] | @title[" + trimmed + " != ''] | " +
                 "id(@aria-labelledby)[" + trimmed + " != '']") &&
    (!!el.querySelector("img, svg, canvas, picture") ||
     getComputedStyle(el).backgroundImage !== "none");
  // An unnamed picture among at least three other keys, a letter picker or
  // a pad drawn in pictures. A lone icon keeps its id.
  const padPicture = (el) => {
    if (!pictureKey(el)) return false;
    for (let group = el.parentElement, i = 0; group && i < 3; group = group.parentElement, i++) {
      const walk = document.createTreeWalker(group, NodeFilter.SHOW_ELEMENT);
      let keys = 0;
      for (let walked = 0; walk.nextNode(); walked++) {
        if (walked > PAD_MOST) return false;
        const k = walk.currentNode;
        if (k.matches(KEYS) && (k === el || singleKey(k) || pictureKey(k)) && ++keys >= 4) return true;
      }
    }
    return false;
  };
  // A name the click handler already read, which is a key's.
  const keyLabel = (label) => {
    const said = label.replace(/[\u200b-\u200d\u2060\ufeff\u00ad]/g, "").replace(/\s+/g, " ").trim();
    const listed = (list, w) => list.includes("|" + w.toLowerCase() + "|");
    const one = (w) => /^[\p{L}\p{N}]$/u.test(w) || listed(SPELLED, w);
    if (/^.$/u.test(said) || one(said)) return true;
    const [first, second, more] = said.split(" ");
    if (more !== undefined || second === undefined) return false;
    return (listed(KEY_WORDS, first) && one(second)) || (/^[\p{L}\p{N}]$/u.test(first) &&
      (PHONE_LETTERS.includes("|" + second + "|") || listed(SPELLED, second) || listed(KEY_WORDS, second)));
  };
  const PAD_MOST = 400;
  const PAGE_LABEL = /^(?:(?:next|prev(?:ious)?)(?: page)?$|pages?\b)/i;
  // Beside a prompt that asks for the credential, a pad's own Next is no page.
  const ASKED_PAGE_LABEL = /^(?:(?:next|prev(?:ious)?) page$|prev(?:ious)?$|pages?\b)/i;
  const PAGE_NAV = 'nav, [role~="navigation" i], .pagination, [aria-label*="pagination" i], ' +
    '[aria-label^="page " i], [aria-label="pages" i]';
  const pageLabel = (el, asked = false) => {
    if (!el || !shown(el)) return false;
    const rule = asked ? ASKED_PAGE_LABEL : PAGE_LABEL;
    if (rule.test(el.getAttribute("aria-label") || "")) return true;
    // Read only when it may say so.
    if (!domTest(el, shows(["next", "prev", "page"]))) return false;
    return rule.test(textOutside(el, el.matches(KEYS + ", a") ? FIELDS : PROMPT_SKIP,
                                 40, true).trim());
  };
  const keypad = (beside, asked = false) => {
    let before = beside.previousElementSibling, after = beside.nextElementSibling;
    const keys = [];
    if (beside.matches(KEYS)) {
      keys.push(beside);
      while (before && before.matches(KEYS)) {
        if (keys.length > PAD_MOST) return false;
        keys.push(before);
        before = before.previousElementSibling;
      }
      while (after && after.matches(KEYS)) {
        if (keys.length > PAD_MOST) return false;
        keys.push(after);
        after = after.nextElementSibling;
      }
    } else {
      // A pad is a small part of a page. A whole section beside a prompt
      // is not walked to its end.
      const walk = document.createTreeWalker(beside, NodeFilter.SHOW_ELEMENT);
      for (let walked = 0; walk.nextNode(); walked++) {
        if (walked > PAD_MOST) return false;
        if (walk.currentNode.matches(KEYS)) keys.push(walk.currentNode);
      }
    }
    const visible = keys.filter(k =>
      !k.parentElement?.closest(FIELDS) && !k.matches(EDITABLE) && shown(k));
    const rule = asked ? ASKED_PAGE_LABEL : PAGE_LABEL;
    const pageText = n => n && n.nodeType === 3 && domTest(n, mentions(["next", "prev", "page"])) &&
      rule.test(n.data.trim());
    if (visible.length < 4 || visible.some(k => k.closest(PAGE_NAV) ||
        rule.test(k.getAttribute("aria-label") || "") ||
        pageText(k.previousSibling) || pageText(k.nextSibling))) return false;
    const others = visible.filter(k => !singleKey(k) && !pictureKey(k));
    const singles = visible.length - others.length;
    const paged = (k) => pageLabel(k, asked);
    if (singles < 4 || singles <= others.length || others.concat(before, after).some(paged))
      return false;
    return beside.matches(KEYS) || (!paged(beside) &&
      !Array.from(beside.getElementsByTagName("a")).some(paged));
  };
  const inlinePrompt = (node) => node.nodeType !== 1 ||
    (node.matches("b, em, i, span, strong") && !node.matches(PROMPT_SKIP) &&
     !node.querySelector(KEYS + ", select"));
  const HELP_QUESTION = /[^.?!]*\b(?:forgot(?:ten)?|lost|trouble|problems?|help|reset)\b[^.?!]*\?/gi;
  // Whether text names a credential, asked of the page as a yes or no, so
  // words that name none, a result line or a heading, are never read.
  // Each as a whole word, so "boarding pass" or "shipping" in a line that
  // repeats a search is never read.
  const PROMPT_WORDS = [" pin ", " password", " passcode", " pass word", " pass code",
    " memorable ", " letter", " secret"];
  const PUNCTUATION = "\t\n\r.,;:!?()[]{}/\\|_*+=<>@#$%^&~`\"\u2018\u2019\u201c\u201d\u00ab\u00bb-" +
    "0123456789" + SPACES + UNSEEN;
  // The apostrophe too, which an XPath string can hold only through concat.
  const asWords = "concat(' ', translate(., concat('ABCDEFGHIJKLMNOPQRSTUVWXYZ" + PUNCTUATION +
    "', \"'\"), 'abcdefghijklmnopqrstuvwxyz" + " ".repeat(PUNCTUATION.length + 1) + "'), ' ')";
  const PROMPT_TEST = "text()[" + PROMPT_WORDS.map((w) => "contains(" + asWords + ", '" + w + "')")
    .join(" or ") + "]";
  const keypadPrompt = (el) => {
    if (!el.firstChild || el.closest(PROMPT_SKIP)) return false;
    if (!Array.prototype.some.call(el.childNodes, n => n.nodeType === 3) ||
        !domTest(el, PROMPT_TEST)) return false;
    const clue = Array.from(el.childNodes).find(n => n.nodeType === 3 &&
      (CREDENTIAL.test(n.data) || ENTRY.test(n.data) || CHOICE.test(n.data)));
    if (!clue || !shown(el)) return false;
    // Collect just the text and emphasis beside the control.
    let first = clue;
    while (first.parentElement && inlinePrompt(first.parentElement)) first = first.parentElement;
    while (first.previousSibling && inlinePrompt(first.previousSibling)) first = first.previousSibling;
    let text = "", beside = first;
    while (beside && inlinePrompt(beside) && text.length <= 200) {
      if (beside.nodeType === 3) text += beside.data;
      if (beside.nodeType === 1) text += textOutside(beside, PROMPT_SKIP, 200, true);
      beside = beside.nextSibling;
    }
    if (text.length > 200) return false;
    beside = beside || first.parentElement?.nextElementSibling;
    // "Forgot your PIN?" offers help. It does not ask for the PIN.
    text = text.replace(/\s+/g, " ").replace(HELP_QUESTION, " ");
    const named = CREDENTIAL.test(text);
    // "PIN code" is also a postal code, so it asks for a PIN only when a
    // pad is beside it and the words ask for it to be entered.
    const pinCode = !named && PIN_CODE.test(text);
    const parts = (named && PART.test(text)) || NUMBERED_LETTERS.test(text);
    if (!named && !parts && !pinCode) return false;
    const entry = (named || pinCode) && (ENTRY.test(text) || DIRECT_CHOICE.test(text));
    if (!parts && !entry && (pinCode || CHOICE.test(text))) return false;
    let control = beside;
    if (control?.childElementCount === 1 && !control.matches("label, select"))
      control = control.firstElementChild;
    if (control?.localName === "label") {
      const select = control.control;
      if (!select || !(control.contains(select) || control.nextElementSibling === select)) return false;
      control = select;
    }
    // A dropdown beside a prompt that asks for the credential is a part of
    // it, when it is named for no more than its place, "First" or "2nd".
    // "Statement year" after "Enter your PIN at any ATM" is not.
    if (control?.localName === "select" && shown(control)) {
      const own = fieldWords(control), said = nameOf(control).trim();
      // "First" with an id of "choice" is still named for its place.
      const place = said ? PLACE_ONLY.test(said) : PLACE_ONLY.test(own);
      return (named || parts) && (PART.test(own) || (entry && place) ||
        (parts && (ENTRY.test(text) || CHOICE.test(text))));
    }
    // Dropdowns for the characters asked for, together in one wrapper.
    if (parts && control?.nodeType === 1 && !control.matches("label, select")) {
      const walk = document.createTreeWalker(control, NodeFilter.SHOW_ELEMENT);
      for (let walked = 0; walked <= PAD_MOST && walk.nextNode(); walked++)
        if (walk.currentNode.localName === "select" && shown(walk.currentNode)) return true;
    }
    // The pad and prompt can have separate wrappers inside the same form
    // or dialog. Keep a footer's or sidebar's advice inside its landmark.
    for (let at = first, depth = 0; at && depth <= 4; at = at.parentElement, depth++) {
      if (at.nodeType === 1 && at.matches("body, main, form, dialog, aside, footer, nav, [role=dialog]"))
        break;
      for (const side of ["nextElementSibling", "previousElementSibling"]) {
        let neighbor = at[side];
        for (let i = 0; neighbor && i < 4; i++, neighbor = neighbor[side])
          if (keypad(neighbor, entry)) return true;
      }
    }
    return false;
  };
  // A group of keys whose own name asks for the credential, "Enter your PIN",
  // with no words of the prompt shown beside it.
  const namedPad = (el) => {
    if (el.matches(FIELDS + ", " + KEYS) || !domTest(el, "@aria-label[" +
        PROMPT_WORDS.map((w) => "contains(" + asWords + ", '" + w + "')").join(" or ") + "]"))
      return false;
    const said = el.getAttribute("aria-label").replace(/\s+/g, " ");
    const named = CREDENTIAL.test(said) || PIN_CODE.test(said);
    if (!named || !(ENTRY.test(said) || DIRECT_CHOICE.test(said))) return false;
    return shown(el) && keypad(el, true);
  };
  // Whether this is a frame the page keeps and does not show. One on another
  // host cannot see its own style, so there only its size tells.
  const kept = () => {
    if (window.innerWidth < 1 || window.innerHeight < 1) return true;
    try {
      for (let w = window; w.frameElement; w = w.parent)
        if (w.parent.getComputedStyle(w.frameElement).visibility === "hidden") return true;
    } catch (e) {}
    return false;
  };
  let watch = null;
  const notice = (root) => {
    if (watch) watch.observe(root, { subtree: true, childList: true, characterData: true,
      attributes: true, attributeFilter: ["class", "style", "hidden", "type", "open",
        "autocomplete", "name", "id", "placeholder", "title", "aria-label",
        "aria-labelledby"] });
  };
  // Fields and keypad prompts, in each open shadow root too.
  const seen = (root) => {
    if (kept()) return false;
    const walk = document.createTreeWalker(root, 1);
    while (walk.nextNode()) {
      const el = walk.currentNode;
      if (el.localName === "input" &&
          (el.type === "hidden" ? namedSecret(el, HIDDEN_SECRET) : asks(el) && shown(el))) return true;
      if (el.localName === "select" && shown(el) && secretSelect(el)) return true;
      if (keypadPrompt(el) || namedPad(el)) return true;
      if (el.shadowRoot) {
        notice(el.shadowRoot);        // a change in there reaches no one outside
        if (seen(el.shadowRoot)) return true;
      }
    }
    return false;
  };
  const tell = () => {
    told = true;
    send({ action: "sign_in" });
  };
  const look = () => {
    if (window.__ppRecorderOver) { told = true; if (watch) watch.disconnect(); }
    if (told) return;
    // A frame of this host the page may just have shown does not notice.
    for (let i = 0; i < window.frames.length; i++)
      try { const f = window.frames[i].__ppRecorderLook; if (f) f(); } catch (e) {}
    try {
      if (seen(document)) tell();
    } catch (e) {}
  };
  window.addEventListener("focusin", look, true);
  window.addEventListener("click", look, true);
  window.addEventListener("submit", look, true);
  window.addEventListener("resize", look, true);
  // At once when the page changes, and then at most every 50 ms.
  let resting = false, again = false;
  const changed = () => {
    if (told) return;
    if (resting) { again = true; return; }
    look();
    resting = true;
    setTimeout(() => {
      resting = false;
      if (again) { again = false; changed(); }
    }, 50);
  };
  try {
    watch = new MutationObserver(changed);
  } catch (e) {}
  const begin = (fresh) => {
    post = window[bindingName];
    window.__ppRecorderOver = false;
    if (fresh) window.__ppRecorderSignedInBefore = false;
    told = !!window.__ppRecorderSignedInBefore;
    notice(document);
    look();
  };
  window.__ppRecorderAgain = begin;
  window.__ppRecorderLook = look;
  // The recording saw a sign-in in another document. This one keeps no name.
  window.__ppRecorderSignedIn = () => { window.__ppRecorderSignedInBefore = told = true; };
  begin(fresh);

  document.addEventListener("submit", (ev) => {
    // On a pad of one form for each key, which form went is the key.
    if (told) { unnamedStep("submit"); return; }
    const el = ev.target;
    const id = el && testIdOf(el);
    const loc = stable(id) ? { how: "testid", value: id } : { how: "role", role: "form" };
    send({ action: "submit", locator: loc,
           at: Date.now(), structure: el ? shapeOf(ev, el) : null });
  }, true);

  return "installed";
}
"""


def _fill_capture_js(js: str) -> str:
    """Write the shared shape lists and secret words into the page script."""
    import json as _json
    for key, value in (
            ("__SECRET_FIELD__", _json.dumps(_SECRET_FIELD)),
            ("__HIDDEN_SECRET__", _json.dumps(_HIDDEN_SECRET)),
            ("__SHAPE_TAGS__", _json.dumps(sorted(STRUCTURE_TAGS))),
            ("__SHAPE_ROLES__", _json.dumps(sorted(STRUCTURE_ROLES))),
            ("__SHAPE_ATTRS__", _json.dumps(sorted(STRUCTURE_ATTRS))),
            ("__SHAPE_MAX_NODES__", str(_SHAPE_MAX_NODES)),
            ("__SHAPE_MAX_SIBLINGS__", str(_SHAPE_MAX_SIBLINGS)),
            ("__SHAPE_MAX_DEPTH__", str(_SHAPE_MAX_DEPTH)),
            ("__SHAPE_TARGET_DEPTH__", str(_SHAPE_TARGET_DEPTH))):
        js = js.replace(key, value)
    return js


_CAPTURE_JS = _fill_capture_js(_CAPTURE_JS)
_FRESH_CAPTURE_JS = "bindingName => (%s)(bindingName, true)" % _CAPTURE_JS.strip()

# Once a sign-in showed, every document is told as it starts, so a later one
# never sends a control's name, an option or a key to be blanked here (#399).
_SIGNED_IN_JS = ("() => { window.__ppRecorderSignedInBefore = true;"
                 " if (window.__ppRecorderSignedIn) window.__ppRecorderSignedIn(); return true; }")

# The most nodes a shape may hold on the way out. The page keeps to
# _SHAPE_MAX_NODES but always finishes the path down to the control, so
# the ceiling here leaves room for that path. It exists for a page that
# ignores the rules, not for one that follows them.
_SHAPE_CEILING = _SHAPE_MAX_NODES + _SHAPE_MAX_DEPTH + 60


def _timestamp(value) -> Optional[int]:
    """A step's time in milliseconds, or None.

    Copied as the page sent it, any script on the page could write a card
    number into the file through it, since the binding is on window. A
    number in range is a time, and anything else is nothing."""
    if isinstance(value, bool):
        return None
    try:
        n = int(value) if isinstance(value, (int, float)) else None
    except (OverflowError, ValueError):
        return None
    return n if n is not None and 0 <= n < 10 ** 14 else None


def clean_structure(raw) -> Optional[dict]:
    """A step's shape, rebuilt from the lists and nothing else.

    What the page sent is read for its fields and never copied. A tag not
    on the list is "other", a role not on the list is "other", an
    attribute name not on the list is not there, a count is a bounded
    count, and a yes or no is True only when it is exactly True. A string
    the page invented has nowhere to go."""
    if not isinstance(raw, dict) or not isinstance(raw.get("root"), dict):
        return None
    budget = [_SHAPE_CEILING]
    cut = [raw.get("truncated") is True]

    def node(r, depth):
        if not isinstance(r, dict):
            return None
        if budget[0] <= 0 or depth > _SHAPE_MAX_DEPTH + _SHAPE_TARGET_DEPTH:
            cut[0] = True
            return None
        budget[0] -= 1
        tag = r.get("tag")
        out = {"tag": Fixed(tag if isinstance(tag, str) and tag in STRUCTURE_TAGS
                            else "other")}
        role = r.get("role")
        if role is not None:
            out["role"] = Fixed(role if isinstance(role, str)
                                and role in STRUCTURE_ROLES else "other")
        attrs = r.get("attrs")
        out["attrs"] = sorted({Fixed(a) for a in attrs if isinstance(a, str)
                               and a in STRUCTURE_ATTRS}) \
            if isinstance(attrs, list) else []
        for key in ("data_other", "other_attrs", "child_count", "more"):
            if key in r:
                out[key] = _count(r[key])
        out["visible"] = r.get("visible") is True
        for key in ("text", "target", "shadow"):
            if r.get(key) is True:
                out[key] = True
        kids = r.get("children")
        if isinstance(kids, list):
            if len(kids) > _SHAPE_MAX_SIBLINGS + 1:
                cut[0] = True
            children = [c for c in (node(k, depth + 1)
                                    for k in kids[:_SHAPE_MAX_SIBLINGS + 1])
                        if c is not None]
            if children:
                out["children"] = children
        return out

    root = node(raw["root"], 0)
    if root is None:
        return None

    def has_target(n):
        return n.get("target") or any(has_target(c)
                                       for c in n.get("children") or ())
    # A shape with no control in it lost the path somewhere, and says so
    # whatever the page claimed.
    return {"root": root, "nodes": _SHAPE_CEILING - budget[0],
            "truncated": cut[0] or not has_target(root)}


# The password fields the backstop counts. Every one in the page, unless a
# provider's site module sets PASSWORD_FIELD to DRAWN_PASSWORD_FIELD because
# its pages keep a sign-in window they never draw, as Consorsbank's do
# (#178). Then only the fields the page draws with a box are counted. Any
# other value is the strict one, so a site module cannot switch it off.
PASSWORD_FIELD = "input[type='password']"
DRAWN_PASSWORD_FIELD = "input[type='password']:visible"

NOT_READ = "not read, a sign-in"
NOT_NOTED = "not read, not seen being sent"
NOT_CHECKED = "not read, its names could not be told"
# A field for a one-time code, as a page that says so marks it.
_CODE_FIELD = "input[autocomplete~='one-time-code' i]:visible"
# How many requests may be waiting for their answer at once.
_MOST_UNANSWERED = 1000


# A parameter that carries what somebody typed into a search.
_SEARCH_PARAM = re.compile(r"^\s*(?:q|s|kw|term|terms|text|find|lookup|suche|recherche|buscar)\s*$|"
                           r"(?:^|[^a-z])(?:search|query|keywords?|such(?:begriff|e)?)(?![a-z])", re.I)
# A key's name in an address, one character or a digit spelled out.
_SPELLED_DIGITS = frozenset("zero one two three four five six seven eight nine".split())


def _masked(text) -> str:
    """Every letter an a and every digit a 9, whatever the word list holds."""
    return re.sub(r"\d", "9", re.sub(r"[^\W\d_]", "a", str(text or "")))


def _names_a_key(text) -> bool:
    text = str(text or "").strip()
    return len(text) == 1 or text.lower() in _SPELLED_DIGITS


def _keys_hidden(names) -> list:
    return sorted(_masked(n) if _names_a_key(n) else n for n in names)


def _without_keys(url) -> str:
    """An address with each part of its path that may name a key, one
    letter or digit or a digit spelled out, as its shape."""
    from urllib.parse import unquote, urlsplit, urlunsplit
    try:
        parts = urlsplit(str(url or ""))
    except ValueError:
        return ""
    path = "/".join(_masked(p) if _names_a_key(unquote(p)) else p for p in parts.path.split("/"))
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _path_of(url) -> str:
    from urllib.parse import urlsplit
    return urlsplit(_without_query(url)).path.lower()


def _without_query(url) -> str:
    return re.split(r"[?#]", str(url or ""), maxsplit=1)[0]


class Recorder:
    """One recording, on one page, of one person's path to a document."""

    def __init__(self, page, *,
                 is_safe_url: Callable[[str], bool],
                 looks_signed_out: Optional[Callable] = None,
                 is_safe_control: Optional[Callable[[str], bool]] = None,
                 provider: str = "", words=None, include_html: bool = False,
                 password_field: str = PASSWORD_FIELD, json_depth: int = 3,
                 signed_in_paths=(), sign_in_hosts=()):
        self.page = page
        self._is_safe_url = is_safe_url
        self._looks_signed_out = looks_signed_out
        self._is_safe_control = is_safe_control
        self._password_field = (DRAWN_PASSWORD_FIELD if password_field == DRAWN_PASSWORD_FIELD
                                else PASSWORD_FIELD)
        self._include_html = include_html
        # How many levels of a JSON answer's keys are kept. A GraphQL answer
        # spends three on data, the query and its list before the fields of
        # one item, so an app on GraphQL asks for more (Scalable Capital,
        # #170). Keys only, each through the word list, and never a value.
        self._json_depth = max(3, min(int(json_depth or 3), _JSON_DEPTH_MOST))
        self.provider = provider
        # The app's own words on top of the fixed list, its name and its
        # site module's, so "PayPal" in an address reads as itself.
        self.words = frozenset(words) if words is not None else words_for(provider)
        self.steps: list = []
        self.requests: list = []
        self.dropped = {"repeat": 0, "unresolved": 0, "off_host_request": 0,
                        "malformed": 0}
        self._binding = "__ppRecorderPost"
        # Every tab being recorded, and new tabs waiting for an address.
        self._watched: list = []
        self._unaddressed: set = set()
        # The first address of each tab the provider's own page opened.
        self._provider_popups: dict = {}
        # Each request sent and not answered yet, with whether the page that
        # sent it was at a sign-in. None until that is known.
        self._sent: dict = {}
        # Whether a tab showed a field for a password or a code since this
        # began. From then on no request and no answer is read, in any tab,
        # since what a sign-in gives may be handed from one to another.
        self._sign_in_seen = False
        # The init scripts that tell later documents about this sign-in.
        self._told_pages: dict = {}
        self._began_at = None
        self._signed_in_paths = tuple(signed_in_paths)
        self._sign_in_hosts = frozenset(sign_in_hosts)
        self._started = False
        self._stopping = False
        self._stopped = False

    # -- gating ------------------------------------------------------------

    def refusal(self) -> Optional[str]:
        """Why this page may not be recorded, or None. Public so an app can
        say it before offering the button."""
        try:
            url = self.page.url or ""
        except Exception:
            return "the page could not be read"
        if not self._is_safe_url(url):
            return ("this is not a page on the provider's own site, so nothing "
                    "here would be recorded")
        if self._looks_signed_out is not None:
            try:
                if self._looks_signed_out(self.page):
                    return ("you are not signed in yet. Sign in, open the "
                        "page with your documents on it, and start again")
            except Exception:
                pass
        try:
            # Every field in the page, or for a provider that keeps a sign-in
            # window it never draws, the fields the page draws (#178).
            if self.page.locator(self._password_field).count() > 0:
                return ("there is a password field on this page, so recording "
                        "will not start here. Finish signing in first.")
        except Exception:
            # This is the backstop, and a backstop that cannot run is not one.
            # The check above it swallows its own failure on purpose, because a
            # provider's looks_signed_out being unwell should not take the
            # feature away. Nothing is left under this one, so it refuses.
            return ("the page could not be checked for a sign-in form just "
                    "now, so recording will not start. Try again in a moment.")
        return None

    # -- running -----------------------------------------------------------

    def start(self) -> None:
        if self._started:
            return
        why = self.refusal()
        if why:
            raise RuntimeError(why)
        if self._looks_signed_out is not None:
            self._began_at = _without_query(self.page.url)     # it said signed in
        self.page.expose_binding(self._binding, self._on_event)
        self._arm()
        self._install_in(self.page, fresh=True)
        self.page.on("framenavigated", self._on_navigated)
        self.page.on("request", self._on_request)
        self.page.on("response", self._on_response)
        self.page.on("requestfailed", self._forget_request)
        self.page.on("download", self._on_download)
        self._watched.append(self.page)
        try:
            self.page.context.on("page", self._on_new_tab)
        except Exception:
            pass
        self._started = True

    def _arm(self) -> None:
        """The capture script on every document this page loads from here
        on, put there by the browser itself before any page script runs.

        Re-installing it by hand when a navigation is noticed was not
        enough and could not be. A click that navigates replaces the
        document and takes its listeners with it, and the notice that it
        happened arrives, if at all, after the next page is already in
        front of the person. Costco's first click navigated and the
        recording went silent for the next sixty-six seconds. Proved in a
        browser against three pages that link to each other before this
        was written."""
        import json as _json
        try:
            self.page.add_init_script(
                "(%s)(%s);" % (_CAPTURE_JS.strip(), _json.dumps(self._binding)))
        except Exception:
            pass

    def _install(self) -> None:
        """The same script on the document that is already here, which an
        init script alone would not reach. It is idempotent."""
        self._install_in(self.page)

    def _run_in(self, frame, script: str) -> None:
        """One frame that does not answer is waited for a second and no more."""
        try:
            if getattr(frame, "parent_frame", None) is None:
                frame.evaluate(script, self._binding)
            else:
                # Its time covers the script itself, as evaluate's does not.
                frame.wait_for_function(script.strip(), arg=self._binding,
                                        timeout=1000, polling=100)
        except Exception:
            pass

    def _frames_of(self, page) -> list:
        try:
            return list(page.frames)
        except Exception:
            return [page]

    def _install_in(self, page, *, fresh: bool = False) -> None:
        """In each frame the page already holds, since a sign-in may open in
        one, and an init script reaches only the documents to come."""
        for frame in self._frames_of(page):
            self._run_in(frame, _FRESH_CAPTURE_JS if fresh else _CAPTURE_JS)
            # Once a sign-in showed, a document that came after it is told,
            # here as it is noticed and from then on as each one starts, so
            # none sends a name, an option or a key to be blanked (#399).
            # Never from the binding's own call, which would wait on itself.
            if self._sign_in_seen:
                self._run_in(frame, _SIGNED_IN_JS)
        if self._sign_in_seen and page not in self._told_pages:
            self._told_pages[page] = None
            try:
                self._told_pages[page] = page.add_init_script("(%s)();" % _SIGNED_IN_JS)
            except Exception:
                pass

    def stop(self) -> dict:
        if self._stopped:
            return self.report()
        # Each call below waits on the browser, and what happens meanwhile is
        # handed out, so nothing new is taken up from here on.
        self._stopping = True
        for page in self._unaddressed.copy():
            self._leave_unaddressed(page)
        for watched in list(self._watched):
            for event, handler in (("framenavigated", self._on_navigated),
                                   ("request", self._on_request),
                                   ("response", self._on_response),
                                   ("requestfailed", self._forget_request),
                                   ("download", self._on_download)):
                try:
                    watched.remove_listener(event, handler)
                except Exception:
                    pass
            # Its capture script is told to stop posting too, or a tab the
            # provider opened keeps talking to a recording that has ended.
            self._end_in(watched)
        try:
            self.page.context.remove_listener("page", self._on_new_tab)
        except Exception:
            pass
        # The page keeps its listeners until it navigates, so they are told
        # to stop posting. Nothing is left running in the user's browser.
        if self.page not in self._watched:
            self._end_in(self.page)
        self._stopped = True
        for script in self._told_pages.values():
            if script is not None:
                try:
                    script.dispose()
                except Exception:
                    pass
        self._told_pages.clear()
        self._sent.clear()
        return self.report()

    def _end_in(self, page) -> None:
        # Never in the frames it holds, since one that stopped answering
        # would keep the recording from being saved. What they post is not
        # taken any more.
        try:
            page.evaluate("() => { window.__ppRecorderPost = () => {};"
                          " window.__ppRecorderOver = true;"
                          " window.__ppRecorderSignedInBefore = false; }")
        except Exception:
            pass

    # -- what comes back from the page ------------------------------------

    def _on_event(self, source, record) -> None:
        """Whatever the page sent. The binding is on `window`, so any
        script on the provider's page can call it, not only the listener
        installed above. Nothing here trusts a type or a length. An
        exception raised in this handler would surface in the page and
        lose the step, so the whole thing is guarded."""
        if self._stopped:
            # An init script cannot be taken off a page once it is on, so
            # a navigation after Stop arms the new document too. Stop has
            # to mean stop on this side as well.
            return
        try:
            # Which tab it came from, so a step can say whether it was on
            # the provider's own site. The binding hands this over, which
            # is surer than anything the payload could claim.
            where = ""
            opened = False
            try:
                src_page = source.get("page") if isinstance(source, dict) else None
                where = (src_page.url or "") if src_page is not None else ""
                opened = src_page is not None and src_page is not self.page
            except Exception:
                src_page, where = None, ""
            if isinstance(record, dict) and record.get("action") == "sign_in":
                self._sign_in_seen = True
                return
            self._record_event(record, where, opened)
        except Exception:
            self.dropped["malformed"] = self.dropped.get("malformed", 0) + 1

    def _record_event(self, record, page_url: str = "", opened: bool = False) -> None:
        if not isinstance(record, dict) or len(self.steps) >= _MAX_STEPS:
            return
        action = str(record.get("action") or "")
        if action == "print":
            # Not a step. Nobody clicks "print", they click a control and
            # the page prints, so it belongs to that control.
            step = self._current()
            if step is not None:
                step["effect"]["printed"] = True
            else:
                self.dropped["print_without_step"] = \
                    self.dropped.get("print_without_step", 0) + 1
            return
        if action not in ("click", "select", "check", "fill", "submit"):
            return
        # A form sent from a pad of one form for each key tells the key.
        unnamed = action in ("click", "select", "check", "submit") and self._sign_in_seen
        if unnamed:
            # The sign-in may have been seen in another document.
            record = {"at": record.get("at")}
        loc = record.get("locator")
        loc = loc if isinstance(loc, dict) else {}
        label = str(record.get("label") or "")
        key_click = action == "click" and record.get("key") is True

        # A click that landed on nothing nameable, or on a heading or a
        # paragraph, is the mouse wandering rather than a step. Not one on
        # an element the site marks with a test id, which is a control on a
        # site that marks its controls that way and no other (#45).
        if action == "click" and loc.get("how") in ("unresolved", "text"):
            tag = record.get("tag")
            tag = tag if isinstance(tag, str) else ""
            marked = record.get("marked") is True
            if (not label.strip() and not key_click) or (tag in _NOT_A_CONTROL and not marked):
                self.dropped["unresolved"] += 1
                self._count_unresolved(record, tag, opened)
                return

        step = {
            "i": len(self.steps),
            "action": Fixed(action),
            "locator": self._clean_locator(loc),
            # A control's name keeps only the words a name may keep. A card's
            # tile, "Custom Cash Card - 1234", is a control a person clicks,
            # and its words are all on the list (#103).
            "label": shape_label(label, self.words)[:120],
            "at": _timestamp(record.get("at")),
        }
        recorded = {
            "label": shape_recorded_label(label, self.words)[:120],
            "locator": self._clean_locator(loc, mask_names=True),
        }
        if action == "select":
            # An option is held to the words a name may keep. A statement
            # picker's options are dates, which stay, and an account
            # picker's are the accounts, "Custom Cash ...1234", whose words
            # are all on the list (#103).
            option = str(record.get("option") or "")
            step["option"] = shape_label(option, self.words)[:60]
            recorded["option"] = shape_recorded_label(option, self.words)[:60]
        # Keep the usual shapes in memory for the console check. Only the
        # masked fields replace them in the report that can leave the app.
        step["_recorded"] = recorded
        if action == "check" and not unnamed:
            step["checked"] = bool(record.get("checked"))
        if action == "fill":
            # Never the value. There is no value here to redact.
            step["value"] = Fixed(REDACTED)
        if self._is_safe_control is not None and label.strip():
            try:
                step["guard_allows"] = bool(self._is_safe_control(label))
            except Exception:
                pass
        # Which site this happened on. A tab the provider opened is
        # recorded whatever host it lands on, because two providers here
        # keep their documents on a vendor, and a reader should be able
        # to see which steps were theirs and which were not (#35, #45).
        try:
            if page_url and not self._is_safe_url(page_url):
                step["on_the_providers_own_site"] = False
        except Exception:
            pass
        # Where on the page it was, when that is anywhere unusual. Counts
        # and yes or no only.
        where = {k: True for k, v in (("in_shadow", record.get("in_shadow")),
                                      ("in_frame", record.get("in_frame")),
                                      ("in_opened_tab", opened)) if v is True}
        if where:
            step["where"] = where
        # Adjacent page buttons now have the same unnamed locator.
        if not key_click and self._is_repeat(step):
            self.dropped["repeat"] += 1
            return
        # The shape of the page around the step, for writing a selector
        # from. Guarded on its own, so a shape that will not clean up
        # costs the shape and never the step.
        try:
            if sum(1 for s in self.steps if "structure" in s) < _SHAPE_MAX_STEPS:
                built = clean_structure(record.get("structure"))
                if built is not None:
                    step["structure"] = built
            elif record.get("structure") is not None:
                self.dropped["structure"] = self.dropped.get("structure", 0) + 1
        except Exception:
            pass
        # A checkbox or a dropdown fires a click and then a change, and
        # the change is the one that says what happened. The click before
        # it on the same control is the same act, not a second one.
        self._absorb_click_before(step)
        step["effect"] = {"navigated": False, "new_tab": False,
                          "download": False, "requests": 0}
        if key_click or unnamed:
            step["_key"] = True       # its requests keep no key's name
        self.steps.append(step)

    def _absorb_click_before(self, step: dict) -> None:
        if step["action"] not in ("select", "check") or not self.steps:
            return
        last = self.steps[-1]
        if last["action"] != "click" or last["locator"] != step["locator"]:
            return
        try:
            close = abs(int(step.get("at") or 0) - int(last.get("at") or 0)) < _REPEAT_MS
        except (TypeError, ValueError):
            close = False
        if close:
            self.steps.pop()
            self.dropped["repeat"] += 1
            step["i"] = len(self.steps)

    def _clean_locator(self, loc: dict, *, mask_names: bool = False) -> dict:
        """Rebuilt from the lists, because what the page sent is not
        necessarily what the listener above would send. How it was found
        and its role and tag are words of ours or "other", and its name or
        value is shaped like any other words off the page, a test id or an
        id included, since a site builds those from what it shows."""
        how = loc.get("how")
        out = {"how": Fixed(how if isinstance(how, str) and how in _HOWS else "unresolved")}
        role = loc.get("role")
        if role not in (None, "", [], {}):
            role = str(role).strip().lower()
            out["role"] = Fixed(role if role in STRUCTURE_ROLES else "other")
        for key in ("name", "value"):
            value = loc.get(key)
            if value not in (None, "", [], {}):
                # A name is what the page shows, and keeps only the words a
                # name may keep (#103). A test id or an id is the site's
                # markup, read by the whole list like an address.
                shaper = shape_label if key == "name" else shape
                if mask_names:
                    out[key] = shape_recorded_label(value, self.words, full_list=key == "value")[:80]
                else:
                    out[key] = shaper(str(value), self.words)[:80]
        tag = loc.get("tag")
        if tag not in (None, "", [], {}):
            tag = str(tag).strip().lower()
            out["tag"] = Fixed(tag if tag in STRUCTURE_TAGS else (
                "custom" if "-" in tag else "other"))
        # A marker of one character is a key's own, the letter it types, and
        # the shaping keeps a lone letter. The control is found by its role.
        if out["how"] in ("testid", "id", "name") and \
                len(str(loc.get("value") or "").strip()) <= 1:
            out.pop("value", None)
            out["how"] = Fixed("role" if "role" in out else "unresolved")
        return out

    def _is_repeat(self, step: dict) -> bool:
        if not self.steps:
            return False
        last = self.steps[-1]
        if last["action"] != step["action"] or last["locator"] != step["locator"]:
            return False
        try:
            return abs(int(step.get("at") or 0) - int(last.get("at") or 0)) < _REPEAT_MS
        except (TypeError, ValueError):
            return False

    def _count_unresolved(self, record, tag: str, opened: bool) -> None:
        """What a click that could not be named landed on, as counts.

        Six of one tester's clicks were thrown away and the file said only
        that there were six (#45). The kind of element comes off the same
        list a page's shape does, anything else is "custom" or "other", and
        the rest are yes or no, so nothing here is text from the page."""
        kind = tag if tag in STRUCTURE_TAGS else ("custom" if "-" in tag else "other")
        by = self.dropped.setdefault("unresolved_on", {})
        by[kind] = by.get(kind, 0) + 1
        where = self.dropped.setdefault("unresolved_where", {})
        for key, hit in (("in_shadow", record.get("in_shadow") is True),
                         ("in_frame", record.get("in_frame") is True),
                         ("in_opened_tab", opened)):
            if hit:
                where[key] = where.get(key, 0) + 1

    # -- what the page did in response ------------------------------------

    def _current(self) -> Optional[dict]:
        return self.steps[-1] if self.steps else None

    def _on_navigated(self, frame) -> None:
        try:
            first = frame == self.page.main_frame
        except Exception:
            return
        if not first:
            # A tab the provider opened, where a document is often shown.
            # Its address was never written down, which left a recording
            # saying a tab opened and not what it showed (#170).
            self._opened_tab_navigated(frame)
            return
        step = self._current()
        if step is not None:
            step["effect"]["navigated"] = True
            step["effect"]["landed_on"] = self._landed(frame.url or "")
        self._install()

    def _landed(self, url: str) -> str:
        """The address a tab went to, shaped. A sign-in's way back may carry
        its code or token after a # as well as in the query."""
        keep = self._may_keep_query(url)
        return shape_url(url if keep else url.split("#", 1)[0], self.words,
                         query=keep and not self._include_html)[:200]

    def _may_keep_query(self, url) -> bool:
        """Whether the query of an address a tab went to may be described. A
        sign-in's way back carries its code there."""
        return not (self._sign_in_seen or self._page_at_sign_in(url))

    def _opened_tab_navigated(self, frame) -> None:
        try:
            page = frame.page
            opened = page is not self.page and page in self._watched and frame == page.main_frame
            url = frame.url or ""
        except Exception:
            return
        if not opened or self._no_address_yet(url):
            return
        if page in self._provider_popups and self._provider_popups[page] is None:
            self._provider_popups[page] = url
        step = self._current()
        if step is not None:
            step["effect"]["opened_tab_landed_on"] = self._landed(url)

    def _on_new_tab(self, page) -> None:
        if page in self._watched or page in self._unaddressed or self._stopping:
            return
        try:
            if self._no_address_yet(page.url or ""):
                self._unaddressed.add(page)
                page.on("download", self._on_unaddressed_download)
                page.on("framenavigated", self._on_first_address)
            opener = page.opener()
            url = page.url or ""
            opened = opener in self._watched
        except Exception:
            if page in self._unaddressed:
                self._leave_unaddressed(page)
            return
        no_address = self._no_address_yet(url)
        on_host = False
        try:
            on_host = not no_address and self._is_safe_url(url)
            if opened and self._is_safe_url(opener.url or ""):
                self._provider_popups[page] = None if no_address else url
        except Exception:
            pass
        if opened or on_host or self._known_viewer(url):
            if page in self._unaddressed:
                self._leave_unaddressed(page)
            self._watch_new_tab(page, on_host)

    def _known_viewer(self, url: str) -> bool:
        # A shared vendor host can serve other providers. Use only the
        # address the provider opened, unless the app itself allows the host.
        return url.startswith("https://") and url in self._provider_popups.values()

    @staticmethod
    def _no_address_yet(url: str) -> bool:
        return url in ("", "about:blank", "chrome://newtab/", "chrome://new-tab-page/",
                       "edge://newtab/")

    def _leave_unaddressed(self, page) -> None:
        self._unaddressed.discard(page)
        for event, handler in (("framenavigated", self._on_first_address),
                               ("download", self._on_unaddressed_download)):
            try:
                page.remove_listener(event, handler)
            except Exception:
                pass

    def _on_first_address(self, frame) -> None:
        try:
            page, url = frame.page, frame.url or ""
            if page not in self._unaddressed or frame != page.main_frame or self._no_address_yet(url):
                return
            self._leave_unaddressed(page)
            on_host = self._is_safe_url(url)
            if not self._stopping and (on_host or self._known_viewer(url)):
                self._watch_new_tab(page, on_host)
                self._opened_tab_navigated(frame)
        except Exception:
            pass

    def _watch_new_tab(self, page, on_host: bool) -> None:
        step = self._current()
        if step is not None:
            step["effect"]["new_tab"] = True
            step["effect"]["new_tab_off_host"] = not on_host
        self._watch(page)

    def _watch(self, page) -> None:
        """Record what happens in another tab in the same trip.

        A recording used to note that a tab had opened and then hear
        nothing more, because every listener and the binding the capture
        script calls were on the first tab alone. A tester pressed Billing
        & Payments, that opened a tab, and his recording is one step long
        (#45). Everything a provider does after that point was invisible,
        which on a site that opens a tab is everything worth recording.

        A tab the provider opened is recorded whatever host it lands on,
        and each step says whether it was on the provider's own site.

        Refusing an off-host tab was tried first and it does not work,
        for two reasons. It refused the wrong thing: two providers here
        keep their documents on a vendor, so the tab that matters is the
        one that is not theirs, and refusing it left one tester's
        recording a single step long. And it refused inconsistently,
        because a tab opens as about:blank and navigates afterwards, so
        whether the check saw its real address was a race. One tester's
        off-host tab was recorded and another's was not, on the same
        build.

        Nothing typed is captured anywhere, on any tab, so what this
        gathers on a vendor's page is the same as anywhere else: the
        controls pressed, named the way a person reads them. Recording
        still refuses to START outside the provider's own site, and still
        refuses a page with a password field on it."""
        if page is None or page in self._watched or self._stopping:
            return
        self._watched.append(page)
        # The listeners first. Each call below waits on the browser, and
        # what the tab does meanwhile is handed out while it waits, so a
        # tab that starts a download as it loads and closes (Consorsbank,
        # #178) had its download handed out before anything listened.
        for event, handler in (("framenavigated", self._on_navigated),
                               ("request", self._on_request),
                               ("response", self._on_response),
                               ("requestfailed", self._forget_request),
                               ("download", self._on_download)):
            try:
                page.on(event, handler)
            except Exception:
                pass
        import json as _json
        try:
            page.expose_binding(self._binding, self._on_event)
        except Exception:
            pass                      # already exposed, which is fine
        try:
            page.add_init_script(
                "(%s)(%s);" % (_CAPTURE_JS.strip(), _json.dumps(self._binding)))
        except Exception:
            pass
        self._install_in(page, fresh=True)

    def _on_unaddressed_download(self, download) -> None:
        # An attachment can download without giving the tab a document.
        try:
            if not self._stopping and self._is_safe_url(download.url):
                self._on_download(download)
        except Exception:
            pass

    def _on_download(self, download) -> None:
        """That a step set off a download, and the shape of the file's name.

        The name was kept through redaction, which masks runs of digits,
        and a provider can name a statement after the account it belongs
        to, an id of letters and digits that went out as it was. Its kind
        is the useful part, and where its dates sit, so the shape keeps
        those and nothing else."""
        step = self._current()
        if step is None:
            return
        step["effect"]["download"] = True
        try:
            step["effect"]["download_name"] = shape_name(
                download.suggested_filename or "", self.words, mask_names=True)
        except Exception:
            pass
        # Where it came from. A tab that downloads closes blank, so nothing
        # else in a recording said which address served the PDF (#178).
        try:
            url = download.url
        except Exception:
            url = None
        if isinstance(url, str) and url:
            try:
                step["effect"].update(self._download_source(url))
            except Exception:
                pass

    def _download_source(self, url: str) -> dict:
        """A download's address as the words of ours and shapes it may leave
        as. Its scheme, host and path, the names of its parameters and never
        their values, and whether it is off the provider's site. A data:
        address is the file itself, so only its media type is kept. A blob:
        address is judged by the origin inside it."""
        scheme = url.split(":", 1)[0].lower() if ":" in url[:20] else ""
        if scheme == "data":
            # Never more than the head is read, the rest is the file.
            head = url[5:300].split(",", 1)[0].split(";", 1)[0].strip()
            return {"download_from": "data:" + (shape(head, self.words)[:60] if head else "")}
        # An address can be as long as a page likes, and shaping it is done
        # word by word, so only a head long enough for any real one is read.
        whole = url[5:] if scheme == "blob" else url
        inner = whole[:4096]
        out = {"download_from": ((scheme + ":" if scheme == "blob" else "")
                                 + shape_url(inner, self.words, query=False))[:200]}
        if len(whole) > len(inner):
            out["download_from_truncated"] = True
        keys = self._param_names(inner)
        if keys:
            out["download_query_keys"] = keys
        try:
            # Only http and https can be the provider's. Anything else, or a
            # check that fails, reads as off the site, never as on it.
            # Judged on the whole address, never the head kept for its
            # shape, which a long one could cut before its real host.
            web = whole.split(":", 1)[0].lower() in ("http", "https")
            out["download_off_host"] = not (web and len(whole) == len(inner)
                                            and bool(self._is_safe_url(whole)))
        except Exception:
            out["download_off_host"] = True
        return out

    def _param_names(self, url: str) -> list:
        """The names of an address's parameters, each shaped, never a value."""
        from urllib.parse import parse_qsl, urlsplit
        try:
            pairs = parse_qsl(urlsplit(url).query, keep_blank_values=True)
        except ValueError:
            return []
        return sorted({shape(k, self.words)[:40] for k, _ in pairs[:100]})[:20]

    # -- a sign-in in the middle of a recording (#350) ---------------------

    def _on_request(self, request) -> None:
        """Note, as a request is sent, whether its page is at a sign-in. By
        the time the answer is here the sign-in form may be gone. What the
        request carries is not asked for."""
        try:
            kind = str(request.resource_type or "")
            if self._stopping or (kind not in _PAGE_CALLS and kind != "document"):
                return
            if self._sign_in_seen or len(self._sent) >= _MOST_UNANSWERED:
                return                # not noted, so never read
            # Held with the request itself, so its id is not another's.
            held = self._sent[id(request)] = [request, None]
            held[1] = self._at_sign_in(request, kind)
        except Exception:
            pass                      # not known, so never read

    def _forget_request(self, request) -> None:
        self._sent.pop(id(request), None)

    def _at_sign_in(self, request, kind: str) -> bool:
        """Whether a request is a sign-in's or a token's, or its page is at a
        sign-in. One that cannot be checked is taken for one. The app's
        looks_signed_out is not asked, since some wait for the page or read
        all of it."""
        try:
            # A redirect may carry on what the request before it sent.
            hop, form = request, False
            while hop is not None:
                if sign_in_address(hop.url):
                    return True
                form = form or str(hop.method or "").upper() != "GET"
                hop = getattr(hop, "redirected_from", None)
            frame = request.frame
            if self._page_at_sign_in(frame.page.url) or self._page_at_sign_in(frame.url):
                return True
            if kind == "document":
                # The page is going, so it is not asked. What a form sends is
                # never read, and neither is the JSON it is answered with.
                return form
            while frame is not None:
                fields = "%s, %s" % (self._password_field, _CODE_FIELD)
                if frame.locator(fields).count() > 0:
                    # A frame's own field may be in one the page never shows.
                    if frame.parent_frame is None and frame.locator(
                            "%s, %s" % (DRAWN_PASSWORD_FIELD, _CODE_FIELD)).count() > 0:
                        self._sign_in_seen = True
                    return True
                frame = frame.parent_frame
            return False
        except Exception:
            return True

    def _page_at_sign_in(self, url) -> bool:
        """Whether a page is at a sign-in's address. The one this began on is
        not, since it was signed in, whatever its path says, and neither is
        one under a path its app names as signed in. What follows a # still
        counts, since a page may go to its sign-in by that alone."""
        url = str(url or "")
        if _host_of(url) in self._sign_in_hosts:
            return True
        if not sign_in_address(url):
            return False
        if sign_in_address("#" + url.partition("#")[2]):
            return True
        path = _path_of(url)
        return not (_without_query(url) == self._began_at
                    or any(path.startswith(p) for p in self._signed_in_paths))

    def _is_sign_in(self, request, held) -> bool:
        """Whether a request and its answer are left unread. One that was
        not noted as it was sent is, and so is each once a sign-in showed."""
        if held is None or self._sign_in_seen:
            return True
        for _ in range(50):
            if held[1] is not None:
                break
            # The answer came while the page was still being asked.
            request.frame.page.wait_for_timeout(20)
        return self._sign_in_seen or held[1] is not False

    def _on_response(self, response) -> None:
        """Record response metadata and JSON shapes, never HTML bodies. A
        request to anywhere but the provider is counted and not described,
        unless the provider's own page asked for it (_asked_by_the_provider).
        A provider whose API has a host of its own that the app does not list
        yet had every call of that API left out, the list, the messages and
        the PDFs, and kept only the page's own text tables (BBVA)."""
        if self._stopping:
            return
        held = None
        try:
            held = self._sent.pop(id(response.request), None)
        except Exception:
            pass
        try:
            url = response.url or ""
            off_host = not self._is_safe_url(url)
            kind = (response.headers.get("content-type") or "").lower()
            response_type = _kind_of(kind)
            if off_host:
                # Kept only when the provider's own page asked for it, and
                # never past half the budget, so a page's other calls cannot
                # crowd out the provider's own.
                if response_type not in ("json", "pdf") \
                        or not self._asked_by_the_provider(response) \
                        or self._off_host_kept() >= _MAX_REQUESTS // 2:
                    self.dropped["off_host_request"] += 1
                    return
            html = self._include_html and response_type == "html"
            if html and response.request.resource_type not in ("document", "xhr", "fetch"):
                return
            if response_type not in ("json", "pdf") and not html:
                return
            if len(self.requests) >= _MAX_REQUESTS:
                key = Fixed("request_limit")
                self.dropped[key] = self.dropped.get(key, 0) + 1
                return
            unread = not html and self._is_sign_in(response.request, held)
            if self._stopping:
                return
            step = self._current()
            entry = {
                "step": step["i"] if step else None,
                "url": shape_url(url, self.words, query=False)[:200],
                "status": _count(response.status),
                "type": Fixed(response_type),
            }
            if off_host:
                entry["on_the_providers_own_site"] = False
            batched = False
            unchecked = False
            try:
                method = str(response.request.method or "").upper()
                entry["method"] = Fixed(method if method in _METHODS else "other")
            except Exception:
                if html:
                    raise
                entry["method"] = Fixed("other")
            if not html and not unread:
                # The body is told by its names alone. One whose names cannot
                # be told, too large, of no kind read here, or anything that
                # fails, is not read, nor is what came back for it.
                try:
                    request = response.request
                    content_type = getattr(request, "headers", {}).get("content-type") or ""
                    media_type = content_type.partition(";")[0].strip().lower()
                    body = request.post_data_buffer or b""
                    if not body:
                        pass
                    elif len(body) > _MAX_BODY_BYTES:
                        unchecked = True
                    elif media_type in _FORM_TYPES:
                        level = _sign_in_level(_form_keys(body, media_type, content_type))
                        unread = level > 0
                        if level > 1:
                            self._sign_in_seen = True
                    else:
                        batched = self._describe_body(body, entry)
                        if batched is None:
                            self._sign_in_seen = unread = True
                        elif batched is _MENTIONS_ONE:
                            batched, unread = False, True
                        elif batched is UNCHECKED:
                            batched, unchecked = False, True
                except Exception:
                    unchecked = True
                if unchecked:
                    unread = True
                    for name in ("post_keys", "post_items", "batch", "operation"):
                        entry.pop(name, None)
            # A form that brings a PDF has nothing here to leave out but its
            # own body, so it is no sign-in to count.
            form = unread and response_type == "pdf" \
                and response.request.resource_type == "document"
            if unread and not form:
                # One already on its way when this began is no sign-in known.
                unnoted = held is None and not self._sign_in_seen and not sign_in_address(url)
                key = Fixed("unchecked_request" if unchecked else
                            "unnoted_request" if unnoted else "sign_in_request")
                self.dropped[key] = self.dropped.get(key, 0) + 1
            # A sign-in's address, or one a key sent, may name the key in its
            # path, /key/seven or /letter/Q, and its values may too.
            keyed = (unread and not form) or (step is not None and step.get("_key") is True)
            if keyed:
                entry["url"] = shape_url(_without_keys(url), self.words, query=False)[:200]
                # And in its body's names, {"seven": true}.
                if "post_keys" in entry:
                    entry["post_keys"] = _keys_hidden(entry["post_keys"])
                for item in entry.get("post_items") or ():
                    if "keys" in item:
                        item["keys"] = _keys_hidden(item["keys"])
            if (unread and not form) or not self._may_keep_query(url):
                pass                  # its address may carry a code or a token
            elif html or off_host or keyed:
                # Another host's parameters are named, never their values,
                # since the host is the provider's only by its name.
                keys = self._param_names(url) if off_host else _query_keys(url)
                if keys:
                    entry["query_keys"] = keys
            else:
                query = self._query_of(url)
                if query:
                    entry["query"] = query[:240]
            if unread and not form:
                entry["shape"] = Fixed(NOT_CHECKED if unchecked else NOT_NOTED if unnoted else NOT_READ)
            elif "json" in kind:
                size = 0
                try:
                    size = int(response.headers.get("content-length") or 0)
                except (TypeError, ValueError):
                    size = 0
                if size > _MAX_BODY_BYTES:
                    entry["shape"] = Fixed("not read, too large")
                else:
                    try:
                        answer = whole_json(response.json())
                        if batched and isinstance(answer, list):
                            # One answer for each call of the batch, each
                            # its own shape rather than the first alone.
                            entry["shape"] = [Fixed("batch of %d" % len(answer))] + [
                                self._json_shape(a, 1) for a in answer[:_BATCH_MOST]]
                        else:
                            entry["shape"] = self._json_shape(answer)
                    except Exception:
                        entry["shape"] = Fixed("unreadable")
            self.requests.append(entry)
            if step is not None:
                step["effect"]["requests"] += 1
        except Exception:
            key = Fixed("unreadable_response")
            self.dropped[key] = self.dropped.get(key, 0) + 1

    def _describe_body(self, body: bytes, entry: dict):
        """The names in a JSON request body, never a value, written into
        `entry`. Says whether the body was a batch, an array of calls.

        An object keeps its keys, and a GraphQL call its operation's name.
        An array keeps how many calls it held and, for the first few, each
        call's keys and operation's name, or what kind of thing it was when
        it is not an object. Every name goes through the word list. The
        body is scanned for names (_json_names) and no value is decoded,
        so what a person typed into a search or a password never becomes
        text here. None means a sign-in, which keeps no description,
        _MENTIONS_ONE a name that mentions a credential, which keeps none
        either, and UNCHECKED a body whose names could not be told, which is
        not read."""
        try:
            names = _json_names(body)
        except (ValueError, RecursionError):
            names = None
        if names is None:
            return UNCHECKED
        top, keys, operations = names
        level = _sign_in_level(keys)
        if level > 1 or any(
                _SIGN_IN_OPERATION.search(_CAMEL_WORD.sub(" ", op)) for op in operations):
            return None
        if level:
            return _MENTIONS_ONE
        found: dict = {}
        if top["kind"] == "dict":
            found["post_keys"] = self._keys_of(top["keys"])
            operation = self._operation_of(top.get("operation"))
            if operation:
                found["operation"] = operation
        else:
            items = []
            for item in top["items"]:
                if item["kind"] == "dict":
                    one = {"keys": self._keys_of(item["keys"])}
                    operation = self._operation_of(item.get("operation"))
                    if operation:
                        one["operation"] = operation
                else:
                    one = {"kind": Fixed(item["kind"])}
                items.append(one)
            found["batch"] = top["count"]
            found["post_items"] = items
        entry.update(found)
        return "batch" in found

    def _query_of(self, url) -> str:
        """An address's parameters, each name and each value shaped, so
        docType=STATEMENT stays. A search's value is what somebody typed, so
        it leaves as its shape even when its words are on the list."""
        from urllib.parse import parse_qsl, urlsplit
        try:
            pairs = parse_qsl(urlsplit(str(url or "")).query, keep_blank_values=True)
        except ValueError:
            return ""
        return "&".join("%s=%s" % (shape(k, self.words)[:40],
                                   (_masked(v) if _SEARCH_PARAM.search(_CAMEL_WORD.sub(" ", k))
                                    else shape(v, self.words))[:40])
                        for k, v in pairs[:20])

    def _keys_of(self, keys) -> list:
        return sorted(shape(str(k), self.words)[:40] for k in dict.fromkeys(keys))[:30]

    def _operation_of(self, name) -> str:
        """A GraphQL call's operation name, shaped, when it is a string."""
        return shape(name[:200], self.words)[:60] if isinstance(name, str) else ""

    def _asked_by_the_provider(self, response) -> bool:
        """Whether an answer from a host the app does not list was asked for
        by the provider's own page, a script's call from a frame whose own
        address is the provider's, from an https address on the usual port,
        as every app's allowlist asks. The provider's own host on another
        port is refused there, so it is not read here (#431). A frame on
        another host, an answer with no frame (a service worker's), a
        navigation, or anything that cannot be read is not."""
        try:
            request = response.request
            if str(request.resource_type or "") not in _PAGE_CALLS:
                return False
            frame = request.frame
            where = frame.url if frame is not None else ""
            if not where or not self._is_safe_url(where):
                return False
            # A vendor's tag runs in the provider's own frame too, analytics,
            # a chat window, and its calls look like the page's. The host
            # has to be named by the provider's own name, the label its site
            # sits under, as BBVA's data host de-net.bbva.com is beside
            # web.bbva.de. A vendor that names a customer's host after the
            # customer, bbva.tt.vendor.net, is still named by the vendor.
            brand = _brand(_host_of(where))
            url = response.url or ""
            return (bool(brand) and _brand(_host_of(url)) == brand
                    and is_safe_url(url, (host_of(url),), subdomains=False))
        except Exception:
            return False

    def _off_host_kept(self) -> int:
        return sum(1 for r in self.requests if r.get("on_the_providers_own_site") is False)

    def _json_shape(self, obj, depth: int = 0):
        """The shape of a JSON answer, never its values. Keys are the
        signal, a balance is not. A key is shaped like any other word,
        because an object keyed by account number is a thing that
        exists."""
        if depth > self._json_depth:
            return "..."
        if isinstance(obj, dict):
            out = {}
            for k, v in list(obj.items())[:25]:
                key = shape(str(k), self.words)[:40]
                while key in out:
                    key += "+"
                out[key] = self._json_shape(v, depth + 1)
            return out
        if isinstance(obj, list):
            # Fixed, since the count is ours to say and would otherwise
            # leave as its shape like any other digits.
            return [Fixed("list of %d" % len(obj)),
                    self._json_shape(obj[0], depth + 1) if obj else None]
        return Fixed({bool: "bool", int: "int", float: "float", str: "str",
                      type(None): "NoneType"}.get(type(obj), "other"))

    # -- the file ----------------------------------------------------------

    def report(self, *, _for_console: bool = False) -> dict:
        """The steps the account holder can check before sharing.

        Every field above is already built from the lists, and the whole of
        it goes through the same rule once more on the way out, so a field
        added later cannot carry a page's words by forgetting to. A step's
        time leaves as whole seconds since the first step, a duration,
        rather than the clock."""
        first = next((s["at"] for s in self.steps
                      if isinstance(s.get("at"), int)), None)
        steps = []
        for s in self.steps:
            out = {k: v for k, v in s.items() if k not in ("at", "_key", "_recorded")}
            if not _for_console:
                out.update(s["_recorded"])
            if first is not None and isinstance(s.get("at"), int):
                out["seconds_in"] = max(0, (s["at"] - first) // 1000)
            steps.append(out)
        dropped = dict(self.dropped)
        if self._sign_in_seen:
            dropped[Fixed("sign_in_seen")] = 1
        # The only keys from a page are shaped as they are read in _json_shape.
        return shape_tree({
            "kind": Fixed("paperpull-recording"),
            "provider": Fixed(self.provider),
            "recorded_at": Fixed(time.strftime("%Y-%m-%dT%H:%M:%S")),
            "steps": steps,
            "requests": self.requests,
            "dropped": dropped,
            "note": Fixed(
                "Typed values are never captured, only that a field was "
                "typed into. No cookies, headers or storage are read. "
                "A word off the page is kept only when it is on PaperPull's "
                "fixed list of words, and any other is written as its shape, "
                "a for a letter and 9 for a digit, in control names, file "
                "names, addresses and keys alike. A step's structure is the "
                "page's shape around the control, element kinds, attribute "
                "names and counts, and never any text or attribute value. "
                "Read this through before attaching it anywhere."),
        }, self.words, full_list=True, mask_owner_keys=False)

    def summary(self) -> str:
        """One line for the console and the panel."""
        kinds: dict = {}
        for s in self.steps:
            kinds[s["action"]] = kinds.get(s["action"], 0) + 1
        parts = ", ".join("%d %s" % (n, k) for k, n in sorted(kinds.items()))
        summary = "%d step(s)%s, %d provider request(s)" % (
            len(self.steps), " (" + parts + ")" if parts else "", len(self.requests))
        elsewhere = self._off_host_kept()
        if elsewhere:
            summary += ", %d of them to another host the provider's page called" % elsewhere
        if self.dropped.get("request_limit"):
            summary += ". The request limit was reached, so some answers were not recorded"
        if self._sign_in_seen:
            summary += (". A sign-in showed while this ran, and nothing the pages sent or "
                        "were sent was read after it. Sign in first, then record again")
        elif self.dropped.get("sign_in_request"):
            summary += ". %d request(s) of a sign-in were not read" % self.dropped["sign_in_request"]
        if self.dropped.get("unreadable_response"):
            summary += ". %d answer(s) could not be recorded" % self.dropped["unreadable_response"]
        return summary


# ---------------------------------------------------------------------------
# Reading the file back, before it goes anywhere
# ---------------------------------------------------------------------------

# A number this long is left alone by redaction on purpose, because a year,
# a page count and a dollar figure are all four digits and masking them
# would make a recording useless. An account number can be four digits too.
_SHORT_NUMBER = re.compile(r"(?<!\d)\d{4,5}(?!\d)")

# 1900 through 2099. A statement list is nothing but years, so flagging
# those would bury the one number worth looking at.
_A_YEAR = re.compile(r"^(19|20)\d\d$")

# The report's own fields. Nothing personal has ever been in them and
# every one of them is a number or a fixed sentence.
_OURS = ("kind", "note", "provider", "recorded_at", "dropped")

# Two or three capitalized words in a row, which is what a person's name
# looks like when it is sitting on a profile button. Most hits are the
# name of a control, so this is a prompt to look rather than a finding.
_NAME_SHAPED = re.compile(r"\b[A-Z][a-z]{1,14} [A-Z][a-z]{1,14}(?: [A-Z][a-z]{1,14})?\b")

# Words that make a name-shaped pair almost certainly a control, not a
# person. Sites label things "Bill History" and "Account Summary" all day.
_CONTROL_WORDS = {
    "account", "accounts", "bill", "billing", "bills", "card", "cards",
    "center", "check", "close", "current", "detail", "details", "document",
    "documents", "download", "estimate", "file", "files", "form", "forms",
    "go", "history", "home", "invoice", "invoices", "loan", "log", "logout",
    "menu", "more", "my", "next", "open", "order", "orders", "page", "pay",
    "payment", "payments", "pdf", "period", "plan", "policy", "previous",
    "print", "profile", "receipt", "receipts", "records", "report", "return",
    "save", "search", "select", "settings", "show", "sign", "statement",
    "statements", "summary", "tax", "the", "transaction", "transactions",
    "view", "year",
}

_EMAIL_OR_MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_STREET = re.compile(r"\b\d{1,5}\s+[A-Z][a-z]+\s+"
                     r"(st|street|ave|avenue|rd|road|dr|drive|ln|lane|ct|court|"
                     r"blvd|boulevard|way|pl|place|ter|terrace)\b", re.I)


def _strings(obj, path="", found=None, depth=0) -> list:
    """Every string in the report, with where it came from.

    The recorder never nests deeper than a handful, but this reads a file
    a person has had in a text editor, so the depth is capped rather than
    trusted. Running out of stack while checking a file for private data
    would fail in the one direction that matters."""
    found = [] if found is None else found
    if depth > 12:
        return found
    if isinstance(obj, dict):
        for k, v in obj.items():
            _strings(v, "%s.%s" % (path, k) if path else str(k), found, depth + 1)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _strings(v, "%s[%d]" % (path, i), found, depth + 1)
    elif isinstance(obj, str) and obj:
        found.append((path, obj))
    return found


def _name_shaped(text: str, ours=frozenset()) -> list:
    out = []
    # A name also comes joined into an id, "holder-Invented-Person", since a
    # click inside a marked container is kept by its test id or its id, and
    # a site can build those from what it shows (review of 0.41.0).
    # Both ways, since read with its dashes as spaces "Bill-To-John Smith"
    # is "Bill To John", and "John Smith" was no longer seen (review of
    # 0.41.0).
    for source in (text, re.sub(r"[-_]+", " ", text)):
        for hit in _NAME_SHAPED.findall(source):
            words = [w.lower() for w in hit.split()]
            if hit in out or any(w in _CONTROL_WORDS for w in words):
                continue
            # The app's own name, "American Family", is not a person. A
            # pair of words that are both on the list still is worth a
            # look, since a name made of ordinary words, June Price, is
            # the one kind the list lets through.
            if all(w in ours for w in words):
                continue
            out.append(hit)
    return out


def concerns(report: dict, written: Optional[dict] = None) -> list:
    """What a person should look at, worst first. Each is a sentence, not a
    verdict. This does not edit the file and does not claim the file is
    clean, because no check can.

    One finding is one sentence however many places it appears. An account
    number in forty rows is one thing to fix, and forty lines saying so is
    a wall of text that gets skipped.

    A recording written since the fixed word list cannot hold any of these,
    since a word off the list leaves as its shape and every digit as a 9.
    This reads a file a person has had in a text editor, and one written
    before, so it looks anyway.

    written is the report as saved, when report is the copy from before its
    names were masked, so a name the file no longer holds is not one the
    person is asked to replace."""
    in_file = dict(_strings(written, "")) if written is not None else None
    found: dict = {}
    ours = words_for(str(report.get("provider") or "")) \
        if isinstance(report, dict) else frozenset()

    def add(key, where, text):
        said.add(key[0])
        if key in found:
            found[key][1] += 1
        else:
            found[key] = [where, 1, text]

    for where, text in _strings(report, ""):
        if where.split(".")[0].split("[")[0] in _OURS:
            continue
        said = set()
        if _EMAIL_OR_MAIL.search(text):
            add(("email", text), where,
                "%s holds something shaped like an email address. A recording "
                "writes those as <email>, so this one arrived by a route that "
                "does not. Delete it and tell the maintainer where it was.")
        if _STREET.search(text):
            add(("street", text), where,
                "%s holds something shaped like a street address. Delete it.")
        for hit in _SHORT_NUMBER.findall(text):
            if _A_YEAR.match(hit) or set(hit) == {"9"}:
                continue
            add(("number", hit), where,
                "%s holds the number " + hit + ". A recording writes every "
                "digit as a 9, so this one was written some other way. If it "
                "is part of an account number, replace it with x's.")
        for hit in _name_shaped(text, ours):
            kept = None if in_file is None else in_file.get(where, "")
            if kept is None or hit in kept or hit in re.sub(r"[-_]+", " ", kept):
                add(("name", hit), where,
                    '%s reads "' + hit + '". If that is a person\'s name rather '
                    "than the name of a button, replace it.")
            else:
                add(("masked", hit), where,
                    '%s read "' + hit + '" on the page. The label was masked in '
                    "the recording.")
        # Only when nothing above named the thing. An email is caught by
        # the line above and by this one, and the line above says more.
        if not said and shape(text, ours) != text:
            add(("unlisted", text), where,
                "%s holds a word that is not on the fixed list, which means it "
                "was written without going through it, or before there was "
                "one. Tell the maintainer.")

    out = []
    for where, times, text in found.values():
        place = where if times == 1 else "%s (and %d other place%s)" % (
            where, times - 1, "" if times == 2 else "s")
        out.append(text % place)
    return out


# ---------------------------------------------------------------------------
# One whole recording, from the app's point of view
# ---------------------------------------------------------------------------

def _sign_in_hosts(site) -> set:
    """The whole hosts an app names as its provider's sign-in. Its other
    markers are read by each app in its own way, so they are not used."""
    named = [*getattr(site, "SIGN_IN_HOSTS", ()), *getattr(site, "LOGIN_HOSTS", ()),
             *getattr(site, "LOGIN_URL_MARKERS", ())]
    return {m.strip("/").lower() for m in named if isinstance(m, str)
            and re.fullmatch(r"(?://)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+/?", m)}


def _host_of(url: str) -> str:
    from urllib.parse import urlsplit
    try:
        return urlsplit(url or "").hostname or ""
    except ValueError:
        return ""


# Second-level labels a country's registry puts its names under, co.uk and
# com.au, so the name in bank.co.uk is bank and not co.
_UNDER = frozenset(("co", "com", "net", "org", "gov", "ac", "edu", "or", "ne", "go"))


def _brand(host: str) -> str:
    """The label a site's host is named by, bbva in web.bbva.de and bank in
    online.bank.co.uk, or "" when there is none to tell."""
    labels = [p for p in (host or "").lower().split(".") if p]
    # An address of numbers names nothing.
    if len(labels) < 2 or labels[-1].isdigit():
        return ""
    name = labels[-2]
    if name in _UNDER and len(labels) >= 3:
        name = labels[-3]
    return name if len(name) >= 3 else ""


_CONSENT = """\
RECORDING - what this does and does not capture

  It records   the controls you click, by the name you read on them, the
               option you pick in a dropdown, a box you tick, the
               addresses and shapes of the provider's own answers, those
               from another host named by the provider's name included,
               and where a downloaded file came from.
  It keeps     a word off the page only when it is on PaperPull's fixed
               list of words. Any other word, a name, an address, an
               account number, is written as its shape, a for a letter
               and 9 for a digit.
  It does not  record anything you type. Not the text, not a password,
               not a code. There is no keystroke listener in it at all.
  It does not  read cookies, headers or anything that holds your session.

Nothing is downloaded. Click your way to a statement the way you normally
would, once, then stop. Check the file for private details before sharing it.
"""


def page_to_watch(page, is_safe_url):
    """The tab the account holder is looking at.

    An app that attaches to a running browser hands out a FRESH page in
    the signed-in context. That is right for a download run, which
    navigates it wherever it needs to go, and it is wrong for a
    recording, which has nowhere to navigate to and has to watch what
    the person is already doing. Handed a blank page, every recording
    refused with "this is not a page on the provider's own site", which
    is a true sentence about the wrong tab.

    So look past the given page at the others in the same context and
    take the provider's own, the most recently opened one when there is
    more than one, because that is the tab somebody just went to. If
    none of them is on the provider, keep the page we were given so the
    refusal describes the situation honestly."""
    try:
        if is_safe_url(page.url or ""):
            return page
        others = [p for p in page.context.pages if p is not page]
    except Exception:
        return page
    best = None
    for other in others:
        try:
            closed = getattr(other, "is_closed", None)
            if callable(closed) and closed():
                continue
            if is_safe_url(other.url or ""):
                best = other
        except Exception:
            continue
    return best or page


# The id the panel gives a recording it starts (RECORDING_ENV in
# gui/app.py). Its Stop button writes STOP_FILE-<id>, so a Stop for another
# recording, an earlier one or another account's in the same folder, is
# never this one's. A recording started anywhere else has no id and answers
# STOP_FILE itself.
RECORDING_ENV = "PAPERPULL_RECORDING_ID"
STOP_FILE = ".stop-recording"


def stop_file_for(diagnostics_dir):
    """The file that ends this recording, in `diagnostics_dir`."""
    from pathlib import Path
    import os
    run = os.environ.get(RECORDING_ENV, "").strip()
    named = STOP_FILE + "-" + run if re.fullmatch(r"[0-9a-f]{1,64}", run) else STOP_FILE
    return Path(diagnostics_dir) / named


def _stop_pressed(stop_file) -> bool:
    """Whether a Stop is there. Only a regular file counts, and nothing in
    it is read, so a FIFO or a device left at that path can never hold the
    wait."""
    try:
        return stop_file.is_file()
    except OSError:
        return False


def _wait_for_stop(page, stop_file, say) -> None:
    """Enter at a console, or the panel's Stop button, whichever comes.

    The waiting is done with the browser's own timer rather than
    time.sleep, and Enter is read on a thread rather than here. Both for
    the same reason. Playwright's sync API dispatches what the page
    sends only while this thread is inside a Playwright call, so a
    thread parked in sleep() or input() is a thread that hears nothing.
    Navigations went unnoticed, so the capture was never put back, and
    responses were read long after their bodies were gone. Costco
    recorded two clicks and then sixty-six seconds of silence.

    The panel runs an app with its input closed, so there is nobody to
    press Enter and the sentinel file is the only way to say when to
    stop. can_ask() decides which, and the prompt is only printed when
    somebody could answer it. input() on a closed stdin raises
    ValueError rather than EOFError, which a live run found, so both are
    caught.

    The file is removed here, once it has ended the wait, and it is this
    recording's own (stop_file_for), so nothing meant for another recording
    is ever removed. A panel recording's file is removed nowhere else, so a
    Stop pressed while it starts stays until it is read. A terminal one
    also clears a plain file left by an interrupted run before it starts."""
    import threading
    say("")
    done = threading.Event()
    no_console = threading.Event()
    console = can_ask()
    if console:

        def read_enter():
            try:
                input()
            except (EOFError, OSError, ValueError, RuntimeError):
                # can_ask() said there was a console and there is not.
                no_console.set()
                return
            done.set()

        threading.Thread(target=read_enter, daemon=True).start()
        # Long enough for an input() on a closed stdin to raise, which it
        # does at once, so the person gets one instruction and it is the
        # one that will work.
        if no_console.wait(0.25):
            console = False
    say("Recording. Click through to a document, then press Enter here."
        if console else
        "Recording. Press Stop in the control panel when you are done.")
    while not done.is_set() and not _stop_pressed(stop_file):
        try:
            page.wait_for_timeout(400)
        except Exception:
            # The page is gone, or this is not a real one. Either way
            # there is nothing left to hear.
            time.sleep(0.4)
    if _stop_pressed(stop_file):
        try:
            stop_file.unlink()
        except OSError:
            pass


def record_session(page, site, diagnostics_dir, provider: str = "",
                   owner: str = "", say=print, *, include_html: bool = False,
                   json_depth: int = 3) -> Optional[str]:
    """Start a recording on `page`, wait for the person, write the file.

    `site` is the app's own site module, for the two host checks and its
    control guard. Returns the path written, or None if it refused or
    recorded no step, so an app never ends an empty one as a saved file.
    With include_html, record HTML response metadata without bodies or query
    values, and omit navigation query strings from step effects. With
    json_depth, keep that many levels of a JSON answer's keys, at most
    _JSON_DEPTH_MOST, never a value."""
    from .redact import mask_owner, set_owner_words
    from .words import write_shaped
    from pathlib import Path

    if owner:
        set_owner_words(owner)
    words = words_for(provider, site)
    watching = page_to_watch(page, site.is_safe_url)
    if watching is not page:
        page = watching
        try:
            page.bring_to_front()
        except Exception:
            pass
        say("Watching the tab you already have open at %s."
            % (_host_of(page.url or "") or "this provider"))
    rec = Recorder(page,
                   is_safe_url=site.is_safe_url,
                   looks_signed_out=getattr(site, "looks_signed_out", None),
                   is_safe_control=getattr(site, "is_safe_control", None),
                   provider=provider, words=words, include_html=include_html,
                   password_field=getattr(site, "PASSWORD_FIELD", PASSWORD_FIELD),
                   signed_in_paths=getattr(site, "SIGNED_IN_PATHS", ()),
                   sign_in_hosts=_sign_in_hosts(site),
                   json_depth=json_depth)
    why = rec.refusal()
    if why:
        say("Not recording, because %s." % why)
        return None

    say(_CONSENT)
    if include_html:
        say("The addresses of pages and their requests are recorded as shapes. "
            "What the pages say is not read.")
    if not owner:
        # A name leaves as its shape because it is not on the word list. A
        # name that is also a word on it, Bill or May, is told apart only
        # by being the owner's, so say so rather than imply a cover that is
        # not there.
        say("No account holder name is set in this app's config. A name is"
            " written as its shape anyway, unless it is also an ordinary"
            " word, like Bill or May. Look for one when you read the file.")
        say("")
    stop_file = stop_file_for(diagnostics_dir)
    if stop_file.name == STOP_FILE:
        # A recording with no id was started from a terminal, where no
        # panel Stop can be waiting for it, so a plain file here is one an
        # interrupted run left. A panel recording's file is left alone.
        try:
            stop_file.unlink()
        except OSError:
            pass
    # An app's own watch over the page's answers reads none of them meanwhile.
    api_census.pause(True)
    try:
        rec.start()
    except BaseException:
        api_census.pause(False)
        raise
    try:
        _wait_for_stop(page, stop_file, say)
    except KeyboardInterrupt:
        say("\nStopped.")
    finally:
        report = rec.stop()
        api_census.pause(False)

    out = Path(diagnostics_dir) / "recording.json"
    write_shaped(out, report, words, full_list=True, mask_owner_keys=False)
    say("")
    say("Wrote %s" % mask_owner(str(out)))
    say("  %s" % rec.summary())
    if not report["steps"]:
        say("  Nothing was recorded. If you clicked, the page may have been")
        say("  replaced between starting and clicking. Try again.")
        return None

    # Even a name can be made of words on the list.
    try:
        worry = concerns(rec.report(_for_console=True), report)
    except Exception:
        # The file is already on disk and is the thing that matters. A
        # check that fails is not a reason to lose it.
        worry = ["the check over this file could not be run, so read it"
                 " through with particular care"]
    say("")
    if worry:
        say("Check the recording for %d possible personal detail%s."
            % (len(worry), "" if len(worry) == 1 else "s"))
        for line in worry[:20]:
            say("  - %s" % line)
        if len(worry) > 20:
            say("  - and %d more of the same kind." % (len(worry) - 20))
        say("")
    say("Open the recording and look for your name, account numbers, addresses or amounts.")
    say("PaperPull hides what it can, but it can miss some.")
    say("Remove or hide anything private.")
    say("Then attach it to the provider's issue on GitHub.")
    return str(out)
