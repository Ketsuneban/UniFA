"""Transactional ZIP interoperability for authorized local files."""

from contextlib import ExitStack
import os
from pathlib import PurePosixPath
import zipfile

from .files import CHUNK, Checkpoint, STAGING
from .formats import archive_entries, file_stream, MAX_ARCHIVE, MAX_MEMBERS
from .local import check_name, check_type, components, rename_new, validate_new_name


MAX_BYTES = 256 * 1024 * 1024
MAX_RATIO = 400
MAX_DEPTH = 32


def readable_members(archive, check):
    total = 0
    for entry in archive.infolist():
        check()
        name = PurePosixPath(entry.filename)
        if (not name.parts or len(name.parts) > MAX_DEPTH or str(name) != entry.filename.rstrip("/") or
                entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}):
            raise ValueError("Неподдерживаемый тип или путь элемента ZIP")
        for part in name.parts:
            validate_new_name(part)
        total += entry.file_size
        if total > MAX_BYTES or entry.file_size > MAX_RATIO * max(1, entry.compress_size):
            raise ValueError("Превышен лимит распаковки")
        yield entry, name.parts


def unpack(manager, source, target, cancel):
    check = Checkpoint(cancel)
    parts = components(target)
    if not parts:
        raise ValueError("Укажите новый каталог для распаковки")
    validate_new_name(parts[-1])
    with manager.job("zip_extract", source, target, check) as job:
        with (file_stream(manager.root, source) as (source_file, _, size),
              manager.root.parent(target) as (parent, name),
              manager.root.private(STAGING, create=True) as stage):
            identity = os.fstat(source_file.fileno())
            archive_entries(source_file, size)
            with zipfile.ZipFile(source_file) as archive:
                members = list(readable_members(archive, check))
                os.mkdir(job, 0o700, dir_fd=stage)
                manager.profile.job_state(job, "running")
                try:
                    with manager.root.child_dir(stage, job) as root:
                        for info, entry in members:
                            unpack_entry(manager, root, archive, info, entry, check)
                        os.fsync(root)
                    manager.check_unchanged(source_file.fileno(), identity)
                    check()
                    manager.profile.job_state(job, "committing")
                    rename_new(stage, job, parent, name)
                    os.fsync(parent)
                finally:
                    manager.remove_stage(stage, job)
                    os.fsync(stage)
    return manager.root.stat(target)


def unpack_entry(manager, root, archive, info, parts, check):
    with ExitStack() as stack:
        current = root
        directories = parts if info.is_dir() else parts[:-1]
        for part in directories:
            try:
                os.mkdir(part, 0o700, dir_fd=current)
            except FileExistsError:
                pass
            os.fsync(current)
            current = stack.enter_context(manager.root.child_dir(current, part))
        if info.is_dir():
            os.fsync(current)
            return
        fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=current)
        with os.fdopen(fd, "wb") as target, archive.open(info) as source:
            size = 0
            while data := source.read(CHUNK):
                check(len(data))
                size += len(data)
                if size > info.file_size:
                    raise ValueError("Размер элемента отличается от заявленного")
                target.write(data)
            if size != info.file_size:
                raise ValueError("Элемент ZIP неполный")
            target.flush()
            os.fsync(target.fileno())
        os.fsync(current)


def pack(manager, paths, target, cancel):
    if not isinstance(paths, list) or not 1 <= len(paths) <= 300:
        raise ValueError("Укажите от 1 до 300 путей")
    parts = components(target)
    if not parts:
        raise ValueError("Укажите новый файл архива")
    validate_new_name(parts[-1])
    if PurePosixPath(target).suffix.casefold() not in {".zip", ".pak"}:
        raise ValueError("Поддерживается ZIP с расширением .zip или .pak")
    check = Checkpoint(cancel)
    with manager.job("zip_create", None, target, check) as job:
        with manager.root.parent(target) as (parent, name), manager.root.private(STAGING, create=True) as stage:
            fd = os.open(job, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=stage)
            seen = set()
            count = 0
            manager.profile.job_state(job, "running")
            try:
                with os.fdopen(fd, "wb") as output:
                    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
                        for path in paths:
                            with manager.root.parent(path) as (src, source):
                                count = pack_entry(manager, src, source, source, archive, check, seen, count)
                    if output.tell() > MAX_ARCHIVE:
                        raise ValueError("Архив превышает лимит 64 МиБ")
                    output.flush()
                    os.fsync(output.fileno())
                check()
                manager.profile.job_state(job, "committing")
                rename_new(stage, job, parent, name)
                os.fsync(parent)
            finally:
                manager.remove_stage(stage, job)
                os.fsync(stage)
    return manager.root.stat(target)


def pack_entry(manager, parent, name, key, archive, check, seen, count, depth=0):
    check()
    check_name(name)
    validate_new_name(name)
    if "\\" in name or ":" in name or key in seen or len(seen) >= MAX_MEMBERS or depth > MAX_DEPTH:
        raise ValueError("Пути архива повторяются или выходят за разрешённые пределы")
    seen.add(key)
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if check_type(info) == "folder":
        archive.mkdir(key, mode=0o700)
        with manager.root.child_dir(parent, name) as folder, os.scandir(folder) as entries:
            manager.check_unchanged(folder, info)
            for entry in entries:
                count = pack_entry(manager, folder, entry.name, key + "/" + entry.name,
                                   archive, check, seen, count, depth + 1)
            manager.check_unchanged(folder, info)
        return count
    if count + info.st_size > MAX_ARCHIVE:
        raise ValueError("Архив превышает лимит 64 МиБ")
    with manager.root.file(parent, name, info) as source, archive.open(key, "w") as target:
        while data := os.read(source, CHUNK):
            check(len(data))
            count += len(data)
            if count > MAX_ARCHIVE:
                raise ValueError("Архив превышает лимит 64 МиБ")
            target.write(data)
        manager.check_unchanged(source, info)
    return count
