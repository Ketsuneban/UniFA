package main

import (
	"bytes"
	"encoding/binary"
	"io"
	"net/http"
	"os"
	"strings"
	"unicode/utf8"
)

func set(s string) map[string]bool {
	r := map[string]bool{}
	for _, k := range strings.Fields(s) {
		r[k] = true
	}
	return r
}

var system = set("o lyra box raw tlw dax upd ban lik rm")
var user = set("pak lyr bd lib bin web vid canv drv src cfg 3d iso lau pres run look app tim yrl txt art font fold")
var extensions = func() map[string]string {
	r := map[string]string{}
	for k := range user {
		r[k] = k
	}
	for k, v := range map[string]string{
		"pak": "zip rar 7z tar gz xz bz2 zst tgz tbz2 txz",
		"lyr": "mp3 wav flac aac ogg m4a opus wma mid midi aiff alac",
		"bd":  "db db3 sqlite sqlite3 mdb accdb", "lib": "dll so dylib a", "bin": "dat",
		"web": "html htm xhtml mhtml mht css mjs", "vid": "mp4 mkv avi mov webm wmv flv 3gp mpeg mpg m4v",
		"canv": "psd psb xcf kra ora ai", "drv": "ko sys inf cat",
		"src": "c h cpp hpp cs java rs go py js ts kt kts php rb swift s asm",
		"cfg": "ini conf toml yaml yml json xml service", "3d": "obj fbx stl gltf glb blend 3mf ply dae",
		"iso": "img dmg wim esd vhd vhdx vdi vmdk qcow2", "lau": "appimage jar exe phar",
		"pres": "ppt pptx odp pps ppsx", "run": "sh bash bat cmd ps1 lua",
		"app": "deb rpm msi msix apk snap flatpak flatpakref flatpakrepo",
		"yrl": "desktop lnk url", "txt": "md rtf markdown log doc docx odt pdf xls xlsx ods csv epub mobi fb2",
		"art":  "png jpg jpeg webp bmp heic heif tiff tif avif gif svg dng cr2 cr3 nef arw",
		"font": "ttf otf ttc otc woff woff2 bdf pcf",
	} {
		for _, x := range strings.Fields(v) {
			r[x] = k
		}
	}
	return r
}()

type Info struct {
	ID, Path, Type, Detected, Hint, Route, Conversion string
	Size                                              int64
	Mismatch, HiddenSuffix                            bool
}

func inspect(f *os.File, p string) (Info, error) {
	st, e := f.Stat()
	if e != nil {
		return Info{}, e
	}
	i := Info{Path: p, Size: st.Size(), Hint: extensions[ext(p)], Conversion: "direct", Route: "soot"}
	if st.IsDir() {
		i.Type = "fold"
		i.Route = "unifa"
		return i, nil
	}
	b := make([]byte, 8192)
	n, e := f.ReadAt(b, 0)
	if e != nil && e != io.EOF {
		return i, e
	}
	b = b[:n]
	if int64(n) < st.Size() && n > 0 {
		start := n - 1
		for start > n-utf8.UTFMax && !utf8.RuneStart(b[start]) {
			start--
		}
		if !utf8.FullRune(b[start:]) {
			b = b[:start]
		}
	}
	i.Detected = http.DetectContentType(b)
	sig := func(s string) bool { return bytes.HasPrefix(b, []byte(s)) }
	switch {
	case sig("PK\x03\x04") || sig("PK\x05\x06"):
		i.Type = "pak"
		if z, e := limitedZip(f, st.Size()); e == nil {
			for _, v := range z.File {
				switch v.Name {
				case "word/document.xml", "xl/workbook.xml":
					i.Type = "txt"
				case "ppt/presentation.xml":
					i.Type = "pres"
				case "AndroidManifest.xml":
					i.Type = "app"
				case "META-INF/MANIFEST.MF":
					i.Type = "lau"
				}
			}
		} else {
			i.Route = "blocked"
		}
	case sig("Rar!"), sig("7z\xbc\xaf\x27\x1c"), sig("\x1f\x8b"), sig("BZh"), sig("\xfd7zXZ"), sig("\x28\xb5\x2f\xfd"), len(b) > 262 && string(b[257:262]) == "ustar":
		i.Type = "pak"
	case sig("\x7fELF"):
		i.Type = "bin"
		if n >= 18 {
			t := binary.LittleEndian.Uint16(b[16:])
			if t == 2 || t == 3 {
				i.Type = "run"
			}
			if string(b[8:10]) == "AI" {
				i.Type = "lau"
			}
		}
	case sig("MZ"):
		i.Type = "lau"
	case sig("#!"):
		i.Type = "run"
	case sig("SQLite format 3\x00"):
		i.Type = "bd"
	case sig("!<arch>\ndebian-binary"), sig("\xed\xab\xee\xdb"):
		i.Type = "app"
	case sig("%PDF-"):
		i.Type = "txt"
	case sig("8BPS"), sig("gimp xcf"):
		i.Type = "canv"
	case sig("glTF"), sig("BLENDER"):
		i.Type = "3d"
	case sig("ID3"), sig("fLaC"), sig("OggS"), strings.HasPrefix(i.Detected, "audio/"):
		i.Type = "lyr"
	case strings.HasPrefix(i.Detected, "image/"), sig("II*\x00"), sig("MM\x00*"):
		i.Type = "art"
	case strings.HasPrefix(i.Detected, "video/"), sig("\x1aE\xdf\xa3"):
		i.Type = "vid"
	case strings.HasPrefix(i.Detected, "font/"), sig("OTTO"), sig("wOFF"), sig("wOF2"):
		i.Type = "font"
	case sig("[Desktop Entry]"), sig("[InternetShortcut]"):
		i.Type = "yrl"
	case strings.HasPrefix(i.Detected, "text/html"):
		i.Type = "web"
	case utf8.Valid(b) && !bytes.Contains(b, []byte{0}):
		i.Type = "txt"
		switch i.Hint {
		case "cfg", "src", "web", "run", "yrl":
			i.Type = i.Hint
		}
		if bytes.HasPrefix(bytes.TrimSpace(b), []byte("<svg")) {
			i.Type = "art"
		}
	default:
		i.Type = "tim"
	}
	i.Mismatch = i.Hint != "" && i.Hint != i.Type
	if i.Route != "blocked" {
		switch i.Type {
		case "pak":
			i.Route = "unifa"
		case "app":
			i.Route = "installer"
		case "tim":
			i.Route = "unknown"
		case "run", "lau":
			i.Route = "consent"
		}
	}
	if ext(p) != i.Type {
		switch i.Type {
		case "run", "lau":
			i.Conversion = "ask"
		case "app", "yrl":
			i.Conversion = "auto-on-import"
		}
	}
	if i.Mismatch && i.Route != "blocked" {
		i.Route = "review"
	}
	i.HiddenSuffix = set("yrl look tim app fold")[ext(p)] && !i.Mismatch
	return i, nil
}
