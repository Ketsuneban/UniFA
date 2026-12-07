"""Operations shared by desktop, command line, service and reserve."""

from contextlib import contextmanager, suppress
import errno
import hashlib
import json
import os
from pathlib import PurePosixPath
import re
import shutil
import stat
import time

from .local import (Denied, LocalRoot, check_name, check_type, components,
                    join, rename_new, snapshot, validate_new_name)
from .profile import Profile

CHUNK = 1024 * 1024
MAX_DEPTH = 64
TRASH = ".unifa-trash"
STAGING = ".unifa-stage"


class Cancelled(RuntimeError):
    pass


class Checkpoint:
    def __init__(self, cancel=None, progress=None):
        self.cancel = cancel
        self.progress = progress
        self.total = 0

    def __call__(self, count=0):
        if self.cancel and self.cancel.is_set():
            raise Cancelled("Операция отменена")
        self.total += count
        if self.progress and count:
            self.progress(self.total)


def lexical(value):
    return value.casefold()


def encoded(path):
    return os.fsencode(path) if path is not None else None


class FileManager:
    def __init__(self, root, *, state=None, read_only=False):
        self.root = LocalRoot(root, read_only)
        try:
            self.profile = Profile(self.root, state)
        except BaseException:
            self.root.close()
            raise

    def close(self):
        self.root.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def settings(self):
        return self.profile.settings()

    def set_setting(self, key, value):
        self.writable()
        if key == "start" and self.root.stat(value)["kind"] != "folder":
            raise ValueError("Начальное место должно быть каталогом")
        self.profile.set_setting(key, value)

    def writable(self):
        if self.root.read_only:
            raise Denied("Профиль доступен только для чтения")

    def list(self, path, *, hidden=None, sort="name", cancel=None):
        if hidden is None:
            hidden = self.settings()["hidden"]
        key = {"name": lambda e: lexical(e["name"]), "size": lambda e: e["size"],
               "kind": lambda e: PurePosixPath(e["name"]).suffix.casefold(),
               "modified": lambda e: -e["modified_ns"]}.get(sort)
        if key is None:
            raise ValueError("Неизвестный порядок сортировки")
        entries = []
        check = Checkpoint(cancel)
        for entry in self.root.iter_directory(path, hidden=hidden):
            check()
            entries.append(entry)
        entries.sort(key=lambda e: (e["kind"] != "folder", key(e), e["name"]))
        return entries

    def search(self, path, query="", *, recursive=True, limit=500, filters=None, cancel=None):
        filters = {} if filters is None else filters
        if not isinstance(query, str) or len(query) > 256 or not (query or filters):
            raise ValueError("Введите запрос или задайте фильтр")
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("Лимит результатов от 1 до 1000")
        predicate = self.search_filter(filters)
        query = query.casefold()
        hidden = self.settings()["hidden"]
        check = Checkpoint(cancel)
        todo = [(path, 0)]
        result = []
        while todo:
            directory, depth = todo.pop()
            check()
            try:
                for entry in self.root.iter_directory(directory, hidden=hidden):
                    check()
                    if query in entry["name"].casefold() and predicate(entry):
                        result.append(entry)
                        if len(result) == limit:
                            return result
                    if recursive and depth < MAX_DEPTH and entry["kind"] == "folder":
                        todo.append((entry["path"], depth + 1))
            except OSError:
                if directory == path:
                    raise
        return result

    def search_filter(self, filters):
        from .formats import TYPES, category

        numeric = {"min_bytes", "max_bytes", "modified_after_ns", "modified_before_ns"}
        strings = {"extension", "category", "tag", "color"}
        if not isinstance(filters, dict) or not filters.keys() <= numeric | strings:
            raise ValueError("Неизвестный фильтр")
        for key, value in filters.items():
            if key in numeric:
                lower_bound = -(2 ** 63) if key.startswith("modified_") else 0
                if type(value) is not int or not lower_bound <= value < 2 ** 63:
                    raise ValueError("Некорректная числовая граница")
            if key in strings and (not isinstance(value, str) or not 1 <= len(value) <= 64
                                   or not value.isprintable()):
                raise ValueError("Некорректный текстовый фильтр")
        selected_type = filters.get("category")
        if selected_type is not None and selected_type not in TYPES:
            raise ValueError("Неизвестная категория")
        tag, color = filters.get("tag"), filters.get("color")
        matches = None
        if tag or color:
            rows = self.profile.rows(
                "SELECT path,object_id,tags FROM objects WHERE (? IS NULL OR color=?)", (color, color))
            matches = {(row["path"], row["object_id"]) for row in rows
                       if tag is None or tag in json.loads(row["tags"])}
        extension = filters.get("extension", "").casefold().lstrip(".")
        min_bytes, max_bytes = filters.get("min_bytes", 0), filters.get("max_bytes", 2 ** 63 - 1)
        file_only = bool({"min_bytes", "max_bytes"} & filters.keys())
        after = filters.get("modified_after_ns", -(2 ** 63))
        before = filters.get("modified_before_ns", 2 ** 63 - 1)
        if min_bytes > max_bytes or after > before:
            raise ValueError("Пределы диапазона перепутаны")

        def accepts(entry):
            return ((not extension or PurePosixPath(entry["name"]).suffix.casefold() == "." + extension)
                    and (not selected_type or category(entry["name"], entry["kind"] == "folder") == selected_type)
                    and (matches is None or (encoded(entry["path"]), entry["id"]) in matches)
                    and (not file_only or entry["kind"] == "file")
                    and min_bytes <= entry["size"] <= max_bytes
                    and after <= entry["modified_ns"] <= before)

        return accepts

    @contextmanager
    def job(self, operation, source, destination, check):
        self.writable()
        # A journal row becomes visible before work and a separate lock serializes
        # mutations from the different entry points for the same profile.
        with self.profile.transaction_lock():
            with self.profile.connect() as db:
                db.execute("UPDATE jobs SET state='interrupted' WHERE state IN "
                           "('queued','preflight','running','verifying','committing')")
            job = self.profile.new_job(operation, encoded(source), encoded(destination))
            try:
                self.profile.job_state(job, "preflight")
                check()
                yield job
            except Cancelled:
                self.profile.job_state(job, "cancelled")
                raise
            except FileExistsError:
                self.profile.job_state(job, "conflict")
                raise
            except OSError as error:
                self.profile.job_state(job, "failed", error.__class__.__name__)
                raise
            except Exception:
                self.profile.job_state(job, "failed")
                raise
            else:
                self.profile.job_state(job, "completed")

    def jobs(self):
        for row in self.profile.jobs():
            for key in ("source", "destination"):
                if isinstance(row[key], bytes):
                    row[key] = os.fsdecode(row[key])
            yield row

    def create(self, target, *, directory=False):
        parts = components(target)
        if not parts:
            raise Denied("Корневой каталог уже существует")
        validate_new_name(parts[-1])
        with self.job("mkdir" if directory else "create", None, target, Checkpoint()) as job:
            with self.root.parent(target) as (parent, name):
                self.profile.job_state(job, "committing")
                if directory:
                    os.mkdir(name, 0o700, dir_fd=parent)
                else:
                    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=parent)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                os.fsync(parent)
        return self.root.stat(target)

    def copy(self, source, target, *, conflict="error", cancel=None, progress=None):
        if conflict not in {"error", "skip", "keep-both"}:
            raise ValueError("Недопустимый способ разрешения конфликта")
        source_parts = components(source)
        target_parts = components(target)
        if not source_parts or not target_parts:
            raise Denied("Корневой каталог нельзя скопировать целиком или заменить")
        validate_new_name(target_parts[-1])
        if target_parts[:len(source_parts)] == source_parts:
            raise ValueError("Нельзя копировать объект внутрь себя")
        check = Checkpoint(cancel, progress)
        verify = self.settings()["verify_copy"]
        with self.job("copy", source, target, check) as job:
            with (self.root.parent(source) as (src, src_name),
                  self.root.parent(target) as (dst, dst_name),
                  self.root.private(STAGING, create=True) as stage):
                self.profile.job_state(job, "running")
                try:
                    self.copy_object(src, src_name, stage, job, check, verify)
                    check()
                    self.profile.job_state(job, "committing")
                    actual = self.publish_copy(stage, job, dst, dst_name, conflict)
                    os.fsync(dst)
                    return join("/" + "/".join(target_parts[:-1]), actual) if actual else None
                finally:
                    self.remove_stage(stage, job)
                    os.fsync(stage)

    @staticmethod
    def publish_copy(stage, job, dst, name, conflict):
        try:
            rename_new(stage, job, dst, name)
            return name
        except FileExistsError:
            if conflict == "skip":
                return None
            if conflict != "keep-both":
                raise
        suffix = PurePosixPath(name).suffix
        stem = name[:-len(suffix)] if suffix else name
        for index in range(2, 1002):
            candidate = f"{stem} ({index}){suffix}"
            validate_new_name(candidate)
            try:
                rename_new(stage, job, dst, candidate)
                return candidate
            except FileExistsError:
                continue
        raise FileExistsError("Нет свободного имени для копии")

    def copy_object(self, src, src_name, dst, dst_name, check, verify, depth=0):
        if depth > MAX_DEPTH:
            raise ValueError("Дерево каталогов слишком глубокое")
        check()
        check_name(src_name)
        prior = os.stat(src_name, dir_fd=src, follow_symlinks=False)
        if check_type(prior) == "folder":
            os.mkdir(dst_name, 0o700, dir_fd=dst)
            with (self.root.child_dir(src, src_name) as source,
                  self.root.child_dir(dst, dst_name) as target,
                  os.scandir(source) as entries):
                self.check_unchanged(source, prior)
                for entry in entries:
                    self.copy_object(source, entry.name, target, entry.name, check, verify, depth + 1)
                self.check_unchanged(source, prior)
                self.apply_metadata(target, prior, folder=True)
            return
        with self.root.file(src, src_name, prior) as source:
            fd = os.open(dst_name, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600, dir_fd=dst)
            with os.fdopen(fd, "w+b", buffering=0) as target:
                self.copy_data(source, target, check, verify)
                self.check_unchanged(source, prior)
                self.apply_metadata(target.fileno(), prior)

    @staticmethod
    def copy_data(source, target, check, verify):
        checksum = hashlib.sha256() if verify else None
        position = 0
        while data := os.read(source, CHUNK):
            check(len(data))
            position += len(data)
            if checksum:
                checksum.update(data)
            if not data.strip(b"\0"):
                target.seek(position)
                continue
            remaining = memoryview(data)
            while remaining:
                written = target.write(remaining)
                if not written:
                    raise OSError(errno.EIO, "Не удалось записать копию")
                remaining = remaining[written:]
        target.truncate(position)
        if checksum:
            target.seek(0)
            written_hash = hashlib.sha256()
            while data := target.read(CHUNK):
                check()
                written_hash.update(data)
            if written_hash.digest() != checksum.digest():
                raise OSError(errno.EIO, "Контрольная сумма копии отличается")

    @staticmethod
    def check_unchanged(fd, before):
        if snapshot(os.fstat(fd)) != snapshot(before):
            raise OSError(errno.ESTALE, "Исходный объект изменился")

    @staticmethod
    def apply_metadata(fd, info, folder=False):
        permissions = stat.S_IMODE(info.st_mode) & 0o777
        # The staging owner needs traversal and removal if a later commit fails.
        os.fchmod(fd, permissions | 0o700 if folder else permissions)
        os.utime(fd, ns=(info.st_atime_ns, info.st_mtime_ns))
        os.fsync(fd)

    @staticmethod
    def remove_stage(stage, job):
        with suppress(FileNotFoundError):
            info = os.stat(job, dir_fd=stage, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                shutil.rmtree(job, dir_fd=stage)
            else:
                os.unlink(job, dir_fd=stage)

    def tree_check(self, parent, name, check, depth=0):
        check()
        check_name(name)
        if depth > MAX_DEPTH:
            raise ValueError("Дерево каталогов слишком глубокое")
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if check_type(info) == "folder":
            with self.root.child_dir(parent, name) as fd, os.scandir(fd) as entries:
                self.check_unchanged(fd, info)
                for entry in entries:
                    self.tree_check(fd, entry.name, check, depth + 1)
                self.check_unchanged(fd, info)
        else:
            with self.root.file(parent, name, info):
                pass
        return info

    @staticmethod
    def publish_move(src, name, dst, target, before):
        current = os.stat(name, dir_fd=src, follow_symlinks=False)
        if snapshot(current) != snapshot(before):
            raise OSError(errno.ESTALE, "Исходный объект изменился")
        rename_new(src, name, dst, target)
        os.fsync(dst)
        os.fsync(src)

    def move(self, source, target, *, cancel=None):
        source_parts = components(source)
        target_parts = components(target)
        if not source_parts or not target_parts:
            raise Denied("Корневой каталог нельзя переместить")
        validate_new_name(target_parts[-1])
        if target_parts[:len(source_parts)] == source_parts:
            raise ValueError("Нельзя перемещать объект внутрь себя")
        check = Checkpoint(cancel)
        with self.job("move", source, target, check) as job:
            with self.root.parent(source) as (src, name), self.root.parent(target) as (dst, new):
                prior = self.tree_check(src, name, check)
                check()
                self.profile.job_state(job, "committing")
                self.publish_move(src, name, dst, new, prior)
        return self.root.stat(target)

    def trash(self, path, *, cancel=None):
        check = Checkpoint(cancel)
        with self.job("trash", path, None, check) as job:
            with self.root.parent(path) as (src, name), self.root.private(TRASH, create=True) as dst:
                prior = self.tree_check(src, name, check)
                object_id = f"{prior.st_dev}:{prior.st_ino}"
                self.profile.write("INSERT INTO trash VALUES (?,?,?,?,?)",
                                   (job, encoded(path), object_id, time.time_ns(), "pending"))
                check()
                self.profile.job_state(job, "committing")
                self.publish_move(src, name, dst, job, prior)
                self.profile.write("UPDATE trash SET state='ready' WHERE id=?", (job,))
                return job

    def trash_items(self):
        result = []
        try:
            with self.root.private(TRASH) as fd:
                for row in self.profile.rows("SELECT * FROM trash ORDER BY created DESC"):
                    try:
                        self.trash_stat(fd, row)
                    except (FileNotFoundError, Denied):
                        continue
                    row["path"] = os.fsdecode(row["path"])
                    result.append(row)
        except FileNotFoundError:
            pass
        return result

    def trash_stat(self, fd, row):
        entry = self.root.stat_child(fd, row["id"], "/")
        if entry["id"] != row["object_id"]:
            raise Denied("Объект корзины изменился")
        return entry

    def restore(self, item, target=None):
        if not re.fullmatch(r"[a-f0-9]{32}", item):
            raise ValueError("Некорректный ID объекта корзины")
        with self.job("restore", None, target, Checkpoint()) as job:
            rows = self.profile.rows("SELECT * FROM trash WHERE id=?", (item,))
            if not rows:
                raise FileNotFoundError("Объект корзины недоступен")
            row = rows[0]
            target = target or os.fsdecode(row["path"])
            with self.root.private(TRASH) as src, self.root.parent(target) as (dst, name):
                self.trash_stat(src, row)
                prior = self.tree_check(src, item, Checkpoint())
                self.profile.job_state(job, "committing")
                self.publish_move(src, item, dst, name, prior)
                self.profile.write("DELETE FROM trash WHERE id=?", (item,))
        return self.root.stat(target)

    def checksum(self, path, cancel=None):
        check = Checkpoint(cancel)
        with self.root.parent(path) as (parent, name):
            prior = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if check_type(prior) != "file":
                raise ValueError("Контрольная сумма поддерживается для обычных файлов")
            with self.root.file(parent, name, prior) as fd:
                checksum = hashlib.sha256()
                while data := os.read(fd, CHUNK):
                    check()
                    checksum.update(data)
                self.check_unchanged(fd, prior)
        return checksum.hexdigest()

    def metadata(self, path):
        item = self.root.stat(path)
        matches = self.profile.rows("SELECT tags,color,favorite FROM objects WHERE path=? AND object_id=?",
                                    (encoded(path), item["id"]))
        if not matches:
            return {"tags": [], "color": "", "favorite": False}
        row = matches[0]
        return {"tags": json.loads(row["tags"]), "color": row["color"], "favorite": bool(row["favorite"])}

    def set_metadata(self, path, tags, color, favorite):
        self.writable()
        item = self.root.stat(path)
        if (not isinstance(tags, list) or len(tags) > 24 or
                any(not isinstance(tag, str) or not 1 <= len(tag) <= 48 or not tag.isprintable()
                    for tag in tags)):
            raise ValueError("Недопустимые метки")
        if color not in {"", "red", "orange", "green", "blue", "purple"} or type(favorite) is not bool:
            raise ValueError("Недопустимый цвет или статус избранного")
        self.profile.write("INSERT OR REPLACE INTO objects VALUES (?,?,?,?,?)",
                           (encoded(path), item["id"], json.dumps(list(dict.fromkeys(tags))), color, favorite))
        return self.metadata(path)

    def opened(self, path):
        self.writable()
        current = self.root.stat(path)
        self.profile.write("INSERT OR REPLACE INTO recent VALUES (?,?,?)",
                           (encoded(path), current["id"], time.time_ns()))

    def saved_locations(self, source):
        sql = {"recent": "SELECT path,object_id FROM recent ORDER BY opened DESC LIMIT 50",
               "favorites": "SELECT path,object_id FROM objects WHERE favorite=1 ORDER BY path"}.get(source)
        if sql is None:
            raise ValueError("Неизвестный список")
        items = []
        for record in self.profile.rows(sql):
            try:
                entry = self.root.stat(os.fsdecode(record["path"]))
            except OSError:
                continue
            if entry["id"] == record["object_id"]:
                items.append(entry)
        return items

    def save_workspace(self, name, paths):
        self.writable()
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or not name.isprintable():
            raise ValueError("Недопустимое имя рабочего пространства")
        if not isinstance(paths, list) or not 1 <= len(paths) <= 24:
            raise ValueError("Требуется от 1 до 24 каталогов")
        for path in paths:
            if self.root.stat(path)["kind"] != "folder":
                raise ValueError("Рабочее пространство содержит только каталоги")
        self.profile.write("INSERT OR REPLACE INTO bookmarks VALUES (?,?)",
                           (name, json.dumps(paths)))

    def workspaces(self):
        return {item["name"]: json.loads(item["path"])
                for item in self.profile.rows("SELECT name,path FROM bookmarks ORDER BY name")}

    def compare(self, left, right, *, verify=False, cancel=None, limit=1000):
        """Compare two current directories, with no writes or hidden namespace."""
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("Лимит результатов от 1 до 1000")
        check = Checkpoint(cancel)
        sides = [{entry["name"]: entry for entry in self.list(path, cancel=cancel)}
                 for path in (left, right)]
        results = []
        for name in sorted(sides[0].keys() | sides[1].keys()):
            check()
            a, b = sides[0].get(name), sides[1].get(name)
            if a is None:
                difference = "right_only"
            elif b is None:
                difference = "left_only"
            elif a["kind"] != b["kind"]:
                difference = "different_type"
            elif a["kind"] == "folder":
                continue
            elif a["size"] != b["size"]:
                difference = "different_size"
            elif verify:
                if self.checksum(a["path"], cancel) == self.checksum(b["path"], cancel):
                    continue
                difference = "different_content"
            elif a["modified_ns"] != b["modified_ns"]:
                difference = "different_date"
            else:
                continue
            results.append({"name": name, "difference": difference})
            if len(results) >= limit:
                return {"items": results, "limit_reached": True}
        return {"items": results, "limit_reached": False}

    def export_file(self, path, destination, target, *, cancel=None, progress=None):
        """Export a regular file to a separately authorized local provider."""
        check = Checkpoint(cancel, progress)
        if destination.read_only:
            raise Denied("Каталог назначения доступен только для чтения")
        with self.job("export", path, None, check) as job:
            with (self.root.parent(path) as (src, src_name),
                  destination.parent(target) as (dst, dst_name),
                  destination.private(STAGING, create=True) as stage):
                validate_new_name(dst_name)
                prior = os.stat(src_name, dir_fd=src, follow_symlinks=False)
                if check_type(prior) != "file":
                    raise ValueError("Экспорт поддерживает обычные файлы")
                capacity = os.fstatvfs(dst)
                if capacity.f_bavail * capacity.f_frsize < prior.st_size:
                    raise OSError(errno.ENOSPC, "Недостаточно места для экспорта")
                self.profile.job_state(job, "running")
                try:
                    with self.root.file(src, src_name, prior) as source:
                        fd = os.open(job, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600, dir_fd=stage)
                        with os.fdopen(fd, "w+b", buffering=0) as target_file:
                            self.copy_data(source, target_file, check, verify=True)
                            self.check_unchanged(source, prior)
                            self.apply_metadata(target_file.fileno(), prior)
                    check()
                    self.profile.job_state(job, "committing")
                    rename_new(stage, job, dst, dst_name)
                    os.fsync(dst)
                finally:
                    self.remove_stage(stage, job)
                    os.fsync(stage)
        return destination.stat(target)

    def plan_rename(self, directory, mappings):
        from .batch import plan
        self.writable()
        return plan(self, directory, mappings)

    def rename_batch(self, directory, mappings, cancel=None):
        from .batch import perform
        self.writable()
        return perform(self, directory, mappings, Checkpoint(cancel))

    def save_job_plan(self, job, records):
        self.profile.write("INSERT OR REPLACE INTO job_plans VALUES (?,?)",
                           (job, json.dumps(records)))
        self.profile.job_state(job, "committing")

    def get_job_plan(self, job):
        rows = self.profile.rows("SELECT plan FROM job_plans WHERE id=?", (job,))
        return json.loads(rows[0]["plan"]) if rows else None

    def clear_recent(self):
        self.writable()
        self.profile.write("DELETE FROM recent", ())

    def pack_zip(self, paths, target, cancel=None):
        from .archives import pack
        return pack(self, paths, target, cancel)

    def extract_zip(self, source, target, cancel=None):
        from .archives import unpack
        return unpack(self, source, target, cancel)
