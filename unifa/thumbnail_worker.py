"""One-shot raster worker. Restrict its syscalls before reading the image."""

import ctypes
import errno
import io
import resource
import struct
import sys

from PIL import Image, JpegImagePlugin, PngImagePlugin

MAX_BYTES = 12 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_EDGE = 192
Image.MAX_IMAGE_PIXELS = MAX_PIXELS

# Decoders get only stdin/stdout/stderr, anonymous memory and basic process
# primitives. In particular open, socket, exec, clone and ptrace are unavailable.
ALLOWED = (
    "read", "write", "readv", "writev", "close", "fstat", "lseek", "brk",
    "mmap", "mmap2", "munmap", "mremap", "madvise", "mprotect",
    "futex", "clock_gettime", "getrandom", "getpid", "gettid",
    "rt_sigaction", "rt_sigprocmask", "rt_sigreturn", "sigaltstack",
    "exit", "exit_group",
)


def limit_worker():
    resource.setrlimit(resource.RLIMIT_AS, (192 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (4 + 3 * MAX_EDGE ** 2,) * 2)
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = lib.seccomp_init(0x00050000 | errno.EPERM)
    if not ctx:
        raise RuntimeError("seccomp init failed")
    try:
        for name in ALLOWED:
            number = lib.seccomp_syscall_resolve_name(name.encode())
            if number >= 0 and lib.seccomp_rule_add(ctx, 0x7FFF0000, number, 0) != 0:
                raise RuntimeError("seccomp rule failed")
        if lib.seccomp_load(ctx) != 0:
            raise RuntimeError("seccomp load failed")
    finally:
        lib.seccomp_release(ctx)


def render(data, edge):
    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG")) as image:
        if image.width * image.height > MAX_PIXELS or max(image.size) > 8192:
            raise ValueError("Too many pixels")
        image.thumbnail((edge, edge))
        rgb = image.convert("RGB")
        return struct.pack(">HH", rgb.width, rgb.height) + rgb.tobytes()


def main():
    try:
        edge = int(sys.argv[1])
        if not 32 <= edge <= MAX_EDGE:
            return 1
        limit_worker()
        data = sys.stdin.buffer.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return 1
        sys.stdout.buffer.write(render(data, edge))
        sys.stdout.buffer.flush()
        return 0
    except (OSError, ValueError, RuntimeError, Image.DecompressionBombError):
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
