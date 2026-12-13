import re

WAKE_PREFIX = re.compile(r"^\s*(?:hey[\s,]+)?silas\b[\s,.:;!?—-]*", re.IGNORECASE)


def command_text(text):
    return WAKE_PREFIX.sub("", text, count=1).strip()


class DeviceReply(str):
    """A device result may contain labels supplied by a webpage or device."""

    def __new__(cls, text, spoken=None):
        reply = super().__new__(cls, text)
        reply.spoken = spoken
        return reply


class FollowupReply(DeviceReply):
    """A question with an explicit continuation owned by a local route."""
    def __new__(cls, text, pending):
        result = super().__new__(cls, text)
        result.pending = pending
        return result
