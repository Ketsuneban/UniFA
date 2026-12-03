"""Bounded native containers and conflict-aware, atomic file replacement."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import uuid
import zipfile

from . import DISPLAY_VERSION, SCHEMA_VERSION

MAX_MANIFEST = 64 * 1024
MAX_ENTRIES = 4096
MAX_PAYLOAD = 512 * 1024 * 1024


class FormatError(ValueError):
    pass


def catalog():
    return json.loads(Path(__file__).with_name("catalog.json").read_text())


def digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def atomic_write(path, writer, expected_digest=None):
    """Write in the destination directory and keep the original on failure.

    The digest detects prior external edits. Callers must serialize writes to a
    document. Concurrent editors outside UniFA can still race after this check.
    """
    path = Path(path).absolute()
    if path.is_symlink():
        raise FormatError("Сохранение через символическую ссылку запрещено")
    descriptor, temporary = tempfile.mkstemp(prefix=".unifa-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            writer(stream)
            stream.flush()
            os.fsync(stream.fileno())
        if expected_digest is not None:
            if not path.exists() or digest(path) != expected_digest:
                raise FormatError("Файл изменён или удалён другой программой")
        if path.exists():
            os.chmod(temporary, stat.S_IMODE(path.stat().st_mode))
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def create_native(source, destination, category, metadata=None):
    source = Path(source)
    destination = Path(destination)
    if category not in catalog():
        raise FormatError("Неизвестная категория")
    if source.resolve() == destination.resolve() or destination.exists():
        raise FormatError("Выберите новое имя для импортированной копии")
    if source.stat().st_size > MAX_PAYLOAD:
        raise FormatError("Превышен текущий лимит импорта 512 МиБ")
    manifest = {
        "format": "unifa", "schema_version": SCHEMA_VERSION,
        "unifa_version": DISPLAY_VERSION, "category": category,
        "id": str(uuid.uuid4()), "source_name": source.name,
        "payload": "payload", "sha256": digest(source),
        "metadata": metadata or {},
    }
    encoded = json.dumps(manifest, ensure_ascii=False).encode()
    if len(encoded) > MAX_MANIFEST:
        raise FormatError("Слишком большие метаданные")

    def write(stream):
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("unifa.json", encoded)
            archive.write(source, "payload")

    # A hard link publishes a fully written file without replacing a concurrent
    # import at the same name. The temporary file lives on the same filesystem.
    descriptor, temporary = tempfile.mkstemp(prefix=".unifa-import-", dir=destination.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        inspect_native(temporary)
        os.link(temporary, destination)
    finally:
        os.unlink(temporary)
    return manifest


def inspect_native(path):
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        names = [entry.filename for entry in entries]
        if len(entries) > MAX_ENTRIES or len(names) != len(set(names)):
            raise FormatError("Некорректный список объектов контейнера")
        try:
            info = archive.getinfo("unifa.json")
        except KeyError as error:
            raise FormatError("Манифест UniFA отсутствует") from error
        if info.file_size > MAX_MANIFEST:
            raise FormatError("Слишком большой манифест")
        manifest = json.loads(archive.read(info))
        if not isinstance(manifest, dict) or manifest.get("format") != "unifa":
            raise FormatError("Некорректный манифест")
        if type(manifest.get("schema_version")) is not int or manifest["schema_version"] < 1:
            raise FormatError("Некорректная версия схемы")
        if manifest.get("category") not in catalog() or manifest.get("payload") != "payload":
            raise FormatError("Некорректная категория или имя данных")
        payload = archive.getinfo("payload")
        if payload.file_size > MAX_PAYLOAD or payload.flag_bits & 1:
            raise FormatError("Слишком большой или зашифрованный объект")
        checksum = hashlib.sha256()
        with archive.open(payload) as stream:
            shutil.copyfileobj(stream, _HashWriter(checksum), length=1024 * 1024)
        if checksum.hexdigest() != manifest.get("sha256"):
            raise FormatError("Контрольная сумма данных не совпадает")
        manifest["newer_schema"] = manifest["schema_version"] > SCHEMA_VERSION
        return manifest


class _HashWriter:
    def __init__(self, checksum):
        self.checksum = checksum

    def write(self, data):
        self.checksum.update(data)


def inspect_file(path):
    path = Path(path)
    if not path.is_file():
        raise FormatError("Требуется обычный файл")
    with path.open("rb") as stream:
        header = stream.read(4096)
    result = {"name": path.name, "size": path.stat().st_size, "extension": path.suffix,
              "category": "tim", "content": "binary"}
    signatures = [(b"\x89PNG\r\n\x1a\n", "art", "png"),
                  (b"\xff\xd8\xff", "art", "jpeg"),
                  (b"%PDF-", "txt", "pdf"),
                  (b"SQLite format 3\0", "bd", "sqlite"),
                  (b"\x7fELF", "run", "elf")]
    for signature, category, content in signatures:
        if header.startswith(signature):
            result.update(category=category, content=content)
            return result
    if header.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(path) as archive:
            if "unifa.json" in archive.namelist():
                manifest = inspect_native(path)
                result.update(category=manifest["category"], content="unifa", manifest=manifest)
                return result
        result.update(category="pak", content="zip")
    else:
        try:
            header.decode("utf-8")
            if b"\0" not in header:
                result.update(category="txt", content="utf-8")
        except UnicodeDecodeError:
            pass
    return result


def read_payload(path, limit=8 * 1024 * 1024):
    info = inspect_file(path)
    if info["content"] == "unifa":
        with zipfile.ZipFile(path) as archive:
            if archive.getinfo("payload").file_size > limit:
                raise FormatError("Файл слишком большой для этого редактора")
            return archive.read("payload"), info
    if info["size"] > limit:
        raise FormatError("Файл слишком большой для этого редактора")
    return Path(path).read_bytes(), info


def save_payload(path, data, expected_digest):
    """Preserve native identity and metadata while replacing its payload."""
    info = inspect_file(path)
    if info["content"] != "unifa":
        atomic_write(path, lambda stream: stream.write(data), expected_digest)
        return
    manifest = dict(info["manifest"])
    if manifest.pop("newer_schema"):
        raise FormatError("Для редактирования нужна новая версия UniFA")
    manifest["sha256"] = hashlib.sha256(data).hexdigest()
    manifest["unifa_version"] = DISPLAY_VERSION

    def write(stream):
        with zipfile.ZipFile(path) as original:
            # Unknown objects are preserved byte-for-byte in bounded chunks.
            total = sum(entry.file_size for entry in original.infolist())
            if total > MAX_PAYLOAD:
                raise FormatError("Слишком большой контейнер для сохранения")
            with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as updated:
                for entry in original.infolist():
                    if entry.filename in {"unifa.json", "payload"}:
                        continue
                    with original.open(entry) as source, updated.open(entry, "w") as target:
                        shutil.copyfileobj(source, target, length=1024 * 1024)
                updated.writestr("unifa.json", json.dumps(manifest, ensure_ascii=False))
                updated.writestr("payload", data)

    atomic_write(path, write, expected_digest)
