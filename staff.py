"""Sign-in gate shared by the staff pages (admin, usage & audit, feedback, weekly review, lessons)."""
import base64
import calendar
import datetime
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time

import streamlit as st
from streamlit.errors import StreamlitAPIException

import app_settings
import boot_guard
import config
import store as db
import i18n
import products
import store
from guardrails import safe_markdown, strip_language_note, unmask


# Staff pages only (never customer or model text): readable disabled buttons and a visible keyboard focus.
STAFF_CSS = """
<style>
[data-testid^="stBaseButton-"] {font-weight: 600;}
[data-testid^="stBaseButton-"]:disabled {color: #5F5F5F !important; background: #EDEDED !important;
                                          border-color: #C9C9C9 !important; opacity: 1 !important; cursor: not-allowed;}
[data-testid^="stBaseButton-"]:focus-visible {outline: 3px solid #0088CB; outline-offset: 2px;}
[data-testid="stExpander"] summary:hover {background: #F7F7F7;}
</style>
"""


def _tier(email):
    """The tier the data API gives this email (the allowlists, or the RBAC tables once staff users exist); None for
    nobody. Any failure denies: nobody gets in because the check could not run."""
    try:
        return store.resolve_access(email)[0]
    except Exception as exc:
        logging.warning("staff access lookup failed: %s", type(exc).__name__)
        return None


def _permissions(email):
    """The 'resource:action' permissions the data API gives this email (db.resolve_access); none on any failure."""
    try:
        return store.resolve_access(email)[1]
    except Exception as exc:
        logging.warning("staff access lookup failed: %s", type(exc).__name__)
        return frozenset()


def can(permission):
    """May the signed-in person do this? Only after require_staff(read=...) on this run; otherwise nobody can."""
    return permission in st.session_state.get("staff_permissions", ())


def _role(email):
    """The page role: administrators count as editors on the pages."""
    tier = _tier(email)
    return "editor" if tier == "admin" else tier


def _api_role(email, role):
    """The role the staff API is told: 'admin' for an administrator, otherwise the page role."""
    return "admin" if role == "editor" and _tier(email) == "admin" else role


def require_staff(allow=("editor", "viewer"), read=None):
    """S4: the signed-in role, or stop the page. A page opens by role (`allow`: a translator opens only the pages that
    allow 'translator', pages/translations.py) or, once migrated, by the permission `read` (can() then answers for the
    page's own actions, whatever the tier). Checked on every run, so removing someone from the allowlist or an idle
    timeout takes effect on their next click, not when Streamlit's 30-day login cookie expires."""
    st.session_state.pop("staff_grid_frames", None)  # the tables of this run only (staff_grid.grid fills it; tests read it)
    st.session_state.pop("staff_permissions", None)
    role = _signed_in_role()
    actor = staff_email()
    if read:
        permissions = _permissions(actor)
        if not any(p in permissions for p in ((read,) if isinstance(read, str) else read)):  # a tuple = any of them
            st.error("This account can open only the Translations page." if role == "translator"
                     else "This account may not open this page.")
            st.stop()
        st.session_state.staff_permissions = permissions
    elif role not in allow:
        st.error("This account can open only the Translations page.")
        st.stop()
    store.client.bind_staff(actor, _api_role(actor, role))
    return role


def _signed_in_role():
    store.client.clear_staff()
    st.set_page_config(layout="wide")  # staff pages hold tables, charts and a 5-link menu: the centred column is too narrow
    st.markdown(STAFF_CSS, unsafe_allow_html=True)
    boot_guard.refuse_database_env()  # a staff page opened first must stop a process holding database variables too
    app_settings.refresh()  # admin settings changed in another session apply on this run
    if config.STAFF_AUTH == "password":
        st.session_state.staff_role = _password_gate()
        return st.session_state.staff_role
    if not st.user.get("is_logged_in"):  # Community Cloud without [auth]: st.user has no such key, so fail closed
        st.info("Staff pages need a company sign-in.")
        if st.button("Sign in", type="primary"):
            try:
                st.login()
            except Exception:  # no [auth] section in .streamlit/secrets.toml: fail closed
                st.error("Staff sign-in is not configured. See README, section “Staff sign-in”.")
        st.stop()
    email = (st.user.get("email") or "").lower()
    role = _role(email)
    if role is None:
        st.error("This account is not allowed to open the staff pages.")
        st.button("Sign out", on_click=st.logout)
        st.stop()
    api_staff_token = store.client.bind_staff(email, _api_role(email, role))
    try:
        active = db.staff_seen(email, config.STAFF_IDLE_MINUTES)
    finally:
        store.client.reset_staff(api_staff_token)
    if not active:
        st.logout()
        st.stop()
    st.session_state.staff_role = role
    return role


def notify(kind, text):
    """Queue a message for the next run: staff actions end in st.rerun(), which would wipe anything shown now."""
    st.session_state.setdefault("staff_notices", []).append((kind, text))


def show_notices():
    """Show (once) what notify() queued. Call it near the top of a page, after staff_nav()."""
    for kind, text in st.session_state.pop("staff_notices", []):
        (st.success if kind == "success" else st.error)(text)


def session_active(role="editor", permission=None):
    """For st.fragment auto-refreshes, which skip require_staff: still on the allowlist with this role and not idle.
    Checks only; never records activity (a refresh is not the person clicking). When it returns True the person is also
    bound for the staff API calls the fragment makes next: a fragment rerun starts without the identity that
    require_staff bound in the page run (every staff run starts with clear_staff, so it never outlives the run).
    A migrated page passes the `permission` it needs instead of a role."""
    email = staff_email()
    actual = _role(email) if email else None
    if not email or (permission not in _permissions(email) if permission else actual != role) or actual is None:
        return False
    api_role = _api_role(email, actual)
    if config.STAFF_AUTH == "password":
        seen = st.session_state.get("staff_seen")
        if seen and time.time() - seen > config.STAFF_IDLE_MINUTES * 60:
            return False
    else:
        api_staff_token = store.client.bind_staff(email, api_role)
        try:
            if db.staff_idle(email, config.STAFF_IDLE_MINUTES):
                return False
        finally:
            store.client.reset_staff(api_staff_token)
    store.client.bind_staff(email, api_role)
    return True


def run_signed_in(call, *args, role="editor", permission=None):
    """Run a data call from an on_click callback and return its result. Streamlit runs callbacks BEFORE the page script,
    so require_staff() has not bound the signed-in person yet and a staff API call would fail as "staff data API is not
    configured". Checks the person as session_active does (allowlist role, not idle) and binds them for this one call;
    a signed-out, removed or idle person runs nothing (the page script stops them on the rerun that follows)."""
    before = store.client.staff_identity()
    if not session_active(role, permission):
        return None
    email = staff_email()
    token = store.client.bind_staff(email, _api_role(email, _role(email)))
    try:
        return call(*args)
    finally:
        store.client.reset_staff(token)
        if before is None:
            store.client.clear_staff()  # session_active bound the person; this helper binds for one call only


def staff_email():
    """The signed-in staff member's email: the actor recorded on every change."""
    if config.STAFF_AUTH == "password":
        return st.session_state.get("staff_user")
    return (st.user.get("email") or "").lower() or None


def is_admin():
    """May change settings (STAFF_ADMINS)."""
    return (staff_email() or "") in config.STAFF_ADMINS


def is_rbac_admin():
    """May manage staff users, roles, groups and ACL templates (pages/access.py): the administrator tier, from the
    environment break-glass list or the RBAC tables."""
    return _tier(staff_email() or "") == "admin"


def is_translation_admin():
    """May approve translations, edit English and manage languages (STAFF_TRANSLATION_ADMINS or STAFF_ADMINS)."""
    return i18n.can_review(staff_email())


def friendly_error(exc):
    """A message a staff member can act on, for an exception from a save. Never the raw SQL error."""
    if isinstance(exc, (PermissionError, ValueError)) and not isinstance(exc, db.DBError):
        return str(exc)
    text = str(exc)
    if isinstance(exc, db.OperationalError) and "may not have been saved" in text:
        return "The connection to the database was lost. The change may not have been saved: check, then try again."
    if isinstance(exc, db.OperationalError) and "locked" in text:
        return "The database is busy with another save. Wait a few seconds, then try again. Nothing was changed."
    if isinstance(exc, db.IntegrityError) and ("append-only" in text or "never deleted" in text):
        return "History cannot be edited or deleted. Nothing was changed: save a new version instead."
    if isinstance(exc, db.IntegrityError):
        return f"The database refused this change ({text}). Nothing was changed."
    logging.warning("staff action failed: %s", type(exc).__name__)  # the type only: messages may hold data
    return "Something went wrong and nothing was saved. Try again; if it keeps happening, tell engineering."


_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32}
_DUMMY = "scrypt$" + "00" * 16 + "$" + "00" * 32  # checked for unknown usernames, so timing does not reveal them
LOGIN_ATTEMPTS, LOGIN_WINDOW_S = 5, 900  # per username: 5 failed tries, refilled over 15 minutes; a success resets


def hash_password(password, salt=None):
    """'scrypt$<salt hex>$<hash hex>' (stdlib scrypt). `python ops.py hash-password` prints one for .env."""
    salt = salt or os.urandom(16)
    return f"scrypt${salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT).hex()}"


def check_password(email, password):
    """True when this email has a STAFF_PASSWORD_HASHES entry and the password matches it."""
    stored = config.STAFF_PASSWORD_HASHES.get(email)
    try:
        _, salt, _ = (stored or _DUMMY).split("$")
        candidate = hash_password(password, bytes.fromhex(salt))
    except ValueError:  # a malformed entry in .env never signs anyone in
        logging.warning("STAFF_PASSWORD_HASHES has a malformed entry")
        return False
    return hmac.compare_digest(candidate, stored or _DUMMY) and stored is not None


SESSION_COOKIE = "eva_staff_session"
_COOKIE_MAX_AGE_S = 30 * 24 * 3600  # the database enforces the real limits (idle timeout, 30-day cap)
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{20,100}")
_TOUCH_EVERY_S = 60  # how often an active person's last-seen time is moved forward


def _cookie_token():
    """The session token the browser sent when this Streamlit session connected (st.context.cookies is read-only and
    is not refreshed by later reruns), or None."""
    try:
        token = st.context.cookies.get(SESSION_COOKIE)
    except Exception:  # no request context (a script run outside a browser session)
        return None
    return token if isinstance(token, str) and _TOKEN_RE.fullmatch(token) else None


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _set_cookie(value, max_age):
    """Streamlit cannot set a cookie from Python: a zero-height script does it. The value is a token_urlsafe string
    or empty, never customer or model text. Not HttpOnly (a script sets it), so only the token's hash is stored."""
    import streamlit.components.v1 as components
    components.html(
        "<script>var p = window.parent;"
        f"p.document.cookie = '{SESSION_COOKIE}={value}; Path=/; Max-Age={max_age}; SameSite=Strict'"
        " + (p.location.protocol === 'https:' ? '; Secure' : '');</script>", height=0)


def _flush_cookie():
    """Send what sign-in or sign-out queued for the browser (callbacks and reruns cannot draw anything themselves)."""
    token = st.session_state.pop("staff_cookie_set", None)
    if token:
        _set_cookie(token, _COOKIE_MAX_AGE_S)
    if st.session_state.pop("staff_cookie_clear", None):
        _set_cookie("", 0)


def _resume_from_cookie():
    """After a browser refresh nobody is in session_state: ask the data API who the cookie's token belongs to. The
    answer is trusted only while the person is still on an allowlist; any failure shows the login form."""
    token = _cookie_token()
    if not token:
        return None
    digest = _token_hash(token)
    try:
        email = db.resume_staff_session(digest, config.STAFF_IDLE_MINUTES)
    except Exception as exc:  # fail closed: the person simply signs in again
        logging.warning("staff session resume failed: %s", type(exc).__name__)
        return None
    if not email or _role(email) is None:
        return None
    st.session_state.staff_token_hash = digest
    return email


def _remember(email, role):
    """Store this sign-in's token hash and queue the cookie for the browser. Never blocks the sign-in."""
    token = secrets.token_urlsafe(32)
    digest = _token_hash(token)
    bound = store.client.bind_staff(email, _api_role(email, role))
    try:
        db.create_staff_session(email, digest)
    except Exception as exc:
        logging.warning("staff session could not be stored: %s", type(exc).__name__)
        return
    finally:
        store.client.reset_staff(bound)
    st.session_state.staff_token_hash = digest
    st.session_state.staff_cookie_set = token


def _touch():
    """Keep an active person's server-side last-seen current, at most once a minute (the idle clock lives there)."""
    digest, now = st.session_state.get("staff_token_hash"), time.time()
    if not digest or now - st.session_state.get("staff_touched", 0) < _TOUCH_EVERY_S:
        return
    st.session_state.staff_touched = now
    try:
        db.resume_staff_session(digest, config.STAFF_IDLE_MINUTES)
    except Exception as exc:
        logging.warning("staff session touch failed: %s", type(exc).__name__)


def _sign_out():
    if config.STAFF_AUTH == "password":
        user, digest = st.session_state.get("staff_user"), st.session_state.get("staff_token_hash")
        if user and digest:  # a callback runs before require_staff binds anyone: bind this one call
            bound = store.client.bind_staff(user, _api_role(user, _role(user) or "viewer"))
            try:
                db.end_staff_session(user, digest)
            except Exception as exc:
                logging.warning("staff session end failed: %s", type(exc).__name__)
            finally:
                store.client.reset_staff(bound)
        for key in ("staff_user", "staff_seen", "staff_role", "staff_token_hash", "staff_touched"):
            st.session_state.pop(key, None)
        st.session_state.staff_cookie_clear = True
    else:
        st.logout()


def _login_form():
    _, middle, _ = st.columns([1, 2, 1])
    with middle, st.form("staff_login"):
        st.markdown("**Staff sign-in**")
        email = st.text_input("Username", placeholder="your work email", autocomplete="username")
        password = st.text_input("Password", type="password", autocomplete="current-password")
        if not st.form_submit_button("Sign in", type="primary", width="stretch"):
            st.stop()
    return email.strip().lower(), password


def _password_gate():
    """STAFF_AUTH=password: username (staff email) + that person's own password. Role from the allowlists."""
    if not config.STAFF_PASSWORD_HASHES:
        st.info("Password sign-in is on, but no staff passwords are set. Run `python ops.py hash-password` and add "
                "the line it prints to STAFF_PASSWORD_HASHES in .env, then restart the app.")
        st.stop()
    user, seen, now = st.session_state.get("staff_user"), st.session_state.get("staff_seen"), time.time()
    if not user:  # a browser refresh starts a new session: pick the person up again from the cookie
        resumed = _resume_from_cookie()
        if resumed:
            st.session_state.staff_user = user = resumed
            seen = st.session_state.staff_seen = now
            st.session_state.staff_touched = now
    if user and seen and now - seen > config.STAFF_IDLE_MINUTES * 60:
        _sign_out()
        _flush_cookie()
        st.warning("Signed out after inactivity. Sign in again to continue.")
    elif user:
        role = _role(user)
        if role is None:  # removed from the allowlists since signing in
            _sign_out()
            _flush_cookie()
            st.error("This account no longer has access to the staff pages.")
            st.stop()
        st.session_state.staff_seen = now
        _touch()
        _flush_cookie()
        return role
    _flush_cookie()
    email, password = _login_form()
    if not email or not password:
        st.error("Enter both your username (work email) and your password.")
        st.stop()
    if not db.take_token(f"login:{email}", LOGIN_ATTEMPTS, LOGIN_ATTEMPTS / LOGIN_WINDOW_S):
        st.error("Too many sign-in attempts for this username. Wait 15 minutes, then try again.")
        st.stop()
    role = _role(email)
    if check_password(email, password) and role:
        api_staff_token = store.client.bind_staff(email, _api_role(email, role))
        try:
            db.reset_bucket(f"login:{email}")  # only failures count against the limit; a success clears them
        finally:
            store.client.reset_staff(api_staff_token)
        st.session_state.staff_user, st.session_state.staff_seen = email, now
        _remember(email, role)
        st.rerun()
    st.error("Wrong username or password, or this account has no staff access. Check both and try again.")
    st.stop()


_BROWSERS = [("Edge", r"Edg/"), ("Opera", r"OPR/"), ("Samsung Internet", r"SamsungBrowser/"),
             ("Chrome", r"(?:Chrome|CriOS)/"), ("Firefox", r"(?:Firefox|FxiOS)/"), ("Safari", r"Safari/")]
_SYSTEMS = [("iOS", r"iPhone|iPad"), ("Android", r"Android"), ("Windows", r"Windows"), ("macOS", r"Mac OS X"),
            ("Linux", r"Linux")]


HIDDEN = "hidden (editors only)"


def sees_contact():
    """A07 (decided 2026-12-08): customers' real phone, plate and name, and visitor IPs, are for editors only.
    Viewers are read-only and get HIDDEN in their place."""
    return st.session_state.get("staff_role") == "editor"


def contact(value, redacted=False):
    """A customer's real detail for display: the value for editors, HIDDEN for anyone else, empty stays empty."""
    return HIDDEN if redacted or (value and not sees_contact()) else value or ""


def ticket_text(ticket, field):
    """A ticket's redacted text (summary, reason) with its tokens swapped for the customer's real values, for editors
    only. Everyone else (and any ticket without a map) sees the stored text as is. The map is json: bad data = no swap."""
    text = ticket.get(field) or ""
    if not sees_contact() or not ticket.get("token_map"):
        return text
    try:
        return unmask(text, json.loads(ticket["token_map"]))
    except ValueError:
        return text


def privacy_due(received):
    """The date one month after a privacy request was received ('YYYY-MM-DD HH:MM:SS' in, 'YYYY-MM-DD' out), the day
    clamped to the month's length (31 Jan -> 28/29 Feb): the GDPR reply deadline staff track (evaluation #11)."""
    day = datetime.date.fromisoformat(str(received)[:10])
    year, month = divmod(day.year * 12 + day.month, 12)
    month += 1
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1])).isoformat()


def browser(user_agent):
    """'Chrome on Windows' from a User-Agent header; first match wins (Edge and Opera also say Chrome)."""
    if not user_agent:
        return "—"
    name = next((n for n, pattern in _BROWSERS if re.search(pattern, user_agent)), None)
    system = next((n for n, pattern in _SYSTEMS if re.search(pattern, user_agent)), None)
    if not name:
        return user_agent[:40]
    return f"{name} on {system}" if system else name


def reply_details(model, created_at, client_ip, user_agent, tokens, cost_usd, estimated, reason):
    """Caption for one reply on the staff pages: model, time, visitor IP and browser, tokens, cost, and why."""
    parts = [model or "unknown model", f"{created_at} UTC",
             f"IP {contact(client_ip, redacted=not sees_contact()) or '—'}",
             "hidden (editors only)" if not sees_contact() else browser(user_agent)]
    if tokens:
        parts.append(f"{tokens:,} tokens{' (estimated)' if estimated else ''} · ${cost_usd:.4f}")
    st.caption(" · ".join(parts), help=(user_agent or None) if sees_contact() else None)
    if reason:
        st.caption(f"**Why this model:** {reason}")


def staff_nav():
    """Who is signed in, and links between the staff pages (the customer chat hides page navigation)."""
    who, role = staff_email(), st.session_state.get("staff_role")
    if who:
        if is_admin():
            label = "administrator"
        elif is_translation_admin() and role == "translator":
            label = "translation admin"
        else:
            label = role
        info, action = st.columns([6, 1], vertical_alignment="center")
        info.caption(f":material/account_circle: Signed in as `{who}` · {label}")
        action.button("Sign out", on_click=_sign_out, width="stretch")
    links = [
        ("pages/inbox.py", "Inbox", ":material/support_agent:"),
        ("pages/admin.py", "Admin", ":material/admin_panel_settings:"),
        ("pages/audit.py", "Usage & audit", ":material/query_stats:"),
        ("pages/export.py", "Export", ":material/download:"),
        ("pages/feedback.py", "Feedback", ":material/thumbs_up_down:"),
        ("pages/review.py", "Weekly review", ":material/fact_check:"),
        ("pages/lessons.py", "Lessons", ":material/school:"),
        ("pages/translations.py", "Translations", ":material/translate:"),
    ]
    if is_rbac_admin():
        links.append(("pages/access.py", "Access", ":material/key:"))
    if role == "translator":  # the only page a translator may open
        links = links[-1:]
    for col, (page, label, icon) in zip(st.columns(len(links)), links):
        try:
            col.page_link(page, label=label, icon=icon)
        except StreamlitAPIException:  # page opened as its own entrypoint (AppTest): links need app.py as root
            return
    st.divider()


def _block_text(block, user=False):
    if block.get("type") == "text":  # the F6 note is cut from customer turns only, never from a reply
        return strip_language_note(block["text"]) if user else block["text"]
    if block.get("type") == "tool_use":
        return f"🔧 **{block['name']}** `{json.dumps(block['input'], ensure_ascii=False)}`"
    if block.get("type") == "tool_result":
        return f"↩️ tool result `{block.get('content', '')}`"
    if block.get("type") == "image":
        return "🖼️ [image]"
    return ""  # thinking blocks: not shown


def product_label(product):
    """How staff pages name a chat's product: its id, "not sure (shared content)", or "" when scoping was off."""
    if product is None:
        return ""
    return "not sure (shared content only)" if product == products.UNSURE else product


def transcript(conversation, continuations=True):
    """A stored conversation for staff (audit and weekly review). Display only: stored text is never changed.
    None = the chat is gone (removed while a page was open or refreshing, e.g. by the retention purge).
    `continuations=False` skips the "continued in chat" links (a route of the inbox permission)."""
    if conversation is None:
        st.info("This chat is no longer available: it may have been deleted or purged. Click Refresh.")
        return
    scope = product_label(conversation.get("product"))
    if scope:  # product-scoped chat: which knowledge it had (not personal data; every staff role sees it)
        st.caption(f"Product: {scope}")
    links = [f"Continued from chat #{conversation['continued_from']}"] if conversation.get("continued_from") else []
    later = db.conversation_continuations(conversation["id"]) if continuations else []
    links += [f"Continued in chat #{c['id']} ({product_label(c['product']) or 'all content'})" for c in later]
    if links:  # a "Continue with <product>" switch starts a new chat; staff can follow the customer in both directions
        st.caption(" · ".join(links))
    for m in db.message_timeline(conversation["id"]):
        content = m["content"]
        user = m["role"] == "user"
        text = ((strip_language_note(content) if user else content) if isinstance(content, str)
                else "\n\n".join(filter(None, (_block_text(b, user) for b in content))))
        if not text and not m["tokens"]:
            continue
        with st.container(border=True):
            if m["tokens"] or m["reason"]:  # the message a turn's usage is logged against
                reply_details(m["model"], m["created_at"], conversation["client_ip"], conversation["user_agent"],
                              m["tokens"], m["cost_usd"], m["estimated"], m["reason"])
            else:
                who = f"staff reply by {m['staff_actor']}" if m.get("staff_actor") else m["role"]  # C02
                st.caption(" · ".join([m["created_at"] + " UTC", who] + ([m["model"]] if m["model"] else [])))
            if m["hidden"]:
                st.caption("Screened: not sent to the model.")
            st.markdown(safe_markdown(text))
            images = [] if isinstance(content, str) else [b for b in content if b.get("type") == "image"]
            # C08: unredacted customer image, opened on purpose only. st.image shows pixels, never HTML.
            if images and st.toggle("Show image", key=f"show_image_{m['id']}"):
                st.image(base64.b64decode(images[0]["source"]["data"]))
