"""C08: one customer image per message (clean_image, provider conversion, vision routing, storage, staff text)."""
import base64
import io

import pytest
from PIL import Image

import config
import db
import providers
import routing
from chatbot import ChatBot
from fakes import FakeClient, message, session, text
from guardrails import clean_image


def _image(fmt="JPEG", size=(40, 30), exif=False):
    out = io.BytesIO()
    img = Image.new("RGB", size, "red")
    extra = {}
    if exif:
        data = Image.Exif()
        data[0x010F] = "SecretCam"  # Make
        extra["exif"] = data.tobytes()
    img.save(out, format=fmt, **extra)
    return out.getvalue()


def _decoded(b64):
    return Image.open(io.BytesIO(base64.b64decode(b64)))


def test_clean_image_strips_exif_and_keeps_type():
    raw = _image(exif=True)
    assert Image.open(io.BytesIO(raw)).getexif()  # the fixture really carries EXIF
    media, b64 = clean_image(raw)
    assert media == "image/jpeg"
    assert not _decoded(b64).getexif() and b"SecretCam" not in base64.b64decode(b64)


def test_clean_image_downscales_large_images():
    media, b64 = clean_image(_image("PNG", size=(4000, 1000)))
    assert media == "image/png" and max(_decoded(b64).size) == 1568


@pytest.mark.parametrize("data, reason", [
    (_image("GIF"), "type"),  # not in IMAGE_TYPES, whatever its file name says
    (b"<html><script>alert(1)</script></html>", "unreadable"),
    (b"", "size"),
])
def test_clean_image_refuses(data, reason):
    with pytest.raises(ValueError, match=reason):
        clean_image(data)


def test_clean_image_refuses_oversize_and_pixel_bombs(monkeypatch):
    monkeypatch.setattr(config, "IMAGE_MAX_BYTES", 100)
    with pytest.raises(ValueError, match="size"):
        clean_image(_image())
    monkeypatch.setattr(config, "IMAGE_MAX_BYTES", 2_000_000)
    with pytest.raises(ValueError, match="size"):
        clean_image(_image("PNG", size=(8000, 6000)))  # 48 MP, a small file


IMAGE = ("image/png", base64.b64encode(_image("PNG")).decode())
BLOCK = {"type": "image", "source": {"type": "base64", "media_type": IMAGE[0], "data": IMAGE[1]}}


def test_providers_convert_image_blocks():
    history = [{"role": "user", "content": [BLOCK, {"type": "text", "text": "this error"}]}]
    assert providers.to_ollama(history, "sys")[1]["content"] == "[image]this error"
    part = providers.to_gemini(history)[0].parts[0]
    assert part.inline_data.mime_type == "image/png" and part.inline_data.data == base64.b64decode(IMAGE[1])


def test_vision_turns_skip_models_that_cannot_read_images(monkeypatch):
    models = {k: dict(v, enabled=True) for k, v in config.MODELS.items()}
    monkeypatch.setattr(config, "MODELS", models)
    assert routing.rank(1, 1000, 100)[0] == "ollama-test"
    assert "ollama-test" not in routing.rank(1, 1000, 100, vision=True)
    assert "ollama-test" not in routing.failover_order("claude-haiku-5-5", 1, 1000, 100, vision=True)
    assert "no vision" in routing.explain("simple", 1, 1000, 100, None, routing.rank(1, 1000, 100, vision=True),
                                          vision=True)


def test_image_tokens_are_estimated_not_counted_from_base64():
    assert routing.estimate_tokens([{"role": "user", "content": [BLOCK]}]) < routing.IMAGE_TOKENS + 50


def test_image_turn_is_stored_as_sent_and_replays_identically():
    client = FakeClient(message(text("That screen means the device is offline.")))
    ss = session()
    bot = ChatBot(ss, client)
    list(bot.stream_reply("what is this?", config.MODEL, image=IMAGE))
    sent = client.calls[0]["messages"][-1]["content"]
    assert sent[0] == BLOCK and sent[1] == {"type": "text", "text": "what is this?"}
    stored = db.load_messages(ss.conversation_id)
    assert stored[0]["content"] == sent  # purge_older_than removes it with the conversation

    fresh = session()
    ChatBot(fresh, FakeClient()).load_conversation(ss.conversation_id)
    assert fresh.messages == ss.messages
    assert "base64" not in fresh.display[0]["content"] and "📎" in fresh.display[0]["content"]
    assert db._readable(stored[0]["content"]) == "[image]\n\nwhat is this?"  # exports carry no image
