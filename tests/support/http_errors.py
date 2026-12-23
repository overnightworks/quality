"""An HTTP status as quality's transport raises it: already closed, so it carries no body."""

import urllib.error
from email.message import Message


def raised_status(status: int, reason: str, url: str = "u") -> urllib.error.HTTPError:
    error = urllib.error.HTTPError(url, status, reason, Message(), None)
    error.close()
    return error
