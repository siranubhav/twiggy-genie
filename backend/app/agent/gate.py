"""The confirmation gate: Genie can place an order only after the user really said yes.

This is plain code, so no prompt, model mistake or hidden instruction can talk its way past it.
"""

import re
from dataclasses import asdict, dataclass

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage

YES = {"yes", "yeah", "yep", "yup", "ok", "okay", "sure", "confirm", "confirmed", "haan", "proceed"}
# Words that may surround a yes. Anything else ("yes but make it two") means it is not a plain yes.
FILLER = {
    "please", "pls", "i", "do", "it", "that", "this", "the", "my", "order", "place", "go", "ahead", "and",
    "thanks", "thank", "you", "looks", "good", "great", "fine", "ji", "genie", "approve", "agree", "to", "total",
}
YES_PHRASES = ("go ahead", "place it", "place the order", "place my order", "do it", "i agree", "i approve")


def is_plain_yes(message: str) -> bool:
    words = re.findall(r"[^\W_]+", message.lower())
    has_yes = bool(YES & set(words)) or any(p in " ".join(words) for p in YES_PHRASES)
    return has_yes and "?" not in message and set(words) <= YES | FILLER


@dataclass
class Pending:
    """The last preview the user was shown, saved between messages."""

    confirmation_id: str
    needs_two: bool  # high-value orders need a second, separate yes
    yes_count: int = 0

    @property
    def approved(self) -> bool:
        return self.yes_count >= (2 if self.needs_two else 1)


def after_user_message(pending: dict | None, message: str) -> Pending | None:
    """A yes counts only straight after the preview. Any other message means previewing again."""
    if pending is None or not is_plain_yes(message):
        return None
    result = Pending(**pending)
    result.yes_count += 1
    return result


class ConfirmationGate(AgentMiddleware):
    """Sits between the model and the tools for one user message."""

    def __init__(self, pending: Pending | None):
        super().__init__()
        self.pending = pending
        # Decided before the model runs, so it can't preview and place in the same turn.
        self.may_place = pending is not None and pending.approved

    def dump(self) -> dict | None:
        return asdict(self.pending) if self.pending else None

    async def awrap_tool_call(self, request, handler):
        name = request.tool_call["name"]
        if name == "place_order":
            if not self.may_place:
                return self._refuse(request)
            # We fill in the arguments. The model can't change which preview is being placed.
            args = {
                "confirmation_id": self.pending.confirmation_id,
                "confirm_high_value": self.pending.needs_two,
            }
            request = request.override(tool_call={**request.tool_call, "args": args})
            self.may_place = False  # one attempt per yes

        result = await handler(request)

        if name == "place_order":
            self.pending = None
        elif name == "preview_order" and result.status != "error":
            preview = result.artifact["structured_content"]
            self.pending = Pending(preview["confirmation_id"], preview["needs_extra_confirmation"])
            self.may_place = False
        return result

    def _refuse(self, request) -> ToolMessage:
        if self.pending and self.pending.needs_two and self.pending.yes_count == 1:
            text = (
                "SECOND_YES_NEEDED: this is a high-value order. Tell the user the total and the reason, "
                "and ask them to say yes once more. Do not preview again."
            )
        else:
            text = (
                "USER_YES_NEEDED: the user has not said a plain yes to the latest preview. "
                "Call preview_order if you have not done so this turn, show it, and ask them to reply yes."
            )
        call = request.tool_call
        return ToolMessage(text, name=call["name"], tool_call_id=call["id"], status="error")
