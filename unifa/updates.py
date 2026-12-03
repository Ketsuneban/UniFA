"""Verified official release downloads and installation."""

import hashlib
import datetime
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile
import urllib.request

from . import RELEASE_TAG
from .core import FormatError, atomic_write

ENDPOINT = "https://api.github.com/repos/Ketsuneban/UniFA/releases?per_page=20"
PREFIX = "https://github.com/Ketsuneban/UniFA/releases/download/"
MONTHS = {name: index + 1 for index, name in enumerate(
    ["Ja", "F", "Mr", "Ap", "My", "Jn", "Jl", "Au", "S", "O", "N", "D"])}


def version_key(tag):
    match = re.fullmatch(r"v?(\d+)\.(\d+)-(\d{1,2})(Ja|F|Mr|Ap|My|Jn|Jl|Au|S|O|N|D)-(\d{2})", tag)
    if match is None:
        raise ValueError("Неизвестный формат версии")
    major, minor, day, month, year = match.groups()
    datetime.date(2000 + int(year), MONTHS[month], int(day))
    return int(major), int(minor), 2000 + int(year), MONTHS[month], int(day)


def fetch(url, limit):
    request = urllib.request.Request(url, headers={"User-Agent": "UniFA/0.1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        if not response.url.startswith("https://"):
            raise FormatError("Обновление требует HTTPS")
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise FormatError("Превышен размер ответа GitHub")
    return raw


def latest_release():
    releases = json.loads(fetch(ENDPOINT, 1024 * 1024))
    if not isinstance(releases, list):
        raise FormatError("Некорректный ответ GitHub")
    candidates = []
    for release in releases:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        try:
            key = version_key(release.get("tag_name", ""))
        except (ValueError, TypeError):
            continue
        if key > version_key(RELEASE_TAG):
            candidates.append((key, release))
    return max(candidates, key=lambda item: item[0])[1] if candidates else None


def asset_url(release, name):
    for asset in release.get("assets", []):
        if asset.get("name") == name:
            url = asset.get("browser_download_url", "")
            if not url.startswith(PREFIX + release["tag_name"] + "/"):
                raise FormatError("Посторонний адрес обновления отклонён")
            return url
    raise FormatError("В релизе отсутствует " + name)


def checksum_for(manifest, filename):
    for line in manifest.decode("utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
        if match and match.group(2) == filename:
            return match.group(1)
    raise FormatError("Контрольная сумма пакета отсутствует")


def install_release(release):
    architecture = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine())
    if architecture is None:
        raise FormatError("Архитектура не поддерживается")
    tag = release["tag_name"]
    major, minor, year, month, day = version_key(tag)
    appimage = os.environ.get("APPIMAGE")
    if appimage:
        name = f"UniFA-{tag.removeprefix('v')}-{platform.machine()}.AppImage"
    else:
        name = f"unifa_{major}.{minor}.{year}{month:02d}{day:02d}_{architecture}.deb"
    expected = checksum_for(fetch(asset_url(release, "SHA256SUMS"), 128 * 1024), name)
    with tempfile.TemporaryDirectory(prefix="unifa-update-") as temporary:
        package = Path(temporary) / name
        checksum = hashlib.sha256()
        total = 0
        request = urllib.request.Request(asset_url(release, name), headers={"User-Agent": "UniFA/0.1"})
        with urllib.request.urlopen(request, timeout=30) as response, package.open("wb") as target:
            if not response.url.startswith("https://"):
                raise FormatError("Обновление требует HTTPS")
            while block := response.read(1024 * 1024):
                total += len(block)
                if total > 1024 * 1024 * 1024:
                    raise FormatError("Слишком большой пакет обновления")
                target.write(block)
                checksum.update(block)
        if checksum.hexdigest() != expected:
            raise FormatError("Контрольная сумма обновления не совпадает")
        if appimage:
            def replace(stream):
                with package.open("rb") as source:
                    shutil.copyfileobj(source, stream)
            atomic_write(appimage, replace)
        else:
            result = subprocess.run(["pkexec", "/usr/bin/apt-get", "install", "-y", str(package)],
                                    capture_output=True)
            if result.returncode:
                raise FormatError(result.stderr.decode(errors="replace")[-3000:])
            subprocess.run(["systemctl", "--user", "try-restart", "unifa.service"], capture_output=True)
    return "Обновление установлено. Перезапустите UniFA"
