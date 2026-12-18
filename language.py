"""Which language a customer message is in, decided in code (no model call; free and the same answer every time).

detect(text) -> "el", "en" or None. Greek script and Greeklish are Greek; typo-ridden English is English. None = no clear
signal (a very short reply, numbers, a plate, a request id, a url, a product name, gibberish): the caller keeps the
previous language. requested(text) -> "el" / "en" / None: the customer asked for a language in words ("answer in Greek").

shortcut: two small word lists decide Latin-script text; upgrade to the Haiku screen's answer if real chats show misses.
Only Greek and English are detected; any other language is chosen with the toggle."""
import re

from guardrails import _norm

_WORD = re.compile(r"[^\W\d_]+")
_NOISE = re.compile(r"https?://\S+|www\.\S+|\S+@\S+")
# Function words that are English and not Greeklish. Left out on purpose: i, to, me, an, a, o (also Greeklish), and
# domain nouns such as gps or tracker (customers use them in either language).
_EN = frozenset("""the is are was were be been am do does did don doesn isn didn can could would should will my we you
your it its this that these those in on at for of with from and or but not have has had how what when where why who which
please thanks thank hello need want help about there here if just very also still again our they he she his her us
""".split())
# Greeklish function words and common support words that are not English.
_GL = frozenset("""mou sou tou tis den ine einai ime eimai ti pws pou gia kai na ena mia exw exo echo thelo thelw theloume
kalimera kalispera kalinixta geia yia efharisto efxaristo parakalo boreite borite borw borei mporeite mporo mporw
boroume douleuei doulevei doulevi mas xreiazomai xriazomai problima provlima afto apo se kanw kano ola tipota pote
giati oxi nai tha ta ton tin ths sto sta stin ston opote akoma akomi kati poso katalaba katalava ekane kala kalo
""".split())
_REQUEST_EN = re.compile(
    r"\b(?:answer|reply|respond|write|speak|talk|continue|switch|chat)\b[^.?!\n]{0,25}?\b(?:in|to|using)\s+(greek|english)\b"
    r"|\b(?:speak|talk)\s+(greek|english)\b|\b(greek|english)\s+please\b|\bplease\s+(?:in\s+)?(greek|english)\b")
_REQUEST_EL = re.compile(
    r"(?:απαντ\w*|μιλ\w*|γραψ\w*|γραφ\w*|συνεχισ\w*)\s+(?:μου\s+)?(?:(?:στα|σε)\s+)?(ελληνικα|αγγλικα)"
    r"|(?:στα|σε)\s+(ελληνικα|αγγλικα)\s+παρακαλω")
_NAMES = {"greek": "el", "english": "en", "ελληνικα": "el", "αγγλικα": "en"}


def _words(text):
    """(greek words, latin words): letters only. Tokens with a digit (plates, ids, G4S) and ALL-CAPS acronyms are skipped."""
    greek, latin = [], []
    for token in _NOISE.sub(" ", text).split():
        if any(ch.isdigit() for ch in token):
            continue
        for word in _WORD.findall(token):
            if any("Ͱ" <= ch <= "Ͽ" or "ἀ" <= ch <= "῿" for ch in word):
                greek.append(word)
            elif not (len(word) > 1 and word.isupper()):
                latin.append(word)
    return greek, latin


def detect(text):
    greek, latin = _words(text or "")
    if len(greek) > len(latin):  # the sentence's main language, whatever terms are embedded in it
        return "el" if len(greek) >= 2 else None
    english = sum(w.lower() in _EN for w in latin)
    greeklish = sum(w.lower() in _GL for w in latin) + len(greek)
    best, other = max(english, greeklish), min(english, greeklish)
    if best == other:
        return None
    if best >= 2 or (best >= 1 and other == 0 and len(greek) + len(latin) >= 3):
        return "en" if english > greeklish else "el"
    return None


def requested(text):
    """The language the customer asked for in words ("answer in Greek please", "απάντησε στα ελληνικά"), else None."""
    for pattern, source in ((_REQUEST_EN, (text or "").lower()), (_REQUEST_EL, _norm(text or ""))):
        match = pattern.search(source)
        if match:
            return _NAMES[next(g for g in match.groups() if g)]
    return None
