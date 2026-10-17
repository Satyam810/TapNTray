"""
Small talk, in one place: what counts as a greeting, an acknowledgement, or words to search.

Text is compared after normalising: lowercase, punctuation removed, spaces collapsed
("Thank you!!" -> "thank you", "OK." -> "ok").

- Greetings restart at the main menu.
- Acknowledgements get no reply at all: every message sent outside the 24-hour window costs
  money, and "ok" / "thanks" needs no answer. The dispatcher makes one exception: "done" is the
  checkout word while there is a cart to check out (see CHECKOUT_STEPS there).
- Anything else is searched only if it has a word of at least 3 letters.
"""
import re
import string

GREETINGS = frozenset({"hi", "hii", "hiii", "hello", "hey", "hlo", "namaste", "menu", "start", "restart"})
ACKS = frozenset({
    "ok", "okay", "k", "thanks", "thank you", "thx", "ty", "done",
    "haan", "ha", "han", "theek", "thik", "accha", "achha", "nice", "cool", "great", "👍",
})
MIN_WORD = 3

_PUNCTUATION = str.maketrans("", "", string.punctuation)
_WORD = re.compile(r"[^\W\d_]{%d,}" % MIN_WORD)   # letters only, any script


def normalize(text: str | None) -> str:
    return " ".join((text or "").lower().translate(_PUNCTUATION).split())


def is_greeting(text: str | None) -> bool:
    return normalize(text) in GREETINGS


def is_ack(text: str | None) -> bool:
    return normalize(text) in ACKS


def is_search_words(text: str | None) -> bool:
    """Not small talk, and has a word of at least 3 letters."""
    words = normalize(text)
    return words not in GREETINGS and words not in ACKS and bool(_WORD.search(words))
