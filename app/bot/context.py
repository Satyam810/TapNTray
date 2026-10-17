"""What a step handler receives (Turn) and what it gives back (Reply)."""
from dataclasses import dataclass, field
from typing import Any, Callable

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.bot.messages import MENU_BUTTON, UNKNOWN_INPUT
from app.models import ConversationState


@dataclass
class Turn:
    """One incoming message, with the DB session and the student's conversation state."""
    db: AsyncSession
    phone_number: str
    message_text: str
    clean_text: str
    state: ConversationState | None


@dataclass
class Text:
    text: str


@dataclass
class Buttons:
    body: str
    buttons: list[dict]


@dataclass
class ListMessage:
    body: str
    button_label: str
    rows: list[dict]
    section_title: str = "Options"


@dataclass
class Reply:
    """
    The outcome of one turn. The dispatcher commits (commit=True) or rolls back (commit=False)
    the session, runs after_commit callbacks, then sends the messages in order.
    """
    messages: list[Text | Buttons | ListMessage] = field(default_factory=list)
    commit: bool = False
    after_commit: list[Callable[[], None]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def result(self) -> dict:
        res: dict[str, Any] = {"status": "ok"}
        if len(self.messages) == 1 and isinstance(self.messages[0], Text):
            res["response"] = self.messages[0].text
        res.update(self.extra)
        return res


def text(message: str, commit: bool = False) -> Reply:
    return Reply(messages=[Text(message)], commit=commit)


def buttons(body: str, button_list: list[dict], commit: bool = False) -> Reply:
    return Reply(messages=[Buttons(body, button_list)], commit=commit)


def list_message(body: str, button_label: str, rows: list[dict], commit: bool = False,
                 section_title: str = "Options") -> Reply:
    return Reply(messages=[ListMessage(body, button_label, rows, section_title)], commit=commit)


def update_state(state: ConversationState, **fields) -> None:
    """Assigns fields on the state row and flags them so JSON changes are always written."""
    for name, value in fields.items():
        setattr(state, name, value)
        flag_modified(state, name)


def with_menu(message: str, commit: bool = False) -> Reply:
    """A dead end or an unreadable reply: the text plus a Menu button that restarts."""
    return buttons(message, [MENU_BUTTON], commit=commit)


def unknown(commit: bool = False) -> Reply:
    return with_menu(UNKNOWN_INPUT, commit=commit)
