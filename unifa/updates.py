"""Read official GitHub release information with bounded network responses."""

import json
import urllib.error
import urllib.request

ENDPOINT = "https://api.github.com/repos/Ketsuneban/UniFA/releases/latest"


def latest_release():
    request = urllib.request.Request(ENDPOINT, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "UniFA/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read(1024 * 1024 + 1)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise OSError("GitHub вернул ошибку " + str(error.code)) from error
    if len(raw) > 1024 * 1024:
        raise ValueError("Слишком большой ответ GitHub")
    result = json.loads(raw)
    if not isinstance(result, dict) or not isinstance(result.get("tag_name"), str):
        raise ValueError("Некорректный ответ GitHub")
    url = result.get("html_url", "")
    if not url.startswith("https://github.com/Ketsuneban/UniFA/releases/tag/"):
        raise ValueError("Некорректная ссылка релиза")
    return result
