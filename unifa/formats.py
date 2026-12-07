"""Format assignments and bounded, non-executing identification."""

from contextlib import contextmanager
import hashlib
import os
from pathlib import PurePosixPath
import stat
import uuid
import zipfile

from .local import CLOSED, DIRECTORY, READ_FILE, Denied, check_name, check_type, snapshot

TYPES = {
    "pak": "archive", "lyr": "audio", "bd": "database", "lib": "library",
    "bin": "binary", "web": "web", "vid": "video", "canv": "graphics_project",
    "drv": "driver", "src": "source", "cfg": "configuration", "3d": "model",
    "iso": "disk_image", "lau": "portable_application", "pres": "presentation",
    "run": "executable", "look": "theme", "app": "installer", "tim": "unknown",
    "yrl": "link", "txt": "text", "art": "image", "font": "font", "fold": "directory",
}
ALIASES = {
    "zip": "pak", "tar": "pak", "gz": "pak", "7z": "pak", "mp3": "lyr", "wav": "lyr",
    "flac": "lyr", "ogg": "lyr", "m4a": "lyr", "mp4": "vid", "webm": "vid",
    "mkv": "vid", "sqlite": "bd", "so": "lib", "html": "web", "htm": "web",
    "css": "web", "js": "web", "svg": "art", "png": "art", "jpg": "art",
    "jpeg": "art", "webp": "art", "gif": "art", "pdf": "txt", "md": "txt",
    "docx": "txt", "odt": "txt", "pptx": "pres", "odp": "pres", "py": "src",
    "go": "src", "rs": "src", "c": "src", "json": "cfg", "ini": "cfg",
    "toml": "cfg", "ttf": "font", "otf": "font", "woff": "font", "woff2": "font",
    "appimage": "lau", "desktop": "yrl", "url": "yrl", "sh": "run", "exe": "run",
    "bat": "run", "deb": "app", "blend": "3d", "obj": "3d", "stl": "3d",
}
HIDDEN_SUFFIXES = {"yrl", "look", "tim", "app", "fold"}
POLICY_TYPES = {"lau", "app", "run", "yrl", "look", "drv", "lib"}
HEADER = 65536
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_CENTRAL = 8 * 1024 * 1024
MAX_MEMBERS = 4096
MAX_INTAKE = 128 * 1024 * 1024


def category(name, folder=False):
    if folder:
        return "fold"
    suffix = PurePosixPath(name).suffix.removeprefix(".").casefold()
    return suffix if suffix in TYPES else ALIASES.get(suffix, "tim")


def display_name(name, extensions=True, folder=False):
    suffix = PurePosixPath(name).suffix
    hidden = suffix.removeprefix(".").casefold() in HIDDEN_SUFFIXES
    if suffix and (hidden or not extensions) and not folder:
        name = name[:-len(suffix)]
    return safe_label(name)


def safe_label(name):
    return "".join(char if char.isprintable() else ascii(char)[1:-1] for char in name)


def signature(data):
    for prefix, fmt in ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpeg"),
                        (b"%PDF-", "pdf"), (b"SQLite format 3\0", "sqlite"),
                        (b"\x7fELF", "elf"), (b"MZ", "pe"), (b"PK\x03\x04", "zip"),
                        (b"PK\x05\x06", "zip"), (b"\x1f\x8b", "gzip"),
                        (b"7z\xbc\xaf\x27\x1c", "7z"), (b"fLaC", "flac"),
                        (b"OggS", "ogg"), (b"ID3", "mp3"), (b"#!", "script")):
        if data.startswith(prefix):
            return fmt
    if data[32769:32774] == b"CD001":
        return "iso9660"
    if data[:4] == b"RIFF":
        return {b"WAVE": "wave", b"WEBP": "webp"}.get(data[8:12], "riff")
    if data[4:8] == b"ftyp":
        return "iso-bmff"
    if data and b"\0" not in data:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            pass
        else:
            return "utf-8"
    return "unknown"


@contextmanager
def file_stream(root, path):
    with root.parent(path) as (parent, name):
        prior = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if check_type(prior) != "file":
            raise ValueError("Требуется обычный файл")
        with root.file(parent, name, prior) as fd, os.fdopen(os.dup(fd), "rb") as stream:
            yield stream, name, prior.st_size


def archive_entries(stream, size):
    if size > MAX_ARCHIVE:
        raise ValueError("Архив превышает лимит проверки")
    # Check the regular ZIP end record before zipfile allocates the directory.
    stream.seek(max(0, size - 65557))
    tail = stream.read()
    end = tail.rfind(b"PK\x05\x06")
    if end < 0 or len(tail) < end + 22:
        raise ValueError("Некорректный архив ZIP")
    directory = tail[end + 4:end + 22]
    disks = directory[:4]
    on_disk = int.from_bytes(directory[4:6], "little")
    count = int.from_bytes(directory[6:8], "little")
    central = int.from_bytes(directory[8:12], "little")
    comment = int.from_bytes(directory[16:18], "little")
    if (disks != b"\0" * 4 or on_disk != count or count > MAX_MEMBERS
            or central > MAX_CENTRAL or end + 22 + comment != len(tail)):
        raise ValueError("Неподдерживаемая или слишком большая структура ZIP")
    with zipfile.ZipFile(stream) as archive:
        members = archive.infolist()
        if len(members) != count:
            raise ValueError("Список объектов ZIP не совпадает с заголовком")
        seen = set()
        for member in members:
            path = PurePosixPath(member.orig_filename)
            kind = stat.S_IFMT(member.external_attr >> 16)
            if (path.is_absolute() or ".." in path.parts or "\\" in member.orig_filename
                    or "\0" in member.orig_filename or ":" in member.orig_filename
                    or str(path) in seen or member.flag_bits & 1
                    or kind not in {0, stat.S_IFDIR, stat.S_IFREG}):
                raise ValueError("Небезопасный элемент ZIP")
            seen.add(str(path))
        return [member.filename for member in members if not member.is_dir()]


EXPECTED = {
    "png": {"png"}, "jpg": {"jpeg"}, "jpeg": {"jpeg"}, "pdf": {"pdf"},
    "wav": {"wave"}, "flac": {"flac"}, "iso": {"iso9660"}, "zip": {"zip"},
    "sqlite": {"sqlite"}, "exe": {"pe"}, "appimage": {"elf"},
}


def inspect(root, path):
    with file_stream(root, path) as (stream, name, size):
        kind = category(name)
        suffix = PurePosixPath(name).suffix.removeprefix(".").casefold()
        content = signature(stream.read(HEADER))
        output = {"category": kind, "signature": content, "size": size,
                  "extension": suffix, "handler": "approval_required" if kind in POLICY_TYPES else "unavailable"}
        if suffix in EXPECTED:
            output["matches_extension"] = content in EXPECTED[suffix]
        if kind == "web" and content == "zip":
            entries = [item for item in archive_entries(stream, size)
                       if PurePosixPath(item).suffix.casefold() in {".htm", ".html"}]
            output["web_entries"] = entries
            output["web_default"] = next((name for name in entries if name.casefold() == "index.html"), None)
        return output


def preview_text(root, path):
    with file_stream(root, path) as (stream, name, size):
        if PurePosixPath(name).suffix.casefold() not in {".txt", ".md", ".log", ".csv"}:
            raise Denied("Доступен только текстовый предпросмотр")
        if size > HEADER:
            raise ValueError("Предпросмотр ограничен 64 КиБ")
        data = stream.read(HEADER + 1)
        if len(data) > HEADER or b"\0" in data:
            raise ValueError("Содержимое не является безопасным текстом")
        return data.decode("utf-8")


def hold_external(root, source):
    """Retain an explicit external handoff without decoding or admitting it."""
    path = PurePosixPath(os.path.abspath(source))
    if path.suffix.casefold() in CLOSED:
        raise Denied("Системный объект не принимается в локальный профиль")
    fd = os.open("/", DIRECTORY)
    try:
        for component in path.parts[1:-1]:
            check_name(component)
            child = os.open(component, DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        check_name(path.name)
        source_fd = os.open(path.name, READ_FILE, dir_fd=fd)
    finally:
        os.close(fd)
    with os.fdopen(source_fd, "rb") as stream, root.private(".unifa-intake", create=True) as stage:
        before = os.fstat(stream.fileno())
        if check_type(before) != "file" or before.st_size > MAX_INTAKE:
            raise Denied("Неподдерживаемый тип или размер входящего объекта")
        token = uuid.uuid4().hex
        target_fd = os.open(token, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o400, dir_fd=stage)
        try:
            digest = hashlib.sha256()
            count = 0
            with os.fdopen(target_fd, "wb") as target:
                while data := stream.read(1024 * 1024):
                    count += len(data)
                    if count > MAX_INTAKE:
                        raise Denied("Входящий объект превышает лимит")
                    digest.update(data)
                    target.write(data)
                target.flush()
                os.fsync(target.fileno())
            if count != before.st_size or snapshot(before) != snapshot(os.fstat(stream.fileno())):
                raise Denied("Входящий файл изменился")
            os.fsync(stage)
        except BaseException:
            os.unlink(token, dir_fd=stage)
            raise
    return {"id": token, "bytes": count, "sha256": digest.hexdigest(), "status": "held",
            "policy": "unavailable"}
