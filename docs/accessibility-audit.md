# Accessibility audit: MatiX chat page and website widget (WCAG 2.1 AA)

Date: 2026-12-07. Gap C05.

## Scope and method

What was checked:
- `app.py`: the chat page, including widget mode (`?widget=1`).
- `static/eva-widget.js`: the launcher, the greeting bubble (teaser) and the panel that holds the chat iframe.
- `.streamlit/config.toml`: the theme colours.

How it was checked:
- Reading the code, and computing contrast ratios with the WCAG relative-luminance formula.
- No browser, screen reader or automated scanner was used. The last section lists what that leaves open.

The company is in scope of the European Accessibility Act (in force since 28 Jun 2025). EN 301 549 adopts WCAG
2.1 AA, so every AA failure below is a legal obligation, not just good practice.

Severity:
- **High**: a screen-reader or keyboard user loses information or cannot complete a task.
- **Medium**: an AA criterion fails, but a workaround exists.
- **Low**: a minor failure or a best-practice gap.

## Fix status (2026-12-07)

A1 to A8 are fixed (approved). A9 to A14 are open.

| ID | Fixed how | Checked how |
|---|---|---|
| A1 | `app._page_a11y` keeps a hidden `role="status"` region (`#eva-live`) in the page body. The run after a reply sets it to `t["replied"]`. | AppTest checks the script holds only the fixed i18n text, and only once. In a browser, the region exists. **Not yet heard with a screen reader**: no reply was generated in the browser check. |
| A2 | The delete button has the label `t["delete"]`, hidden visually with CSS. The icon is `aria-hidden` (Streamlit). | AppTest checks the label. In a browser, the CSS selector shape matches a keyed button. |
| A3 | `_page_a11y` sets `document.documentElement.lang` from the toggle. | In a browser: `lang="el"`. |
| A4 | Input, text area and chat-input borders are `#8A8A8A`, turning `#D7141C` on focus. Card borders are unchanged. | In a browser: computed colours on all six fields, focus included. |
| A5 | Launcher and greeting: a `#1E293B` ring with a white halo. Header buttons: a ring in the header text colour. | In a browser: computed outline on the focused greeting. |
| A6 | `contrastWithWhite()` switches the text to `#0F172A` when white would be below 4.5:1 on `data-color`. | The function gives the same ratios as the WCAG formula (#2563EB 5.17, #FACC15 1.53). In a browser, the default colour keeps white text. |
| A7 | The greeting is a `<button class="msg">` with the dismiss button beside it. `role="status"` is gone. A hidden greeting is `visibility:hidden`, so it leaves the Tab order. | Static test. In a browser: the element is a button, and visibility is hidden when not shown. |
| A8 | `form_phone` reads "Τηλέφωνο (υποχρεωτικό)" / "Phone (required)". | Static test. In a browser: the label shows. |

## Findings

| ID | WCAG criterion | Where | Evidence | Severity | Proposed fix |
|---|---|---|---|---|---|
| A1 | 4.1.3 Status Messages | `app.py` `_stream_into`, spinner `t["typing"]` | Nothing tells a screen reader that MatiX is typing or that a reply arrived: there is no `aria-live` region, and Streamlit's chat messages add none. | High | After a reply finishes, put a visually hidden `role="status"` element with a short fixed line from i18n.py ("MatiX replied" / "Το MatiX απάντησε"). It holds only that fixed text, so model text never goes through unsafe HTML. Confirm with a screen reader first that Streamlit doesn't announce replies already. |
| A2 | 4.1.2 Name, Role, Value | `app.py` sidebar delete button (`st.button("", icon=":material/delete:", help=...)`) | The button has an empty label. The `help` tooltip is not an accessible name, so a screen reader says only "button". | High | Give it a text label from i18n.py. If the visual icon-only look must stay, hide the label visually with CSS but keep it for screen readers. |
| A3 | 3.1.1 Language of Page | whole app | Streamlit always serves `<html lang="en">`, but Greek is the default UI language. Screen readers will then read Greek text with English pronunciation rules. | High | Set `document.documentElement.lang` to `ss.lang` on each run from a zero-height `st.components.v1.html` script (it runs same-origin). Confirm in a browser. |
| A4 | 1.4.11 Non-text Contrast | `config.toml` `borderColor = "#E8E6E6"` | Input borders are 1.24:1 on white (3:1 needed), so text fields in the support form are hard to see. | Medium | Change `borderColor` to `#8A8A8A` (3.45:1). Or, to keep the light card borders, apply the darker colour to inputs only with CSS. |
| A5 | 1.4.11 / 2.4.7 Focus Visible | `eva-widget.js` focus style (`outline:3px solid #93C5FD`) | The focus ring is 1.8:1 against a white host page and 2.87:1 against the default blue header. | Medium | Launcher and teaser: a dark ring (`#1E293B`). Header buttons: a white ring (5.17:1 on the default blue). |
| A6 | 1.4.3 Contrast (Minimum) | `eva-widget.js` `data-color` | The header and launcher show white text and icons on a colour the site owner picks, with no check. The default `#2563EB` passes at 5.17:1, but a light brand colour (e.g. yellow) fails. | Medium | In JS, compute the colour's luminance and switch to dark text and icons when white falls below 4.5:1. Note this in the option list at the top of the script. |
| A7 | 4.1.2 Name, Role, Value | `eva-widget.js` teaser | The teaser opens the chat like a button, but it is a `div` with `role="status" tabindex="0"`. Its `aria-label` ("Chat with MatiX") replaces the greeting text, and the dismiss `<button>` sits inside it. | Medium | Make the greeting a real `<button>` that opens the chat, with the dismiss button beside it rather than inside it. Drop `role="status"`. |
| A8 | 3.3.2 Labels or Instructions | `app.py` support form, phone field | The phone number is required (`_valid_phone` rejects the form without it), but the label does not say so. Users find out only after the error. | Medium | Add "(required)" / "(υποχρεωτικό)" to the `form_phone` label in i18n.py. |
| A9 | 1.4.3 Contrast (Minimum) | `eva-widget.js` header status line (`.who span`, 12.5px, `opacity:.9`) | White text at 90% opacity on `#2563EB` gives 4.49:1, just under 4.5:1. | Low | Remove the opacity. |
| A10 | 3.1.2 Language of Parts | `app.py` language picker | The picker's screen-reader label is the English word "Language", even in the Greek UI. | Low | Take the label from i18n.py. |
| A11 | 4.1.3 Status Messages | `eva-widget.js` loading spinner (`<div class="loading"><i></i></div>`) | The spinner is an empty element, so screen readers get nothing while the chat loads. | Low | Add `role="status"` and visually hidden "Loading…" / "Φόρτωση…" text from `TEXT`. |
| A12 | 2.1.1 Keyboard (usability) | `eva-widget.js` Escape handler | Escape closes the panel only when focus is on the host page. Key presses inside the cross-origin iframe never reach it, so a keyboard user in the chat must Tab out to the Close button. This is not a trap (Tab still leaves the iframe), so it is not a failure. | Low | Document it. A fix (the app sending Escape to the parent page with postMessage) is not worth it now. |
| A13 | 1.3.1 / 2.4.6 Headings | `app.py` widget mode | Widget mode hides the page title, so there is no h1. The first heading is the welcome card's h2. | Low | Make the welcome heading an h1 in widget mode, or leave it as is. |
| A14 | Reduced motion (best practice; 2.3.3 is AAA) | `app.py` CSS `prefers-reduced-motion` rule | It turns off transitions only, so Streamlit's spinner animations keep running. | Low | Add `animation: none !important` to the same rule. |

## What passes

Contrast (ratios computed):

| Text or element | Ratio | Needed |
|---|---|---|
| Body text `#242323` on white | above 15:1 | 4.5:1 |
| AI notice `#00476B` on `#E6F4FB` | 8.85:1 | 4.5:1 |
| Secondary button text `#D7141C` on white | 5.24:1 | 4.5:1 |
| The same button on hover (`#FDECEC`) | 4.59:1 | 4.5:1 |
| White on the primary red `#D7141C` | 5.24:1 | 4.5:1 |
| Subtitle and hint `#727272` on white | 4.81:1 | 4.5:1 |
| Widget footer `#64748B` on white | 4.76:1 | 4.5:1 |
| White header text on the default widget colour `#2563EB` | 5.17:1 | 4.5:1 |
| App focus ring `#0088CB` on white | 3.9:1 | 3:1 |
| Secondary button outline `#ED1C24` on white | 4.38:1 | 3:1 |

Chat page:
- Buttons have a visible keyboard focus ring.
- "Talk to a person" is a native button that stays on screen and works from the keyboard.
- Streamlit's avatar labels say who sent each message.
- The page title is set ("MatiX · Telematix").
- The UI shows one language at a time.

Widget:
- The iframe has a `title`.
- The launcher sets `aria-expanded` and changes its label when the panel opens or closes.
- Focus moves into the chat on open and back to the launcher on close.
- The closed panel is `aria-hidden` and `visibility:hidden`, so it is not in the Tab order.
- `prefers-reduced-motion` turns off transitions and animations.
- On screens 520px wide or narrower the panel is full screen, so it reflows at 320 CSS px (1.4.10).
- The greeting bubble does not time out (2.2.1).

## Not checked, and how to check it

| What | How to check |
|---|---|
| Whether streamed replies, the "typing" spinner and error boxes (`st.error`) are announced (A1) | Install NVDA (free, Windows), or use VoiceOver (Cmd+F5 on macOS). Open the app, send a message and listen. Trigger the phone error in the support form too. |
| Accessible names of the chat input, the thumbs feedback and the language picker (Streamlit internals) | In Chrome DevTools, open Elements > Accessibility and inspect each control's "Name". Or listen with NVDA. |
| Focus order and keyboard traps, on the page and in the widget | Open `static/demo.html` (served at `/app/static/demo.html`). Use only Tab, Shift+Tab, Enter, Space and Escape: open the widget, chat, close it, and check that focus never gets stuck and follows the visual order. |
| Zoom and reflow (1.4.4, 1.4.10) | Set the browser window to 1280px wide. Zoom to 200%, then 400%. Check that nothing is cut off and that you never need to scroll sideways. |
| Text spacing (1.4.12) | Run a text-spacing bookmarklet (e.g. Steve Faulkner's) and check that no text is clipped. The widget status line truncates with an ellipsis by design. Check that it stays readable. |
| Contrast of Streamlit's own placeholder, disabled and tooltip styles | Run axe DevTools or Lighthouse > Accessibility (browser extensions, nothing added to the project). Use a colour picker on anything it flags. |
| An automated scan overall | Run axe DevTools on the chat page, in widget mode, and on `demo.html` with the panel open. |

## Accessibility statement

Deferred: it should describe the state after the approved fixes are in. EAA in-scope services are expected to
publish one.
