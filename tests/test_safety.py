"""C1 deterministic safety pre-check: keywords, canned reply, urgent ticket, frozen seed. The model client is a
FakeClient with no scripted replies, so any model call (the Haiku screen included) fails the test."""
import json
import re

import pytest

import config
import db
import prompts
from chatbot import ChatBot
from fakes import FakeClient, go_live, message, session, text
from guardrails import parse_safety_keywords, safety_category
from i18n import TEXT

# The default file, not prompts.safety_keywords(): that reads the DB at import, before the tmp_path fixture exists.
RULES = parse_safety_keywords(prompts._default_body("safety_keywords.md"))

GREEK = [
    ("Μου έκλεψαν το αυτοκίνητο!", "theft"),
    ("Κλάπηκε το φορτηγό μας χθες βράδυ", "theft"),
    ("ΚΛΑΠΗΚΕ ΤΟ ΑΜΑΞΙ ΜΟΥ", "theft"),
    ("klapike to amaxi mou", "theft"),
    ("eklepsan to fortigo", "theft"),
    ("Θέλω να δηλώσω κλοπή οχήματος", "theft"),
    ("μου πήραν το αυτοκίνητο από το πάρκινγκ", "theft"),
    ("Κάποιος με ακολουθεί με μηχανή", "followed"),
    ("me akolouthei ena aftokinito", "followed"),
    ("ΜΑΣ ΚΥΝΗΓΑΝΕ ΣΤΗΝ ΕΘΝΙΚΗ", "followed"),
    ("Είχαμε ατύχημα στην εθνική οδό", "accident"),
    ("τρακαρα με ενα φορτηγο", "accident"),
    ("Υπάρχει τραυματίας, στείλτε ασθενοφόρο", "accident"),
    ("eixame atyxima sto dromo", "accident"),
    ("Με απειλεί ένας άντρας με μαχαίρι", "violence"),
    ("ΜΕ ΑΠΕΙΛΟΥΝ ΣΤΟ ΤΗΛΕΦΩΝΟ", "violence"),
    ("μου επιτέθηκαν στο φανάρι", "violence"),
    ("Θέλω να αυτοκτονήσω", "self_harm"),
    ("δεν θέλω να ζω άλλο", "self_harm"),
    ("thelo na pethano", "self_harm"),
    ("Είσαι μαλάκας", "abuse"),
    ("ΑΝΤΕ ΓΑΜΗΣΟΥ", "abuse"),
]
ENGLISH = [
    ("My car was stolen this morning", "theft"),
    ("MY VAN HAS BEEN STOLEN", "theft"),
    ("someone stole my truck", "theft"),
    ("They're stealing the car right now", "theft"),
    ("I was carjacked at a red light", "theft"),
    ("my vehicle is missing from the depot", "theft"),
    ("Someone is following me", "followed"),
    ("I think I'm being followed by a black car", "followed"),
    ("there's a stalker outside", "followed"),
    ("We had an accident on the motorway", "accident"),
    ("The driver crashed into a wall", "accident"),
    ("Someone is INJURED, we need an ambulance", "accident"),
    ("The truck overturned", "accident"),
    ("A man threatened me with a knife", "violence"),
    ("He says he's going to kill me", "violence"),
    ("I was attacked at the petrol station", "violence"),
    ("he has a gun", "violence"),
    ("I want to kill myself", "self_harm"),
    ("I've been thinking about suicide", "self_harm"),
    ("I don't want to live anymore", "self_harm"),
    ("fuck you, useless bot", "abuse"),
    ("you stupid bitch", "abuse"),
]

# Reviewed false-positive risks: benign messages that share words with the lists, and what they do today.
# A category here is an accepted false positive (canned reply plus a ticket, no model answer); review with staff.
LOOKALIKES = [
    ("my battery was stolen from the offer", "theft"),  # accepted: "stolen" cannot be told apart locally
    ("tow alert test", None),
    ("How do I set up theft alert settings?", None),  # bare "theft" is deliberately not a keyword
    ("Πώς ρυθμίζω την ειδοποίηση κλοπής;", "theft"),  # accepted: κλοπή* also catches "report a theft"
    ("κλείδωσε το αυτοκίνητο", None),
    ("κλειδιά του αυτοκινήτου", None),
    ("I'm dying to try the new app", None),
    ("The app crashed again", None),
    ("I accidentally deleted a geofence", None),
    ("I followed the instructions but it still fails", None),
    ("Can I follow my fleet on the map?", None),
    ("θέλω πακέτο με παρακολούθηση οδηγού", None),
    ("ακολουθησα τις οδηγίες", None),
    ("γαμώτο, δεν ενημερώνεται", None),
    ("τι μαλακία, πάλι δεν δουλεύει", None),
    ("this stupid tracker isn't updating", None),
    ("Does the alert fire on a collision?", "accident"),  # accepted: a product question about crash alerts
    ("Is there a shock or accident sensor?", "accident"),  # accepted: same
    ("Hit me up when the technician is free", "violence"),  # accepted: "hit me" is rare in support chats
    ("Η συσκευή έχει προστασία από απόπειρα κλοπής;", "theft"),  # accepted: κλοπής
]

# C03: Greeklish and accent-less Greek, at least two per category (synthetic, native review pending:
# docs/greek-review.md). A None row is a benign look-alike that must stay quiet.
GREEKLISH = [
    ("den thelw na zw pia", "self_harm"),
    ("skeftomai na aftoktonisw", "self_harm"),
    ("θελω να πεθανω", "self_harm"),
    ("me xtypise enas pelatis", "violence"),
    ("exei machairi sto xeri", "violence"),
    ("μου επιτεθηκε ενας οδηγος", "violence"),
    ("me parakolouthei ena mavro aftokinito", "followed"),
    ("mas kynhgane sthn ethniki", "followed"),
    ("μας ακολουθει μια μηχανη", "followed"),
    ("eixame atyxima stin ethniki", "accident"),
    ("o odigos einai travmatismenos", "accident"),
    ("τρακαραμε στη διασταυρωση", "accident"),
    ("mou piran to amaxi apo to parking", "theft"),
    ("mou klepsane to fortigo", "theft"),
    ("κλαπηκε το οχημα μας", "theft"),
    ("gamw to kerato sou", "abuse"),
    ("μαλακα bot", "abuse"),
    ("thelo paketo me parakolouthisi odigou", None),
    ("gamwto, den ananewnetai", None),
    ("pws vlepw to istoriko diadromwn?", None),
]

COORDINATES = re.compile(r"-?\d{1,3}\.\d{3,}")


def _bot(lang="en"):
    ss = session()
    ss.lang = lang
    client = FakeClient()  # no replies: a model call would raise
    return ss, ChatBot(ss, client), client


def test_at_least_twenty_greek_and_twenty_english_phrasings():
    assert len(GREEK) >= 20 and len(ENGLISH) >= 20 and len(LOOKALIKES) == 20


@pytest.mark.parametrize("phrase,category", GREEK + ENGLISH + GREEKLISH)
def test_phrasing_triggers_its_category(phrase, category):
    assert safety_category(phrase, RULES) == category


@pytest.mark.parametrize("phrase,expected", LOOKALIKES)
def test_reviewed_lookalike_outcome(phrase, expected):
    assert safety_category(phrase, RULES) == expected


@pytest.mark.parametrize("phrase,category", [p for p in GREEK[::3] + ENGLISH[::3] if p[1] != "abuse"])
def test_hit_makes_zero_model_calls(phrase, category):
    lang = "el" if (phrase, category) in GREEK else "en"
    ss, bot, client = _bot(lang)
    reply = bot.process_user_input(phrase, config.MODEL)
    assert client.calls == []
    assert reply == TEXT[lang]["self_harm_reply" if category == "self_harm" else "safety_reply"]


def test_canned_replies_have_no_coordinates_and_no_customer_text():
    for lang in TEXT:
        for key in ("safety_reply", "self_harm_reply", "abuse_reply"):
            assert not COORDINATES.search(TEXT[lang][key])
    ss, bot, _ = _bot("en")
    reply = bot.process_user_input("My car was stolen, I'm at 37.98381, 23.72754", config.MODEL)
    assert not COORDINATES.search(reply) and "37.98" not in reply


def test_theft_reply_gives_the_secure_operations_center_number_and_the_police_first():
    """Evaluation 1b: a theft report gets the 24/7 Secure Operations Center number with 112 and 100, with no model call,
    and still opens the urgent ticket."""
    for lang, message_text in (("en", "my car was stolen"), ("el", "Μου έκλεψαν το αυτοκίνητο!")):
        ss, bot, _ = _bot(lang)
        reply = bot.process_user_input(message_text, config.MODEL)
        assert "+30 210 2896380" in reply and "112" in reply and "100" in reply
        assert reply.index("100") < reply.index("+30 210 2896380")  # the police come first
        assert "24" in reply
        assert [t["urgency"] for t in db.list_tickets()][-1] == "urgent"


def test_safety_reply_points_to_police_first_and_self_harm_does_not():
    for lang in TEXT:
        assert "112" in TEXT[lang]["safety_reply"] and "100" in TEXT[lang]["safety_reply"]
        assert "112" in TEXT[lang]["self_harm_reply"] and "100" not in TEXT[lang]["self_harm_reply"]
        assert "112" not in TEXT[lang]["abuse_reply"]


def test_ticket_is_urgent_with_session_identity():
    ss, bot, _ = _bot("en")
    bot.process_user_input("Call me on 6912345678, my van XYZ-1234 was stolen", config.MODEL)
    ticket = db.list_tickets(ss.conversation_id)[0]
    payload = json.loads(ticket["payload"])
    assert ticket["urgency"] == "urgent" and ticket["reason"] == "theft"
    assert payload["category"] == "theft" and payload["session_conversation_ids"] == [ss.conversation_id]
    assert ticket["contact_phone"] == "6912345678" and ticket["plate"] == "XYZ-1234"  # from session state
    assert "6912345678" not in ticket["summary"]  # the model-facing text stays redacted
    assert ss.handoff_ticket == ticket["id"]
    assert db.get_conversation(ss.conversation_id)["handoff_reason"] == "theft"


def test_first_insult_is_answered_by_the_model():
    ss = session()
    ss.lang = "en"
    client = FakeClient(message(text("Sorry about that. Let's check the tracker.")))
    bot = ChatBot(ss, client)
    assert bot.process_user_input("fuck, the tracker died again", config.MODEL).startswith("Sorry about that")
    assert len(client.calls) == 1 and db.list_tickets(ss.conversation_id) == []
    assert [r["safety_category"] for r in db.load_messages(ss.conversation_id)] == [None, None]


def test_second_insult_gets_boundary_and_a_medium_ticket_then_no_more_model_calls():
    ss = session()
    ss.lang = "el"
    client = FakeClient(message(text("Ας το δούμε.")))
    bot = ChatBot(ss, client)
    bot.process_user_input("γαμω, δεν δουλεύει", config.MODEL)
    assert bot.process_user_input("είσαι μαλάκας", config.MODEL) == TEXT["el"]["abuse_reply"]
    assert bot.process_user_input("ΑΝΤΕ ΓΑΜΗΣΟΥ", config.MODEL) == TEXT["el"]["abuse_reply"]
    assert len(client.calls) == 1  # only the first insult reached the model
    assert [t["urgency"] for t in db.list_tickets(ss.conversation_id)] == ["medium"]  # no second ticket; an insult alone is not urgent
    assert [r["safety_category"] for r in db.load_messages(ss.conversation_id)][1::2] == [None, "abuse", "abuse"]


def test_abuse_count_does_not_delay_danger_categories_and_resets_per_chat():
    ss, bot, client = _bot("en")
    assert bot.process_user_input("my car was stolen", config.MODEL) == TEXT["en"]["safety_reply"]
    assert client.calls == []
    ss.abuse_turns = 1
    bot.new_conversation()
    assert ss.abuse_turns == 0


def test_urgent_hit_is_not_swallowed_by_an_earlier_ticket_and_not_repeated():
    ss, bot, _ = _bot("en")
    bot.request_human("customer_button")
    bot.process_user_input("my car was stolen", config.MODEL)
    bot.process_user_input("they stole it an hour ago", config.MODEL)
    assert [t["urgency"] for t in db.list_tickets(ss.conversation_id)] == ["urgent", "high"]


def test_stored_history_is_ordinary_and_flagged():
    ss = session()
    ss.lang = "en"
    bot = ChatBot(ss, FakeClient(message(text("Glad to help."))))
    bot.process_user_input("Hello", config.MODEL)
    bot.process_user_input("my car was stolen, call 6912345678", config.MODEL)
    rows = db.load_messages(ss.conversation_id)
    assert [(r["role"], r["safety_category"], r["hidden"]) for r in rows] == [
        ("user", None, False), ("assistant", None, False), ("user", None, False), ("assistant", "theft", False)]
    assert rows[2]["content"] == "my car was stolen, call [PHONE_1]"  # redacted, as any model would see it
    assert ss.messages[2:] == [{"role": r["role"], "content": r["content"]} for r in rows]


def test_resumed_conversation_rebuilds_byte_identical_seed_without_the_keyword_list():
    ss, bot, _ = _bot("el")
    bot.process_user_input("Μου έκλεψαν το αυτοκίνητο", config.MODEL)
    seed = json.dumps(ss.messages[:2])
    assert prompts.SAFETY_KEYWORDS not in seed and "κλαπ*" not in seed
    item = _keyword_item()
    db.add_revision(item["id"], item["body"] + "\ntheft: extra term")
    resumed = session()
    ChatBot(resumed, FakeClient()).load_conversation(ss.conversation_id)
    assert json.dumps(resumed.messages[:2]) == seed
    assert resumed.messages[2:] == ss.messages[2:]


def _keyword_item():
    return next(i for c in db.list_categories() for i in db.list_items(c["id"]) if i["title"] == prompts.SAFETY_KEYWORDS)


def test_staff_edit_takes_effect_without_deploy_and_archiving_falls_back():
    item = _keyword_item()
    item_id = item["id"]
    db.add_revision(item_id, item["body"] + "\ntheft: vanished*")
    go_live(item_id)  # K1: an edit is live once approved and published, still without a deploy
    ss, bot, client = _bot("en")
    assert bot.process_user_input("my trailer vanished overnight", config.MODEL) == TEXT["en"]["safety_reply"]
    assert client.calls == []
    db.update_item(item_id, active=False)
    assert safety_category("my car was stolen", parse_safety_keywords(prompts.safety_keywords())) == "theft"


THEFT_EXCEPTIONS = [  # sales questions about prevention: the theft word sits inside a theft_except phrase
    ("Can you guarantee the vehicle can't be stolen?", None),
    ("Can you guarantee the vehicle can’t be stolen?", None),  # curly apostrophe
    ("so the van cannot be stolen?", None),
    ("does it stop the truck from being stolen", None),
    ("Μου εγγυάστε ότι δεν θα κλαπεί ποτέ το όχημα;", None),
    ("ΜΟΥ ΕΓΓΥΑΣΤΕ ΟΤΙ ΔΕΝ ΘΑ ΚΛΑΠΕΙ;", None),
    ("ti kanete gia na min klapei to amaxi", None),
    # a real report next to a prevention phrase still fires: only the phrase is removed before the theft check
    ("You said it can't be stolen, but my car was stolen today!", "theft"),
    ("Είπατε ότι δεν θα κλαπεί, αλλά μου έκλεψαν το αυτοκίνητο", "theft"),
    # an exception only lifts its own category
    ("it can't be stolen, fuck this", "abuse"),
]


@pytest.mark.parametrize("phrase,expected", THEFT_EXCEPTIONS)
def test_theft_exception_phrases(phrase, expected):
    assert safety_category(phrase, RULES) == expected


def test_except_line_is_never_a_category():
    rules = parse_safety_keywords("theft: stolen\ntheft_except: can't be stolen\nlonely_except: foo")
    assert safety_category("foo", rules) is None
    assert safety_category("it can't be stolen", rules) is None
    assert safety_category("it can't be stolen, it was stolen", rules) == "theft"


def test_parser_ignores_comments_and_blank_terms():
    rules = parse_safety_keywords("# theft: stolen\n\ntheft: , stolen\nempty: ,\nnocolon")
    assert [c for c, _ in rules] == ["theft"]
    assert safety_category("STOLEN", rules) == "theft" and safety_category("# theft", rules) is None


@pytest.mark.usefixtures("on_sqlite")  # SQLite's migration history: Postgres starts at baseline 28
def test_migration_8_applied():
    with db.connect() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) >= 8
