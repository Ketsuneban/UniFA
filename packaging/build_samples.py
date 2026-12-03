"""Generate valid category fixtures and record the implemented UI coverage."""

import base64
import json
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import wave
import zipfile
import zlib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from unifa.core import catalog, create_native, inspect_native


def build(destination):
    destination = Path(destination).absolute()
    architecture = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        originals = root / "originals"
        native = root / "native"
        originals.mkdir()
        native.mkdir()
        sources = {}

        def write(category, name, data):
            path = originals / name
            path.write_bytes(data.encode() if isinstance(data, str) else data)
            sources[category] = path
            return path

        write("txt", "document.txt", "UniFA\nПроверка чтения, поиска и сохранения текста.\n")
        write("src", "hello.py", 'print("Hello from UniFA")\n')
        write("cfg", "settings.json", '{"dark":true,"volume":50,"accent":"#4676c9"}\n')
        write("tabl", "table.csv", "name,value\nAlpha,10\nBeta,20\n")
        write("3d", "triangle.obj", "o Triangle\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
        write("canv", "drawing.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="200"><rect width="320" height="200" fill="#4676c9"/><circle cx="160" cy="100" r="60" fill="white"/></svg>')
        write("web", "page.html", '<!doctype html><html lang="ru"><meta charset="utf-8"><title>UniFA</title><h1>UniFA</h1><p>Локальная тестовая страница.</p></html>')
        write("look", "theme.json", '{"format":"formats-look","schema_version":1,"name":"Blue","colors":{"accent":"#4676c9"}}')
        write("yrl", "link.url", "[InternetShortcut]\nURL=https://example.com/\n")
        write("run", "hello.sh", '#!/bin/sh\nprintf "Hello from UniFA\\n"\n')
        write("bin", "bytes.bin", bytes(range(256)))
        write("tim", "unknown.data", b"UniFA unknown data\x00\xff\x91")

        def chunk(name, data):
            return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
        png += chunk(b"IDAT", zlib.compress(b"\0\xff\0\0\0\xff\0\0\0\0\xff\xff\xff\xff")) + chunk(b"IEND", b"")
        write("art", "image.png", png)
        audio = originals / "silence.wav"
        with wave.open(str(audio), "wb") as stream:
            stream.setparams((1, 2, 8000, 8000, "NONE", "not compressed"))
            stream.writeframes(b"\0\0" * 8000)
        sources["lyr"] = audio
        database = originals / "data.sqlite"
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE sample (name TEXT, value INTEGER)")
            connection.execute("INSERT INTO sample VALUES ('UniFA', 1)")
        sources["bd"] = database
        archive = originals / "archive.zip"
        with zipfile.ZipFile(archive, "w") as stream:
            stream.write(sources["txt"], "document.txt")
        sources["pak"] = archive

        epub = originals / "book.epub"
        with zipfile.ZipFile(epub, "w") as stream:
            stream.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            stream.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
            stream.writestr("OEBPS/content.opf", '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">unifa-test-book</dc:identifier><dc:title>UniFA</dc:title><dc:language>ru</dc:language><meta property="dcterms:modified">2026-12-03T00:00:00Z</meta></metadata><manifest><item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/></manifest><spine><itemref idref="chapter"/></spine></package>')
            stream.writestr("OEBPS/chapter.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>UniFA</title></head><body><h1 id="chapter">UniFA</h1><p>Первая глава.</p></body></html>')
            stream.writestr("OEBPS/nav.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Contents</title></head><body><nav epub:type="toc"><ol><li><a href="chapter.xhtml#chapter">UniFA</a></li></ol></nav></body></html>')
        sources["book"] = epub

        presentation = originals / "slides.odp"
        with zipfile.ZipFile(presentation, "w") as stream:
            stream.writestr("mimetype", "application/vnd.oasis.opendocument.presentation", compress_type=zipfile.ZIP_STORED)
            stream.writestr("META-INF/manifest.xml", '<?xml version="1.0"?><manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2"><manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.presentation"/><manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/></manifest:manifest>')
            stream.writestr("content.xml", '<?xml version="1.0"?><office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" office:version="1.2"><office:body><office:presentation><draw:page draw:name="UniFA"><draw:frame svg:x="1cm" svg:y="1cm" svg:width="15cm" svg:height="5cm"><draw:text-box><text:p>UniFA — first slide</text:p></draw:text-box></draw:frame></draw:page></office:presentation></office:body></office:document-content>')
        sources["pres"] = presentation

        font = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
        sources["font"] = originals / "DejaVuSans.ttf"
        shutil.copyfile(font, sources["font"])
        shutil.copyfile("/usr/share/doc/fonts-dejavu-core/copyright", root / "FONT-LICENSE")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=160x90:d=1", "-c:v", "mpeg4", str(originals / "video.mp4")], check=True)
        sources["vid"] = originals / "video.mp4"
        subprocess.run(["ffprobe", "-v", "error", str(sources["vid"])], check=True)
        iso_root = root / "iso-content"
        iso_root.mkdir()
        shutil.copyfile(sources["txt"], iso_root / "readme.txt")
        sources["iso"] = originals / "disc.iso"
        subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-o", str(sources["iso"]), str(iso_root)], check=True)
        code = root / "library.c"
        code.write_text("int unifa_add(int a, int b) { return a + b; }\n")
        sources["lib"] = originals / "library.so"
        subprocess.run(["cc", "-shared", "-fPIC", str(code), "-o", str(sources["lib"])], check=True)
        sources["app"] = next(destination.glob("*.deb"))
        sources["lau"] = next(destination.glob("*.AppImage"))

        driver = root / "driver-source"
        driver.mkdir()
        (driver / "Makefile").write_text("obj-m += unifa_test.o\n")
        (driver / "unifa_test.c").write_text('#include <linux/module.h>\nstatic int __init unifa_init(void) { return 0; }\nstatic void __exit unifa_exit(void) {}\nmodule_init(unifa_init);\nmodule_exit(unifa_exit);\nMODULE_LICENSE("Dual MIT/GPL");\nMODULE_DESCRIPTION("UniFA inspection test module");\n')
        headers = sorted(Path("/usr/src").glob("linux-headers-*-generic"))
        if not headers:
            raise RuntimeError("Для образца драйвера нужны linux-headers-generic")
        subprocess.run(["make", "-s", "-C", str(headers[-1]), "M=" + str(driver), "modules"], check=True)
        sources["drv"] = driver / "unifa_test.ko"

        coverage = {}
        for category in catalog():
            source = sources[category]
            target = native / ("example." + category)
            create_native(source, target, category)
            inspect_native(target)
            coverage[category] = {"source": source.name, "container_verified": True,
                                  "specialized_editor_complete": False}
        (root / "coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=2))
        (root / "README.txt").write_text("Все 25 примеров содержат реальные данные соответствующих категорий. Проверены структура контейнеров и SHA-256. Специализированные редакторы ещё разрабатываются. Драйвер, библиотеку и программы автоматически не запускать. Тестовый драйвер предназначен для просмотра структуры и не требует установки.\n")
        result = destination / ("UniFA-FormatTests-" + architecture + ".zip")
        with zipfile.ZipFile(result, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in native.iterdir():
                archive.write(path, "native/" + path.name)
            for path in originals.iterdir():
                archive.write(path, "originals/" + path.name)
            for name in ["coverage.json", "README.txt", "FONT-LICENSE"]:
                archive.write(root / name, name)
            for name in ["Makefile", "unifa_test.c"]:
                archive.write(driver / name, "driver-source/" + name)
            archive.write(code, "library-source/library.c")
            archive.write(ROOT / "LICENSE", "LICENSE")
        print(result)


if __name__ == "__main__":
    build(sys.argv[1])
