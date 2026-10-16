"""
Small talk (app/bot/smalltalk.py): greetings restart at the main menu, acknowledgements get no
reply at all (each message outside the 24-hour window costs money), and only text with a word
of 3+ letters that isn't small talk is searched. Text is normalised first (case, punctuation).
"""
import pytest

from app.bot import smalltalk
from tests.bot.harness import PHONE

MENU_LINE = "What would you like to do?"


@pytest.mark.parametrize("text", ["ok", "OK.", "okay!", "k", "Thanks!!", "thank you", "Thank  you.", "thx", "ty",
                                  "done", "haan", "ha", "han", "theek", "thik", "accha", "achha", "Nice!",
                                  "cool", "great", "👍"])
def test_acknowledgements(text):
    assert smalltalk.is_ack(text)
    assert not smalltalk.is_greeting(text)
    assert not smalltalk.is_search_words(text)


@pytest.mark.parametrize("text", ["hi", "Hii", "hello!", "hey", "hlo", "Namaste", "menu", "start", "restart"])
def test_greetings(text):
    assert smalltalk.is_greeting(text)
    assert not smalltalk.is_search_words(text)


@pytest.mark.parametrize("text, searched", [
    ("biryani", True), ("veg roll", True), ("Masala-Dosa!", True), ("ab", False), ("12", False),
    ("a b c", False), ("?!", False), ("tea", True), ("ok thanks", True),
])
def test_search_needs_a_word_of_three_letters(text, searched):
    assert smalltalk.is_search_words(text) is searched


def test_lists_do_not_overlap():
    assert smalltalk.ACKS.isdisjoint(smalltalk.GREETINGS)


async def test_acknowledgements_get_no_reply(bot, campus):
    await bot.say("hi")
    for text in ("ok", "Thanks!", "👍", "theek"):
        assert await bot.say(text) == [], text
    assert (await bot.state()).current_step == "awaiting_main_menu"   # nothing changed either

    await bot.say("hlo")
    assert bot.last_text() == MENU_LINE
    bot.check_snapshot()


async def test_ack_with_no_conversation_gets_no_reply(bot, campus):
    assert await bot.say("thank you") == []
    assert await bot.all_states() == []
    out = await bot.say("namaste")
    assert out[0]["text"] == MENU_LINE


async def test_done_is_still_checkout_while_there_is_a_cart(bot, campus):
    await bot.say("hi", "browse", "1", "2", "1 x2")
    await bot.tap("add_more")
    out = await bot.say("Done")
    assert out[0]["text"].startswith("Alpha Cafe\n2× Snack 01 ₹23")
    assert await bot.say("ok") == []   # at the time choice "ok" is just an acknowledgement


async def test_short_words_are_not_searched(bot, campus):
    await bot.say("hi")
    assert await bot.say("ab") == [{"to": PHONE, "kind": "buttons", "text": "Didn't get that. Tap an option below.",
                                    "buttons": [{"id": "menu", "title": "Menu"}]}]
    out = await bot.say("tea")
    assert [r["title"] for r in out[0]["rows"]] == ["Tea"]
