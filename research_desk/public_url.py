import re
from urllib.parse import urlsplit

import httpx

MAX_URL_LENGTH = 1800
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".lan", ".onion")


def public_page_url(value):
    if not isinstance(value, str) or len(value) > MAX_URL_LENGTH or re.search(r"[\x00-\x20\\\x7f<>]", value):
        return None
    try:
        parsed = urlsplit(value)
        port = {"http": 80, "https": 443}.get(parsed.scheme)
        if port is None or parsed.username is not None or parsed.port not in (None, port):
            return None
        url = httpx.URL(value)
    except (ValueError, httpx.InvalidURL):
        return None
    host = url.raw_host.decode("ascii").lower().rstrip(".")
    labels = host.split(".")
    if (
        len(labels) < 2 or len(host) > 253 or not all(LABEL.fullmatch(label) for label in labels)
        or labels[-1].isdigit() or host.endswith(LOCAL_SUFFIXES)
    ):
        return None
    normalized = url.copy_with(host=host, fragment=None)
    return normalized if len(str(normalized)) <= MAX_URL_LENGTH else None
