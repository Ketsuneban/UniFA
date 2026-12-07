"""Linux standalone provider. All user paths are relative to a pinned root."""

from contextlib import contextmanager
import ctypes
import errno
import os
from pathlib import Path
import stat
import unicodedata


DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
CLOSED = frozenset({".ban", ".box", ".dax", ".lik", ".lyra", ".o",
                    ".raw", ".rm", ".tlw", ".upd"})
RESERVED = frozenset({"system", "tvl", "tvl-e", "snapshots", "quarantine"})


class Denied(PermissionError):
    """The object is outside the standalone policy."""


def components(path):
    if not isinstance(path, str) or not path.startswith("/"):
        raise ValueError("Ожидается абсолютный логический путь")
    if path == "/":
        return ()
    result = tuple(path[1:].split("/"))
    for name in result:
        if name in {"", ".", ".."} or "\0" in name:
            raise ValueError("Недопустимый компонент пути")
        if len(os.fsencode(name)) > 255:
            raise ValueError("Слишком длинное имя")
        check_name(name)
    return result


def check_name(name):
    key = unicodedata.normalize("NFKC", name).casefold()
    if (key in RESERVED or key.startswith(".unifa-")
            or key in CLOSED or Path(key).suffix in CLOSED):
        raise Denied("Доступ к защищённому объекту запрещён")


def validate_new_name(name):
    if (not name or name in {".", ".."} or "/" in name
            or any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in name)):
        raise ValueError("Недопустимое имя файла")
    components("/" + name)


def join(parent, name):
    return parent.rstrip("/") + "/" + name


def snapshot(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def mount_id(fd):
    with open(f"/proc/self/fdinfo/{fd}", encoding="ascii") as stream:
        for line in stream:
            if line.startswith("mnt_id:"):
                return int(line.split()[1])
    raise Denied("Не удалось проверить точку монтирования")


def rename_new(src_fd, src, dst_fd, dst):
    """Publish without replacing an object, including one created concurrently."""
    try:
        syscall = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError as error:
        raise OSError(errno.ENOTSUP, "Требуется Linux renameat2") from error
    syscall.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                        ctypes.c_char_p, ctypes.c_uint]
    syscall.restype = ctypes.c_int
    if syscall(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def check_type(info):
    if stat.S_ISDIR(info.st_mode):
        return "folder"
    if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
        return "file"
    raise Denied("Ссылки, связанные имена и специальные файлы недоступны")


class LocalRoot:
    def __init__(self, path, read_only=False):
        self.path = Path(os.path.abspath(path))
        if self.path == Path("/"):
            raise Denied("Выберите отдельный пользовательский каталог")
        fd = os.open("/", DIRECTORY)
        try:
            for name in self.path.parts[1:]:
                check_name(name)
                child = os.open(name, DIRECTORY, dir_fd=fd)
                os.close(fd)
                fd = child
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise Denied("Требуется личный каталог без общей записи")
            self.mount = mount_id(fd)
            self.identity = (info.st_dev, info.st_ino)
            self.fd = fd
        except BaseException:
            os.close(fd)
            raise
        self.read_only = read_only

    def close(self):
        os.close(self.fd)

    def verify_mount(self, fd):
        if mount_id(fd) != self.mount:
            raise Denied("Вложенный том требует отдельного разрешённого корня")

    @contextmanager
    def child_dir(self, parent, name):
        fd = os.open(name, DIRECTORY, dir_fd=parent)
        try:
            self.verify_mount(fd)
            yield fd
        finally:
            os.close(fd)

    @contextmanager
    def directory(self, path):
        fd = os.open(".", DIRECTORY, dir_fd=self.fd)
        try:
            for name in components(path):
                child = os.open(name, DIRECTORY, dir_fd=fd)
                os.close(fd)
                fd = child
                self.verify_mount(fd)
            yield fd
        finally:
            os.close(fd)

    @contextmanager
    def parent(self, path):
        parts = components(path)
        if not parts:
            raise Denied("Корневой каталог нельзя изменить")
        with self.directory("/" + "/".join(parts[:-1])) as fd:
            yield fd, parts[-1]

    @contextmanager
    def file(self, parent, name, prior):
        fd = os.open(name, READ_FILE, dir_fd=parent)
        try:
            self.verify_mount(fd)
            info = os.fstat(fd)
            if check_type(info) != "file" or snapshot(info) != snapshot(prior):
                raise Denied("Исходный объект изменился")
            yield fd
        finally:
            os.close(fd)

    def stat(self, path):
        if path == "/":
            info = os.fstat(self.fd)
            return self.entry("/", "/", info, "folder")
        with self.parent(path) as (parent, name):
            return self.stat_child(parent, name, path)

    def stat_child(self, parent, name, path):
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        kind = check_type(info)
        opener = self.child_dir(parent, name) if kind == "folder" else self.file(parent, name, info)
        with opener as fd:
            current = os.fstat(fd)
            if snapshot(info) != snapshot(current):
                raise Denied("Объект изменился")
            return self.entry(path, name, current, kind)

    @staticmethod
    def entry(path, name, info, kind):
        return {"path": path, "name": name, "kind": kind, "size": info.st_size,
                "mode": stat.S_IMODE(info.st_mode), "modified_ns": info.st_mtime_ns,
                "id": f"{info.st_dev}:{info.st_ino}"}

    def iter_directory(self, path, *, hidden=False, strict=False):
        with self.directory(path) as fd, os.scandir(fd) as entries:
            for item in entries:
                name = item.name
                if not hidden and name.startswith("."):
                    continue
                try:
                    check_name(name)
                    yield self.stat_child(fd, name, join(path, name))
                except (OSError, ValueError):
                    if strict:
                        raise

    def logical(self, path):
        relative = Path(os.path.abspath(path)).relative_to(self.path)
        result = "/" + relative.as_posix() if relative.parts else "/"
        components(result)
        return result

    @contextmanager
    def private(self, name, *, create=False):
        if create:
            try:
                os.mkdir(name, 0o700, dir_fd=self.fd)
                os.fsync(self.fd)
            except FileExistsError:
                pass
        with self.child_dir(self.fd, name) as fd:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise Denied("Небезопасный служебный каталог")
            yield fd
