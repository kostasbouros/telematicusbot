"""Staff page: translate the customer screen. English is the base text; a line reaches customers only when approved.

Translators save lines (pending) and send them for review; translation admins approve, edit the English text, add
languages and run the Google pre-translation. Rights are checked in i18n.py, not here.
"""

import streamlit as st

import config
import store as db
import i18n
import machine_translate
import staff_grid
from staff import friendly_error, is_translation_admin, require_staff, staff_email, staff_nav

STATUS_LABELS = {"missing": "missing", "pending": "pending", "under_review": "under review", "approved": "approved"}

st.title("Translations")
require_staff(read="translations:read")  # the routes behind this page need it: without it the page used to crash
staff_nav()
ME = staff_email()
ADMIN = is_translation_admin()
TRANSLATOR = i18n.can_translate(ME)
if not TRANSLATOR:
    st.info("Read only: translating needs the translations:write permission (or your email in STAFF_TRANSLATORS).")
if notice := st.session_state.pop("translations_notice", None):
    (st.success if notice[0] == "ok" else st.error)(notice[1])


def _act(action, *args, done=None):
    """Run an i18n action; its refusal or a success line is shown after the rerun."""
    try:
        result = action(*args)
        st.session_state.translations_notice = ("ok", done(result) if callable(done) else done or "Saved.")
    except (PermissionError, ValueError, OSError, db.DBError) as exc:
        st.session_state.translations_notice = ("error", friendly_error(exc))
    st.rerun()


languages = db.ui_languages()
names = {lang["code"]: f'{lang["label"]} ({lang["code"]}){"" if lang["enabled"] else " · off"}' for lang in languages}
codes = [c for c in names if c != "en"] + ["en"]  # English last: it is the base text, edited rarely
lang = st.selectbox("Language", codes, format_func=names.get)

rows = db.ui_translation_rows(lang)
left, mid, right = st.columns([2, 1, 2], vertical_alignment="bottom")
statuses = left.multiselect("Status", list(STATUS_LABELS), format_func=STATUS_LABELS.get,
                            placeholder="All statuses")
outdated_only = mid.checkbox("Outdated only", help="English changed after this translation was approved.")
search = right.text_input("Search key or text").strip().lower()
shown = [r for r in rows if (not statuses or r["status"] in statuses) and (r["outdated"] or not outdated_only)
         and (not search or search in " ".join(filter(None, [r["key"], r["english"], r["latest"], r["live"]])).lower())]

counts = {s: sum(r["status"] == s for r in rows) for s in STATUS_LABELS}
st.caption(" · ".join(f"{n} {STATUS_LABELS[s]}" for s, n in counts.items())
           + f" · {sum(r['outdated'] for r in rows)} outdated. Customers see approved lines only; the rest show in English.")
key = staff_grid.pick("translations.lines", [{"Key": r["key"], "English": r["english"], "Placeholders": " ".join(sorted("{" + p + "}" for p in
              i18n.placeholders(r["english"]))), "Status": STATUS_LABELS[r["status"]], "Outdated": r["outdated"],
               "Newest version": r["latest"], "Live text": r["live"], "By": r["actor"]} for r in shown],
                      [r["key"] for r in shown], first=True)

# --- one line ------------------------------------------------------------------------------------------------------
st.subheader("Edit a line")
if not shown:
    st.caption("No line matches the filters.")
else:
    st.markdown(f"`{key}`")
    row = next(r for r in shown if r["key"] == key)
    st.markdown("**English**")
    st.text(row["english"])
    if row["note"]:
        st.caption(row["note"])
    if lang != "en":
        st.markdown("**Live text** (what customers see)")
        st.text(row["live"] or "— none: customers see the English text —")
    st.caption(f'Newest version: {STATUS_LABELS[row["status"]]}' + (f' · by {row["actor"]}' if row["actor"] else ""))
    can_edit = TRANSLATOR and (lang != "en" or ADMIN)
    with st.form(f"edit_{lang}_{key}"):
        text = st.text_area("New version", value=row["latest"] or "", height=120, disabled=not can_edit,
                            help="Keep every {placeholder} exactly as in English.")
        if st.form_submit_button("Save as pending", type="primary", disabled=not can_edit):
            _act(i18n.save, key, lang, text, ME, done="Saved as pending. Send it for review when it is ready.")
    latest, status = row["latest_id"], row["status"]
    b1, b2, b3 = st.columns(3)
    if b1.button("Send for review", disabled=not (TRANSLATOR and status == "pending"), width="stretch"):
        _act(i18n.set_status, latest, "under_review", ME, done="Sent for review.")
    if b2.button("Approve", type="primary", disabled=not (ADMIN and status in ("pending", "under_review")),
                 width="stretch", help="Customers see it from their next click."):
        _act(i18n.set_status, latest, "approved", ME, done="Approved: customers now see this line.")
    if b3.button("Send back to pending", disabled=not (ADMIN and status == "under_review"), width="stretch"):
        _act(i18n.set_status, latest, "pending", ME, done="Sent back to pending.")

# --- machine pre-translation (admins) ------------------------------------------------------------------------------
if ADMIN and lang != "en" and config.GOOGLE_TRANSLATE_API_KEY:  # no key hides it
    st.subheader("Pre-translate with Google")
    todo = [r["key"] for r in shown if r["status"] == "missing" or (r["outdated"] and r["status"] == "approved")]
    st.caption(f"{len(todo)} missing or outdated lines in the current filter. Machine output is saved as "
               "under review, never approved; lines someone is already working on are skipped. Only the English screen "
               "texts are sent to Google Cloud Translation.")
    if not machine_translate.supported(lang):
        st.warning(f"Google Translate does not list “{lang}”, or cannot be reached (check the API key).")
    if st.button(f"Pre-translate {len(todo)} lines", disabled=not todo):
        _act(i18n.pretranslate, lang, todo, ME,
             done=lambda r: f"{r[0]} lines saved as under review." + (
                 f" Left for a person (placeholders changed or empty): {', '.join(r[1])}." if r[1] else ""))

# --- languages (admins) --------------------------------------------------------------------------------------------
with st.expander("Languages", icon=":material/language:", expanded=False):
    language_rows = [{"Code": g["code"], "Name": g["label"], "English name (MatiX replies in it)": g["name_en"],
                      "Customers can pick it": bool(g["enabled"])} for g in languages]
    if ADMIN:
        pick = staff_grid.pick("translations.languages", language_rows, [g["code"] for g in languages])
    else:
        staff_grid.grid("translations.languages", language_rows)
    if ADMIN:
        with st.form("add_language", clear_on_submit=True):
            c1, c2, c3 = st.columns(3)
            code = c1.text_input("Code", max_chars=3, placeholder="de")
            label = c2.text_input("Own name", max_chars=30, placeholder="Deutsch")
            name_en = c3.text_input("English name", max_chars=30, placeholder="German")
            if st.form_submit_button("Add language (off)"):
                _act(i18n.add_language, code, label, name_en, ME,
                     done="Added, switched off. Translate it, then click its row to switch it on.")
        if pick in ("el", "en"):
            st.caption("Greek and English are always on.")
        elif pick:
            st.text(names[pick])
            enabled = next(g["enabled"] for g in languages if g["code"] == pick)
            if enabled:
                if st.button("Switch off"):
                    _act(i18n.set_language_enabled, pick, False, ME, done="Switched off: customers no longer see it.")
            else:
                ack = st.checkbox("I have added this language's words to the “Safety keywords” content item, and I "
                                  "know no golden-set evals cover it. MatiX will reply in this language.")
                if st.button("Switch on", type="primary", disabled=not ack):
                    _act(i18n.set_language_enabled, pick, True, ME, done="Switched on: customers can pick it now.")
