"""Streamlit UI. Generation goes through chatbot.ChatBot only."""
import json
import logging
from datetime import datetime, timezone
from html import escape
from itertools import chain

import streamlit as st
import streamlit.components.v1 as components

import boot_guard
import config  # loads .env (or EVA_ENV_FILE) into the environment the guard checks

boot_guard.refuse_database_env()  # before any data call: this process must hold no database variable

import app_settings  # noqa: E402
import store as db  # noqa: E402  the data API: the app has no other way to its data
import errorlog
import limits
import logs
import products
import routing
from chatbot import (DEVICE_COOKIE, DEVICE_COOKIE_HTTPS, UNRESOLVED_LIMIT, ChatBot, PartialReply, ReplyFailed,
                     device_cookie_name)
from contact_check import valid_email, valid_phone
from guardrails import clean_image, redact_pii, safe_markdown
import i18n
from prompts import business_hours_line

db.client.clear_staff()

TITLE = "MatiX, virtual support assistant"
AVATARS = {"assistant": ":material/smart_toy:", "user": ":material/person:"}  # S1: no human-like avatar for MatiX
STAFF_AVATAR = ":material/support_agent:"  # C02: a staff reply is a person, labelled as one
LIVE_POLL_S = 5  # shortcut: fixed 5 s poll, make it a setting if load matters

CSS = """
<style>
.block-container {max-width: 760px; padding-top: 4rem !important; padding-bottom: 5rem;}
header[data-testid="stHeader"] {background: #FFFFFF; border-top: 4px solid #ED1C24;}  /* scrolled text passes under it */
.st-key-support_form_open {scroll-margin-top: 4.5rem;}  /* _page_a11y scrolls the form in below the fixed header */
.st-key-lang_picker {display: flex; justify-content: flex-end;}
h1 {font-size: 1.5rem !important; font-weight: 700 !important; letter-spacing: -0.01em; padding: 0 !important;}
.eva-sub {color: #727272; font-size: 0.9rem; margin-top: -0.4rem;}
/* The AI notice (S1): dark text on a light tint, well above WCAG AA contrast. */
.eva-disclosure {background: #E6F4FB; color: #00476B; border: 1px solid #BFE3F5; border-left: 4px solid #0088CB;
                 border-radius: 10px; padding: 0.6rem 0.85rem; margin: 0.75rem 0 0.25rem; font-size: 0.9rem;}
.eva-footnote {color: #5C5C5C; font-size: 0.8rem; text-align: center; margin: 1.5rem 0 5rem;}  /* the AI notice, last on the page */
.eva-privacy {padding-right: 2.5rem;}
.st-key-privacy_notice {position: relative;}
.st-key-privacy_close {position: absolute; top: 0.35rem; right: 0.35rem; width: auto;}  /* the X inside the bubble */
.eva-hero {background: #FFFFFF; border: 1px solid #E8E6E6; border-top: 4px solid #ED1C24; border-radius: 20px;
           padding: 1.75rem 1.5rem; margin: 1.25rem 0 1rem; box-shadow: 0 1px 2px rgba(36, 35, 35, 0.06);}
.eva-hero h2 {font-size: 1.35rem; margin: 0 0 0.35rem; padding: 0;}
.eva-hero p {color: #727272; margin: 0;}
.eva-hint {color: #727272; font-size: 0.85rem; margin: 0.5rem 0 0.25rem;}
/* Message bubbles: MatiX on a white card, the customer in light grey on the right. */
[data-testid="stChatMessage"] {background: #FFFFFF; border: 1px solid #E8E6E6; border-radius: 18px;
                               padding: 0.9rem 1rem; margin-bottom: 0.75rem;}
[data-testid="stChatMessage"]:has([aria-label="Chat message from user"]) {
    background: #F3F3F3; border-color: #E8E6E6; flex-direction: row-reverse;
    width: fit-content; max-width: 88%; margin-left: auto;}
[data-testid="stChatMessage"]:has([aria-label="Chat message from assistant"]) {margin-right: 6%;}
[data-testid="stChatMessage"]:has([aria-label="Chat message from assistant"]) [data-testid="stChatMessageAvatarCustom"] {background: #D7141C; color: #FFFFFF;}
[data-testid="stChatInput"] {border-radius: 40px; box-shadow: 0 4px 16px rgba(36, 35, 35, 0.10);}
/* G4S buttons: pill shape (theme baseRadius), bold label, red outline for secondary, visible keyboard focus. */
[data-testid^="stBaseButton-"] {font-weight: 600; border-radius: 40px;}
[data-testid^="stBaseButton-secondary"] {border-color: #ED1C24; color: #D7141C;}
[data-testid^="stBaseButton-secondary"]:hover {background: #FDECEC; border-color: #D7141C;}
[data-testid^="stBaseButton-primary"]:hover {background: #B91017; border-color: #B91017;}
[data-testid^="stBaseButton-"]:focus-visible {outline: 3px solid #0088CB; outline-offset: 2px;}
[data-testid="stForm"] {border: 1px solid #E8E6E6; border-radius: 20px; padding: 1rem 1.1rem;}
/* Starter questions: large, left-aligned tap targets. */
.st-key-suggestions button {justify-content: flex-start; text-align: left; min-height: 3.25rem;
                            background: #FFFFFF; border-color: #8A8A8A; color: #242323;
                            transition: border-color .15s, background .15s;}  /* neutral: red reads as an error */
.st-key-suggestions button > div, .st-key-suggestions button p {justify-content: flex-start; text-align: left;}
.st-key-suggestions button:hover {border-color: #242323; background: #F3F3F3;}
@media (max-width: 640px) {
    .block-container {padding-bottom: 1rem;}
    .eva-hero {padding: 1.1rem 1rem; margin: 0.75rem 0 0.5rem;}
    .st-key-suggestions button {min-height: 2.75rem;}
    [data-testid="stChatMessage"]:has([aria-label="Chat message from user"]) {max-width: 94%;}
    [data-testid="stChatMessage"]:has([aria-label="Chat message from assistant"]) {margin-right: 0;}
}
@media (prefers-reduced-motion: reduce) {* {transition: none !important;}}
/* A4: form fields need a 3:1 boundary (#8A8A8A is 3.45:1 on white); the light card borders stay as they are. */
[data-testid="stTextInputRootElement"], [data-testid="stTextAreaRootElement"], [data-testid="stChatInput"] > div {
    border-color: #8A8A8A !important;}
[data-testid="stTextInputRootElement"]:focus-within, [data-testid="stTextAreaRootElement"]:focus-within,
[data-testid="stChatInput"] > div:focus-within {border-color: #D7141C !important;}  /* keep the focus state */
/* A2: the delete button's text label is read by screen readers but hidden on screen (icon-only look). */
[class*="st-key-delete_"] button p {position: absolute; width: 1px; height: 1px; overflow: hidden;
                                    clip: rect(0 0 0 0); white-space: nowrap;}
.st-key-a11y, .st-key-device_cookie {position: absolute; height: 0; overflow: hidden;}  /* zero-height script frames */
</style>
"""
# Inside the website chat panel (static/eva-widget.js): the panel header already shows MatiX's name and status.
WIDGET_CSS = """
<style>
.block-container {max-width: 100%; padding: 0.75rem 1rem 4.5rem !important;}
.eva-hero {padding: 1rem 1.1rem; margin: 0.5rem 0 0.5rem; border-radius: 16px;}
.eva-hero h2 {font-size: 1.1rem;}
.eva-hero p {font-size: 0.92rem;}
.st-key-suggestions button {min-height: 2.5rem; border-radius: 999px;}
.st-key-suggestions [data-testid="stVerticalBlock"] {gap: 0.4rem;}
[data-testid="stChatMessage"] {padding: 0.7rem 0.8rem;}
[data-testid="stChatMessage"]:has([aria-label="Chat message from assistant"]) {margin-right: 0;}
.st-key-new_chat_top {display: flex; justify-content: flex-end;}
</style>
"""


@st.cache_resource
def _init_db():
    """Logging and staff-facing warnings, once per process. The data API owns the schema, the first-run defaults and the
    retention purge."""
    logs.setup()
    errorlog.install("chat")  # critical and functional errors -> Admin > Errors (no informational events)
    for warning in routing.retirement_warnings() + limits.unset_budget_warnings():  # staff-facing (admin page too)
        logging.warning(warning)


def _save_reply_feedback(entry, question):
    """Thumbs (and optional comment) on one reply -> the staff review queue."""
    ss = st.session_state
    key = f"fb_{entry['message_id']}"
    if ss.get(key) is None:
        return
    db.save_feedback(entry["message_id"], ss.conversation_id, redact_pii(question), redact_pii(entry["content"]),
                     entry.get("model"), 1 if ss[key] == 1 else -1, redact_pii(ss.get(f"{key}_comment", "")))


def _send_reply_comment(entry, question):
    """F11: the comment form's Send button. The thumb was saved already; a blank comment sends nothing."""
    key = f"fb_{entry['message_id']}"
    if (st.session_state.get(f"{key}_comment") or "").strip():
        _save_reply_feedback(entry, question)
        st.session_state[f"{key}_sent"] = True


def _js(value):
    """A value for an inline <script>: JSON with < and > escaped, so staff-translated text or a planted cookie
    can never close the script element (json.dumps alone leaves "</script>" intact)."""
    return json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e")




def _toggle_device():
    """F12: the sidebar box. Ticked -> a new token, this session's chats linked; unticked -> unlinked and the cookie
    cleared. The cookie itself is written by _write_device_cookie on the run that follows."""
    ss = st.session_state
    bot = ChatBot(ss)
    if ss.remember_device_box:
        ss.device_cookie = bot.remember_device()
    else:
        bot.forget_device()
        ss.device_cookie = ""


def _write_device_cookie(token):
    """Set (token) or clear ("") the device cookie on the page, from a same-origin zero-height frame."""
    age = int(config.RETENTION_DAYS * 86400) if token else 0
    script = """<script>
try {
  const page = window.parent;
  const https = page.location.protocol === "https:";
  const name = https ? %s : %s;  // must match chatbot.device_cookie_name
  page.document.cookie = name + "=" + %s + "; Max-Age=%d; Path=/; SameSite=Strict" + (https ? "; Secure" : "");
  if (https) page.document.cookie = %s + "=; Max-Age=0; Path=/";  // a pre-__Host- cookie is no longer read
} catch (e) { /* not same-origin: nothing to do */ }
</script>""" % (_js(DEVICE_COOKIE_HTTPS), _js(DEVICE_COOKIE), _js(token), age, _js(DEVICE_COOKIE))
    with st.container(key="device_cookie"):
        components.html(script, height=0)


def _save_rating():
    ss = st.session_state
    key = f"rating_{ss.conversation_id}"
    if ss.get(key) is not None:
        db.save_rating(ss.conversation_id, 1 if ss[key] == 1 else -1, redact_pii(ss.get(f"{key}_comment", "")))


def _end_chat(outcome):
    ss = st.session_state
    db.end_conversation(ss.conversation_id, outcome)
    ss.ending = None
    ChatBot(ss).new_conversation(ss.get("product"))
    st.rerun()


def _new_chat():
    ss = st.session_state
    ChatBot(ss).new_conversation(ss.get("product"))  # a new chat keeps the product (a widget on a product page)


def _pick_product(product):
    """The customer picked a product (or "I'm not sure"): re-seed the unsent chat with that product's content; a question
    typed before the pick is sent now."""
    ss = st.session_state
    ChatBot(ss).new_conversation(product)
    pending = ss.pop("pick_pending", None)
    if pending:
        ss.pending_prompt, ss.pending_image = pending["prompt"], pending["image"]


def _product_guess():
    """The one product a typed-before-picking question points to by keyword, or None (no match, several, or the
    customer already said no). Matched in code on the redacted text; nothing is sent to a model."""
    pending = ss.get("pick_pending")
    if not pending or not pending.get("prompt") or ss.get("pick_declined"):
        return None
    found = products.match(redact_pii(pending["prompt"]))
    return found[0] if len(found) == 1 else None


def _continue_with(product):
    """The customer took the offered "Continue with <product>": a NEW chat for that product (the history is append-only),
    linked to this one, with their last question ready to send. No summary of the old chat reaches the model."""
    ss = st.session_state
    bot = ChatBot(ss)
    question, previous = bot.last_customer_text(), ss.conversation_id
    bot.new_conversation(product, continued_from=previous)
    ss.moved_question = question or None


def _send_moved():
    ss = st.session_state
    ss.pending_prompt = ss.pop("moved_question", None)


def _change_product():
    """A new chat with the picker: the history is append-only, so a chat never changes product. This one stays in History."""
    ChatBot(st.session_state).new_conversation()


def _talk_to_person():
    """C2: a ticket for a person with no model call, so it works even when every model is down."""
    bot = ChatBot(st.session_state)
    if bot._session_contact()["contact_phone"]:
        bot.request_human("customer_button")
    else:  # no phone yet: send them to the form, which checks it, instead of filing a request nobody can call back
        st.session_state.support_form_open = st.session_state.scroll_to_form = True


def _send_request():
    """The support form: a ticket for a person with the contact details typed in the form, no model call.
    Phone is required; email is optional but must be an address if typed."""
    ss = st.session_state
    phone, email, message = ss.form_phone.strip(), ss.form_email.strip(), ss.form_message.strip()
    ss.form_error = ("form_phone_invalid" if not valid_phone(phone)
                     else "form_email_invalid" if email and not valid_email(email) else None)
    if ss.form_error:
        ss.support_form_open = ss.scroll_to_form = True
        return
    contact = {"contact_phone": phone, "contact_name": ss.form_name.strip(), "plate": ss.form_plate.strip(),
               "contact_email": email}
    ChatBot(ss).request_human("customer_form", words=[redact_pii(message)] if message else None, contact=contact)


def _retry():
    st.session_state.retry_requested = True


def _change_language():
    ss = st.session_state
    if ss.lang_picker in i18n.languages():  # clicking the selected option clears it: keep the current language
        ChatBot(ss).choose_language(ss.lang_picker)  # an explicit choice: it sticks, whatever language they type in


def _page_a11y(lang, message, nonce, scroll=None, note=""):
    """A3: set the page's lang (Streamlit always serves lang="en"). A1: say `message` (fixed i18n text, never model
    text) through a role="status" region kept in the page body, outside Streamlit's React tree. The component frame is
    same-origin; `nonce` changes the frame so the script runs again for each new reply.
    scroll: "form" shows the support form's top, "top" the page top; Streamlit pins chat pages to the bottom, which on
    a phone hides the header and the form's phone field.
    note (F4): st.chat_input ignores any change longer than max_chars, so a long paste vanished without a word. A
    paste that would pass config.MAX_INPUT_CHARS is cut to fit, and `note` is shown and announced. The handler is
    re-added by each new frame (the old frame's functions die with it)."""
    script = """<script>/* %s */
try {
  const doc = window.parent.document;
  doc.documentElement.lang = %s;
  let live = doc.getElementById("eva-live");
  if (!live) {
    live = doc.createElement("div");
    live.id = "eva-live";
    live.setAttribute("role", "status");
    live.style.cssText = "position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap";
    doc.body.appendChild(live);
  }
  const say = %s;
  if (say) { live.textContent = ""; setTimeout(() => { live.textContent = say; }, 150); }
  const target = {form: ".st-key-support_form_open", top: '[data-testid="stMainBlockContainer"]'}[%s];
  if (target) [300, 900].forEach(ms => setTimeout(() => doc.querySelector(target)?.scrollIntoView({block: "start"}), ms));
  const view = doc.defaultView, limit = %s, note = %s;
  if (view.evaPaste) doc.removeEventListener("paste", view.evaPaste, true);
  view.evaPaste = ev => {
    const box = ev.target;
    if (!box || box.dataset?.testid !== "stChatInputTextArea") return;
    const pasted = ev.clipboardData?.getData("text") || "";
    const start = box.selectionStart, end = box.selectionEnd, kept = box.value.length - (end - start);
    if (kept + pasted.length <= limit) return;
    ev.preventDefault();
    const value = box.value.slice(0, start) + pasted.slice(0, Math.max(0, limit - kept)) + box.value.slice(end);
    Object.getOwnPropertyDescriptor(view.HTMLTextAreaElement.prototype, "value").set.call(box, value);
    box.dispatchEvent(new view.Event("input", {bubbles: true}));  // React's onChange, now within max_chars
    let tip = doc.getElementById("eva-limit");
    if (!tip) {
      tip = doc.createElement("div");
      tip.id = "eva-limit";
      tip.setAttribute("role", "status");
      tip.style.cssText = "position:fixed;left:50%%;bottom:6.5rem;transform:translateX(-50%%);z-index:1000;"
        + "max-width:min(90vw,40rem);padding:.6rem .9rem;border-radius:12px;background:#242323;color:#FFFFFF;font-size:.9rem";
      doc.body.appendChild(tip);
    }
    tip.textContent = note;
    tip.hidden = false;
    view.clearTimeout(view.evaTip);
    view.evaTip = view.setTimeout(() => { tip.hidden = true; }, 8000);
  };
  doc.addEventListener("paste", view.evaPaste, true);
} catch (e) { /* not same-origin: nothing to do */ }
</script>""" % (nonce, _js(lang), _js(message), _js(scroll), config.MAX_INPUT_CHARS, _js(note))
    with st.container(key="a11y"):
        components.html(script, height=0)


def _with_typing_indicator(chunks, label):
    """Show 'typing' until the first words arrive (screening and thinking take a few seconds)."""
    with st.spinner(label):
        first = next(chunks, None)
    return chain([first] if first is not None else [], chunks)


_init_db()
app_settings.refresh()  # admin settings changed on the admin page apply from this run
st.set_page_config(page_title="MatiX · G4S Telematix", page_icon=":material/smart_toy:",
                   initial_sidebar_state="collapsed")
st.markdown(CSS, unsafe_allow_html=True)
ss = st.session_state
WIDGET = st.query_params.get("widget") == "1"  # opened inside the website chat panel
if WIDGET:
    st.markdown(WIDGET_CSS, unsafe_allow_html=True)
LANGUAGES = i18n.languages()
if "lang" not in ss and st.query_params.get("lang") in LANGUAGES:  # the host page's language, first visit only
    ss.lang, ss.lang_explicit = st.query_params["lang"], True
if "client_ip" not in ss:  # staff audit and the O3 per-IP rate limit; never sent to the model
    # Only proxy-set headers are trusted (config.TRUSTED_PROXY_HOPS); a browser-sent X-Forwarded-For is ignored.
    headers = st.context.headers
    ss.client_ip = limits.client_ip(headers, st.context.ip_address)
    if config.TRUSTED_PROXY_HOPS == 0 and headers.get("X-Forwarded-For"):
        logging.warning("X-Forwarded-For present but TRUSTED_PROXY_HOPS=0: every client behind the proxy shares "
                        "one IP bucket. Set TRUSTED_PROXY_HOPS to the number of proxies in front of Streamlit.")
    ss.user_agent = (headers.get("User-Agent") or "")[:300] or None
bot = ChatBot(ss)  # seeds ss.messages with seed_messages() on first run; they are never displayed
if "restore_checked" not in ss:  # C06: a refresh is a new session; the ?chat= token reopens the visitor's chat
    ss.restore_checked = True
    bot.restore(st.query_params.get("chat"))
if "device_checked" not in ss:  # F12: an opted-in device's cookie lists its chats in History (none is opened)
    ss.device_checked = True
    if config.REMEMBER_DEVICE and not WIDGET and bot.restore_device(
            st.context.cookies.get(device_cookie_name(st.context.url))):
        ss.device_cookie = ss.device_token  # written again with a fresh expiry
if "product_checked" not in ss:  # the host page's product (widget data-product / ?product=), first visit only
    ss.product_checked = True
    wanted = st.query_params.get("product")
    if wanted and products.enabled() and products.valid(wanted) and ss.conversation_id is None and not ss.display:
        bot.new_conversation(wanted)
# Product scoping on and nothing picked yet: the picker replaces the hero, and nothing is sent until a pick.
picking = products.enabled() and ss.get("product") is None and ss.conversation_id is None and not ss.display
# Every state change ends in a rerun or an on_click callback, so syncing here keeps the URL on the current chat.
resume_token = ss.resume_tokens.get(ss.conversation_id) if config.RESUME_MINUTES else None
if resume_token:
    st.query_params["chat"] = resume_token
elif "chat" in st.query_params:
    del st.query_params["chat"]
t = i18n.texts(ss.lang)  # staff-edited text: escape it before any HTML
scroll = "form" if ss.pop("scroll_to_form", False) else (None if ss.display else "top")
ss.scroll_n = ss.get("scroll_n", 0) + bool(scroll)  # a new frame each time, so the scroll runs again
_page_a11y(ss.lang, t["replied"] if ss.pop("announce_reply", False) else "", f"{len(ss.display)}.{ss.scroll_n}", scroll,
           t["input_too_long"].format(max=f"{config.MAX_INPUT_CHARS:,}"))

ss.lang_picker = ss.lang  # follows ss.lang when a reopened conversation restores its language
if WIDGET:
    lang_col, new_col = st.columns([3, 2], vertical_alignment="center")
else:
    title_col, lang_col = st.columns([3, 2], vertical_alignment="center")
    title_col.title(TITLE, anchor=False)
    title_col.markdown(f'<div class="eva-sub">{escape(t["subtitle"], quote=False)}</div>', unsafe_allow_html=True)
    new_col = lang_col
with lang_col:
    st.segmented_control("Language", LANGUAGES, format_func=i18n.labels().get, key="lang_picker",
                         on_change=_change_language, label_visibility="collapsed")
if ss.display:
    new_col.button(t["new"], icon=":material/add:", key="new_chat_top", on_click=_new_chat, help=t["new_help"])
if products.enabled() and ss.get("product") is not None:
    new_col.button(t["product_change"], icon=":material/swap_horiz:", key="product_change", on_click=_change_product,
                   help=t["product_change_help"])
# Always on screen and a native button, so it is reachable with Tab and Enter.
new_col.button(t["talk_to_person"], icon=":material/person:", key="talk_to_person", on_click=_talk_to_person,
               help=t["talk_to_person_help"], disabled=bool(ss.handoff_ticket))

# Evaluation #11: the privacy notice comes before any phone number is asked for (the form below, or MatiX in the chat).
# The customer may close it (2026-12-19); it stays closed for this browser session only.
if not ss.get("privacy_closed"):
    with st.container(key="privacy_notice"):
        st.markdown(f'<div class="eva-disclosure eva-privacy" role="note" aria-label="{escape(t["privacy_label"])}">'
                    f'{escape(t["privacy_notice"])}</div>', unsafe_allow_html=True)
        st.button("", icon=":material/close:", key="privacy_close", type="tertiary", help=t["privacy_close"],
                  on_click=lambda: ss.update(privacy_closed=True))
# One way to ask for a person (2026-12-19): the "Talk to a person" button above. Its form shows only once opened,
# and closing the expander hides it again.
if not ss.handoff_ticket and ss.get("support_form_open"):  # one ticket per chat: once it exists the banner below replaces the form
    with st.expander(t["form_title"], icon=":material/call:", key="support_form_open", on_change="rerun"):  # keyed state, so code can reopen it after the user closed it
        with st.form("support_form"):
            st.text_input(t["form_name"], key="form_name", max_chars=100, autocomplete="name")
            st.text_input(t["form_phone"], key="form_phone", max_chars=30, autocomplete="tel")
            st.text_input(t["form_email"], key="form_email", max_chars=120, autocomplete="email")
            st.text_input(t["form_plate"], key="form_plate", max_chars=20)
            st.text_area(t["form_message"], key="form_message", max_chars=config.MAX_INPUT_CHARS)
            st.form_submit_button(t["send_request"], type="primary", icon=":material/send:", on_click=_send_request)
        if ss.get("form_error"):
            st.error(t[ss.form_error])
# The request banner sits where the form was, so a callback confirmation shows next to it (audit).
held = bool(ss.conversation_id and db.takeover_holder(ss.conversation_id))  # C02: a person holds the chat
live = held or bool(ss.handoff_ticket and app_settings.live_hours_open())
if ss.handoff_ticket:
    ticket = db.list_tickets(ss.conversation_id)[0]
    details = " · ".join(filter(None, [
        ticket["plate"] and f"{t['plate']}: **{ticket['plate']}**",
        ticket["contact_phone"] and f"{t['phone']}: **{ticket['contact_phone']}**",
    ]))
    hours = business_hours_line(ss.lang)  # staff-managed content only; hidden while unconfirmed
    st.info(f"{t['request_number']}: **REQ-{ticket['ref']}**  \n" + (details + "  \n" if details else "")
            + t["colleague"] + (f"  \n{hours}" if hours else "")
            + ("" if ticket["contact_phone"] else f"  \n{t['handoff_no_phone']}")
            + (f"  \n{t['live_held' if held else 'live_open']}" if live else ""), icon=":material/confirmation_number:")
if "disclosure_shown_at" not in ss:  # stored on the conversation when it is created (chatbot._conversation_id)
    ss.disclosure_shown_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

with st.sidebar:
    st.button(t["new_chat"], icon=":material/add:", type="primary", on_click=_new_chat, use_container_width=True)
    st.subheader(t["history"], anchor=False)
    mine = ss.session_conversation_ids  # only conversations started in this browser session
    conversations = db.list_conversations(mine)
    if not conversations:
        st.caption(t["history_empty"])
    for conversation in conversations:
        cid = conversation["id"]
        open_col, delete_col = st.columns([5, 1])
        label = conversation["title"] or t["untitled"].format(id=cid)
        if open_col.button(label, key=f"open_{cid}", type="primary" if cid == ss.conversation_id else "tertiary"):
            if cid in mine:
                bot.load_conversation(cid)
            st.rerun()
        if delete_col.button(t["delete"], icon=":material/delete:", key=f"delete_{cid}", type="tertiary",
                             help=t["delete_help"]):
            if cid in mine:
                db.delete_conversation(cid)
                mine.remove(cid)
                if cid == ss.conversation_id:
                    bot.new_conversation(ss.get("product"))
            st.rerun()

    if config.REMEMBER_DEVICE and not WIDGET:  # F12: opt-in, off until the customer ticks it
        ss.setdefault("remember_device_box", bool(ss.device_token))
        st.checkbox(t["remember_device"], key="remember_device_box", on_change=_toggle_device)
        st.caption(t["remember_help"].format(days=config.RETENTION_DAYS))
    if "device_cookie" in ss:
        _write_device_cookie(ss.pop("device_cookie"))

    if ss.conversation_id:
        st.divider()
        st.caption(t["rate_chat"])
        rating_key = f"rating_{ss.conversation_id}"
        with st.form(f"rating_form_{ss.conversation_id}", border=False):
            st.feedback("thumbs", key=rating_key)
            st.text_input(t["improve"], key=f"{rating_key}_comment")
            st.form_submit_button(t["send_feedback"], on_click=_save_rating)
        if ss.get("ending") == ss.conversation_id:  # V2: the customer says whether it was solved, or skips
            st.caption(t["solved_question"])
            for col, (answer, outcome) in zip(st.columns(3), [("solved_yes", "confirmed_resolved"),
                                                              ("solved_no", "not_solved"),
                                                              ("solved_skip", "assumed_resolved")]):
                if col.button(t[answer], key=f"end_{outcome}", use_container_width=True):
                    _end_chat(outcome)
        elif st.button(t["end_chat"], icon=":material/logout:", use_container_width=True):
            if ss.handoff_ticket:
                _end_chat("escalated")
            ss.ending = ss.conversation_id
            st.rerun()

image = None  # C08: guardrails.clean_image's (media_type, base64) for this message's one attachment
if config.IMAGE_UPLOADS:
    st.caption(t["image_notice"])  # no redaction of images: the customer is asked not to send faces or plates
    exts = config.IMAGE_TYPES + (["jpg"] if "jpeg" in config.IMAGE_TYPES else [])
    sent = st.chat_input(t["input"], max_chars=config.MAX_INPUT_CHARS, accept_file=True, file_type=exts)
    prompt = sent and sent.text
    if sent and sent.files:
        try:
            image = clean_image(sent.files[0].getvalue())
        except ValueError:
            st.error(t["image_rejected"].format(types=", ".join(config.IMAGE_TYPES).upper(),
                                                mb=f"{config.IMAGE_MAX_BYTES / 1e6:g}"))
            prompt = None  # nothing from this message is sent or stored; the customer sends it again
else:
    prompt = st.chat_input(t["input"], max_chars=config.MAX_INPUT_CHARS)
if not prompt and not image:  # a question with an image, typed before the product was picked
    image = ss.pop("pending_image", None)
prompt = (prompt or "").strip() or ("" if image else ss.pop("pending_prompt", None))  # blank input is no message
if picking and (prompt or image):  # kept until the customer picks a product; nothing is sent or stored before
    ss.pick_pending = {"prompt": prompt, "image": image}
    ss.pick_declined = False
    prompt, image = "", None
shown = " ".join(filter(None, [prompt, image and t["image_attached"]]))  # the image itself is never echoed

def _hero(title, body):
    """The welcome card: i18n text only (approved, staff-edited), escaped before it becomes HTML."""
    st.markdown(f'<div class="eva-hero"><h2>{escape(title, quote=False)}</h2><p>{escape(body, quote=False)}</p></div>',
                unsafe_allow_html=True)


if picking:
    _hero(t["product_pick_title"], t["product_pick_body"])
    guess = _product_guess()
    if guess:  # keywords matched exactly one product: ask, never switch silently
        name = i18n.product_name(t, guess)
        st.info(t["product_guess"].format(name=name), icon=":material/help:")
        yes, no = st.columns(2)
        yes.button(t["product_guess_yes"].format(name=name), key="product_guess_yes", type="primary",
                   use_container_width=True, on_click=_pick_product, args=(guess,))
        no.button(t["product_guess_no"], key="product_guess_no", use_container_width=True,
                  on_click=lambda: ss.update(pick_declined=True))
    elif ss.get("pick_pending"):
        st.info(t["product_pick_first"], icon=":material/touch_app:")
    choices = [(product, i18n.product_name(t, product)) for product in products.ids()]
    with st.container(key="product_picker"):
        per_row = 1 if WIDGET else 2
        for offset in range(0, len(choices), per_row):
            for col, (product, name) in zip(st.columns(per_row), choices[offset:offset + per_row]):
                col.button(name, key=f"product_{product}", use_container_width=True, type="primary",
                           on_click=_pick_product, args=(product,))
        st.button(t["product_unsure"], key="product_unsure", icon=":material/help:", use_container_width=True,
                  on_click=_pick_product, args=(products.UNSURE,))
elif not ss.display and not shown:
    _hero(t["hero_title"], t["hero_body"])
    if ss.get("product") not in (None, products.UNSURE):
        st.caption(t["product_current"].format(name=i18n.product_name(t, ss.product)))
    if ss.get("moved_question"):
        st.info(t["product_moved_note"].format(name=i18n.product_name(t, ss.product)), icon=":material/swap_horiz:")
        st.button(t["product_moved_ask"].format(question=ss.moved_question[:120]), key="moved_ask", icon=":material/send:",
                  use_container_width=True, type="primary", on_click=_send_moved)
    st.markdown(f'<div class="eva-hint">{escape(t["try"], quote=False)}</div>', unsafe_allow_html=True)
    starters = db.starter_questions(ss.product, ss.lang) if ss.get("product") is not None else []
    suggestions = ([(":material/help:", row["text"]) for row in starters] if starters  # staff-approved, per product
                   else [(icon, t[f"suggest_{i + 1}"]) for i, icon in enumerate(i18n.SUGGESTION_ICONS)])
    with st.container(key="suggestions"):
        per_row = 1 if WIDGET else 2  # the chat panel is narrow: one chip per line
        for offset in range(0, len(suggestions), per_row):
            row = suggestions[offset:offset + per_row]
            for i, (col, (icon, question)) in enumerate(zip(st.columns(per_row), row)):
                col.button(question, icon=icon, key=f"suggest_{offset + i}", use_container_width=True,
                           on_click=lambda text=question: ss.update(pending_prompt=text))



@st.fragment(run_every=LIVE_POLL_S)
def _live_poll(was_held):
    """C02: while a person holds the chat, or may join it, rerun when a staff reply, pickup or hand-back arrives."""
    cid = ss.conversation_id
    if db.last_staff_message_id(cid) > ss.get("staff_seen", 0) or bool(db.takeover_holder(cid)) != was_held:
        st.rerun()


if ss.handoff_ticket or held:  # outside hours too: a reply sent just before a hand-back still shows
    bot.sync_staff_replies()
if live:
    _live_poll(held)

for i, entry in enumerate(ss.display):
    with st.chat_message(entry["role"], avatar=STAFF_AVATAR if entry.get("staff") else AVATARS[entry["role"]]):
        if entry.get("staff"):
            st.caption(t["staff_label"])
        st.markdown(safe_markdown(entry["content"]))  # S3: no links, images or auto-links from customer or model
        if entry.get("partial"):  # O2: words that arrived before the reply broke off
            st.caption(t["partial_note"])
        if entry.get("message_id"):
            question = ss.display[i - 1]["content"] if i else ""
            key = f"fb_{entry['message_id']}"
            st.feedback("thumbs", key=key, on_change=_save_reply_feedback, args=(entry, question))
            if ss.get(key) is not None:
                st.caption(t["feedback_thanks"])  # F11: the thumb is saved at once
                if ss.get(f"{key}_sent"):
                    st.caption(t["feedback_sent"])
                else:
                    with st.form(f"{key}_form", border=False):
                        st.text_input(t["reply_feedback"], key=f"{key}_comment")
                        st.form_submit_button(t["send_feedback"], icon=":material/send:",
                                              on_click=_send_reply_comment, args=(entry, question))

offer = ss.get("switch_offer")
if offer and offer in products.ids() and offer != ss.get("product") and ss.display:
    st.button(t["product_switch_offer"].format(name=i18n.product_name(t, offer)), key="product_switch",
              icon=":material/swap_horiz:", help=t["product_switch_help"].format(name=i18n.product_name(t, offer)),
              on_click=_continue_with, args=(offer,))

if ss.get("unresolved_turns", 0) >= UNRESOLVED_LIMIT - 1 and not ss.handoff_ticket:
    st.info(t["offer_human"], icon=":material/person:")  # display-only; the next unresolved turn opens a ticket
elif ss.get("soft_capped") and not ss.handoff_ticket:
    st.info(t["soft_cap_offer"], icon=":material/person:")  # O3 conversation soft cap: display-only

retry = not shown and not held and ss.pop("retry_requested", False) and ss.get("retry_pending")
if ss.get("retry_pending") and not shown and not retry and not held:
    # O2/O5: the last turn got no full reply. The message is stored; the customer chooses to retry (never automatic).
    st.warning(t["unavailable_saved"], icon=":material/cloud_off:")  # F2: the failed turn shows no reply text
    st.button(t["retry"], icon=":material/refresh:", key="retry_turn", on_click=_retry)


def _stream_into(placeholder, chunks):
    """Stream a reply into the placeholder; show the final text if display filters or the output check changed it."""
    with placeholder.container():
        streamed = st.write_stream(_with_typing_indicator((safe_markdown(c) for c in chunks), t["typing"]))
    if safe_markdown(bot.last_reply) != streamed:
        placeholder.markdown(safe_markdown(bot.last_reply))
    ss.display.append({"role": "assistant", "content": bot.last_reply,
                       "message_id": bot.last_message_id, "model": bot.last_model})


if shown and held:  # C02: the AI does not answer; the colleague reads it in the staff inbox
    if prompt:  # shortcut: an attached image is dropped while held, add it if staff need photos live
        ss.display.append({"role": "user", "content": prompt})
        bot.save_held_turn(prompt)
    st.rerun()
if shown or retry:
    ss.announce_reply = True  # A1: the run after this turn's rerun tells screen readers a reply arrived
    ss.switch_offer = ss.moved_question = None  # a new message: an earlier offer or waiting question is stale
    if shown:
        ss.display.append({"role": "user", "content": shown})
        with st.chat_message("user", avatar=AVATARS["user"]):
            st.markdown(safe_markdown(shown))
    with st.chat_message("assistant", avatar=AVATARS["assistant"]):
        placeholder = st.empty()
        bot.on_queued = lambda: placeholder.caption(t["queued"])  # O5: every model slot is taken; waiting
        try:
            if retry:
                _stream_into(placeholder, bot.retry_turn())
            else:
                bot.resolve_language(prompt)  # the reply language, before any reply (safety, gate, screen) is worded
                safety = bot.safety_turn(prompt)  # C1: before route(), whose Haiku screen is itself a model call
                if safety:
                    placeholder.markdown(safety)
                    ss.display.append({"role": "assistant", "content": safety})
                    st.rerun()  # the handoff banner shows the request number
                refused = bot.gate(prompt)  # O3: rate limit, budget, conversation cap; before any model call
                if refused:
                    placeholder.markdown(bot.last_reply)
                    ss.display.append({"role": "assistant", "content": bot.last_reply})
                    st.rerun()
                with st.spinner(t["typing"]):
                    model = bot.route(prompt, image)
                if model:
                    _stream_into(placeholder, bot.stream_reply(prompt, model, image))
                else:
                    reply = bot.screened_reply()
                    bot.save_hidden_turn(prompt, reply)
                    placeholder.markdown(reply)
                    ss.display.append({"role": "assistant", "content": reply})
        except ReplyFailed as exc:
            # O5: the customer's message (and any partial reply) is stored; the rerun shows the retry offer.
            # No words at all: last_reply is empty and no ticket opens; the rerun shows the warning and Try again.
            if bot.last_reply:
                ss.display.append({"role": "assistant", "content": bot.last_reply,
                                   "partial": isinstance(exc, PartialReply), "model": bot.last_model})
        except Exception as exc:
            # Failed before the message was stored (e.g. the database): undo the displayed user turn.
            logging.error("customer turn failed: %s", type(exc).__name__, extra={"error_code": "customer_turn_failed", "source": "chat"})  # class only: a message may hold data
            if shown:
                ss.display.pop()
            ss.pop("announce_reply", None)  # no reply to announce; the error box is shown instead
            placeholder.error(t["unavailable"])
            st.stop()
    st.rerun()  # refresh the sidebar list, the handoff banner, the feedback widgets and the retry offer

# S1: the AI notice is a footnote at the end of the page: i18n.texts only (approved, escaped); display-only, never in stored history.
st.markdown(f'<div class="eva-footnote" role="note" aria-label="{escape(t["disclosure_label"])}">'
            f'{escape(t["disclosure"])}</div>', unsafe_allow_html=True)
