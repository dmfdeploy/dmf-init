"""The link to the approval page for a first enrollment (decision 133; G12 item 1).

The form is `https://<page name>/#<session>.first`. The page's name carries no port, and the
link holds no code: the code is typed on the page.
"""

from __future__ import annotations

import re

SESSION_ID = re.compile(r"[A-Za-z0-9_-]{22}")


def first_link(page_name: str, session_id: str) -> str:
    if SESSION_ID.fullmatch(session_id) is None:
        raise ValueError("the session ID isn't 22 base64url characters")
    return f"https://{page_name}/#{session_id}.first"
