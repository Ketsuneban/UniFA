"""Reversible, user-scoped desktop registration owned by UniFA."""

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from .core import FormatError, atomic_write

APP_ID = "io.github.Ketsuneban.UniFA"


def locations(home=None):
    home = Path(home or Path.home())
    return home / ".local/share", home / ".local/share/unifa/integration.json"


def refresh(data):
    for command in [
        ["update-mime-database", str(data / "mime")],
        ["update-desktop-database", str(data / "applications")],
    ]:
        result = subprocess.run(command, capture_output=True)
        if result.returncode:
            raise FormatError(result.stderr.decode(errors="replace"))


def enable(home=None):
    data, journal = locations(home)
    if journal.exists():
        return "Регистрация UniFA уже включена"
    root = Path(__file__).resolve().parent.parent
    # Desktop Exec follows its own quoting rules, which differ from shell quoting.
    def desktop_quote(value):
        value = str(value).replace("\\", "\\\\").replace('"', '\\"')
        value = value.replace("`", "\\`").replace("$", "\\$").replace("%", "%%")
        return '"' + value + '"'

    appimage = os.environ.get("APPIMAGE")
    launch = desktop_quote(appimage) if appimage else desktop_quote(sys.executable) + " -m unifa"
    desktop = ("[Desktop Entry]\nType=Application\nName=UniFA\n"
               "Comment=Работа с файлами\n"
               f"Exec={launch} gui %F\n"
               f"Icon=application-x-unifa\nTerminal=false\n"
               "Categories=Utility;\nMimeType=application/x-unifa;\n")
    if not appimage:
        desktop += f"Path={root}\n"
    mime = '''<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="application/x-unifa">
    <comment>UniFA document</comment>
    <sub-class-of type="application/zip"/>
    <magic priority="80">
      <match type="string" value="PK\\003\\004" offset="0">
        <match type="string" value="unifa.json" offset="30"/>
      </match>
    </magic>
  </mime-type>
</mime-info>
'''
    icon = '''<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64"><rect x="8" y="4" width="48" height="56" rx="10" fill="#4676c9"/><path d="M22 18v20c0 12 20 12 20 0V18" fill="none" stroke="white" stroke-width="6" stroke-linecap="round"/></svg>'''
    outputs = {
        "applications/" + APP_ID + ".desktop": desktop.encode(),
        "mime/packages/" + APP_ID + ".xml": mime.encode(),
        "icons/hicolor/scalable/mimetypes/application-x-unifa.svg": icon.encode(),
    }
    records = []
    for relative, content in outputs.items():
        path = data / relative
        if path.is_symlink():
            raise FormatError("Регистрация встретила символическую ссылку")
        records.append({"path": relative,
                        "previous": base64.b64encode(path.read_bytes()).decode() if path.exists() else None,
                        "installed": hashlib.sha256(content).hexdigest()})
    journal.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(journal, lambda stream: stream.write(json.dumps(records).encode()))
    try:
        for relative, content in outputs.items():
            path = data / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, lambda stream, value=content: stream.write(value))
        refresh(data)
    except Exception:
        disable(home)
        raise
    return "Регистрация UniFA включена"


def disable(home=None):
    data, journal = locations(home)
    if not journal.exists():
        return "Регистрация UniFA уже отключена"
    records = json.loads(journal.read_text())
    conflicts = []
    for record in records:
        path = data / record["path"]
        if path.is_symlink():
            conflicts.append(str(path))
            continue
        if not path.exists():
            continue
        if record["previous"] is not None and path.read_bytes() == base64.b64decode(record["previous"]):
            continue
        if hashlib.sha256(path.read_bytes()).hexdigest() != record["installed"]:
            conflicts.append(str(path))
            continue
        if record["previous"] is None:
            path.unlink()
        else:
            previous = base64.b64decode(record["previous"])
            atomic_write(path, lambda stream: stream.write(previous))
    refresh(data)
    if conflicts:
        raise FormatError("Регистрационные файлы изменены извне. Требуется проверка\n" + "\n".join(conflicts))
    journal.unlink()
    return "Регистрация UniFA отключена"
