// Package unifa provides a read-only Linux file browser for embedded desktops.
package unifa

import (
	"bytes"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"syscall"
	"unicode"
	"unicode/utf8"
)

const MaxEntries = 20000
const PreviewBytes = 32768

type Row struct{ Kind, Label string }
type Browser struct {
	Root             string
	Hidden           bool
	Query            string
	Rows             []Row
	Selected, Offset int
	Message          string
	parts            []string
	names            []string
	preview          string
	history          []int
}

func (b *Browser) Path() string {
	p := filepath.Join(b.Root, filepath.Join(b.parts...))
	if b.preview != "" {
		p = filepath.Join(p, b.preview)
	}
	return display(p)
}
func display(s string) string {
	return strings.Map(func(r rune) rune {
		if !unicode.IsPrint(r) {
			return '�'
		}
		return r
	}, s)
}

func natural(a, b string) bool {
	x, y := strings.ToLower(a), strings.ToLower(b)
	for len(x) > 0 && len(y) > 0 {
		if x[0] >= '0' && x[0] <= '9' && y[0] >= '0' && y[0] <= '9' {
			i, j := 0, 0
			for i < len(x) && x[i] >= '0' && x[i] <= '9' {
				i++
			}
			for j < len(y) && y[j] >= '0' && y[j] <= '9' {
				j++
			}
			u, v := strings.TrimLeft(x[:i], "0"), strings.TrimLeft(y[:j], "0")
			if len(u) != len(v) {
				return len(u) < len(v)
			}
			if u != v {
				return u < v
			}
			x, y = x[i:], y[j:]
		} else {
			if x[0] != y[0] {
				return x[0] < y[0]
			}
			x, y = x[1:], y[1:]
		}
	}
	if x == y {
		return a < b
	}
	return x < y
}

// Walk one component at a time. Never reopen a selected file by its display label.
func (b *Browser) open(name string) (*os.File, error) {
	flags := syscall.O_RDONLY | syscall.O_NOFOLLOW | syscall.O_CLOEXEC | syscall.O_NONBLOCK
	fd, err := syscall.Open(b.Root, flags|syscall.O_DIRECTORY, 0)
	if err != nil {
		return nil, err
	}
	for _, part := range b.parts {
		next, e := syscall.Openat(fd, part, flags|syscall.O_DIRECTORY, 0)
		syscall.Close(fd)
		if e != nil {
			return nil, e
		}
		fd = next
	}
	if name != "" {
		// Pin the inode before opening it for reading, including during replacement.
		const oPath = 0x200000
		pin, e := syscall.Openat(fd, name, oPath|syscall.O_NOFOLLOW|syscall.O_CLOEXEC, 0)
		syscall.Close(fd)
		if e != nil {
			return nil, e
		}
		defer syscall.Close(pin)
		var st syscall.Stat_t
		if syscall.Fstat(pin, &st) != nil || st.Mode&syscall.S_IFMT != syscall.S_IFREG || st.Nlink != 1 {
			return nil, os.ErrPermission
		}
		return os.Open(fmt.Sprintf("/proc/self/fd/%d", pin))
	}
	return os.NewFile(uintptr(fd), b.Path()), nil
}

func (b *Browser) Refresh() {
	b.history = b.history[:len(b.parts)]
	b.Rows = nil
	b.names = nil
	b.preview = ""
	b.Message = ""
	b.Selected = 0
	b.Offset = 0
	f, e := b.open("")
	if e != nil {
		b.Message = "DIRECTORY UNAVAILABLE"
		return
	}
	defer f.Close()
	entries, e := f.ReadDir(MaxEntries + 1)
	if e != nil && e != io.EOF {
		b.Message = "READ ERROR"
		return
	}
	if len(entries) > MaxEntries {
		b.Message = "PARTIAL LIST"
		entries = entries[:MaxEntries]
	}
	q := strings.ToLower(b.Query)
	type item struct{ name, kind string }
	items := make([]item, 0, len(entries))
	for _, d := range entries {
		n := d.Name()
		if len(b.parts) == 0 && n == "iommu" || !b.Hidden && strings.HasPrefix(n, ".") || !strings.Contains(strings.ToLower(n), q) {
			continue
		}
		k := "FILE"
		switch {
		case d.IsDir():
			k = "FOLD"
		case !d.Type().IsRegular():
			k = "SKIP"
		case strings.EqualFold(filepath.Ext(n), ".app"):
			k = "APP"
		case strings.EqualFold(filepath.Ext(n), ".pak"):
			k = "PAK"
		}
		items = append(items, item{n, k})
	}
	sort.Slice(items, func(i, j int) bool {
		x, y := items[i], items[j]
		if (x.kind == "FOLD") != (y.kind == "FOLD") {
			return x.kind == "FOLD"
		}
		return natural(x.name, y.name)
	})
	for _, v := range items {
		b.names = append(b.names, v.name)
		b.Rows = append(b.Rows, Row{v.kind, display(v.name)})
	}
	if len(b.Rows) == 0 && b.Message == "" {
		b.Message = "EMPTY"
	}
}

func (b *Browser) Move(delta, visible int) {
	b.Selected = max(0, min(len(b.Rows)-1, b.Selected+delta))
	b.Offset = max(0, min(b.Selected, max(b.Offset, b.Selected-max(1, visible)+1)))
}
func (b *Browser) Back(visible int) {
	if b.preview == "" {
		if len(b.parts) == 0 {
			b.Refresh()
			return
		}
		b.parts = b.parts[:len(b.parts)-1]
	}
	i := b.history[len(b.history)-1]
	b.history = b.history[:len(b.history)-1]
	b.Refresh()
	b.Move(i, visible)
}
func (b *Browser) Enter() {
	if b.preview != "" || b.Selected < 0 || b.Selected >= len(b.names) {
		return
	}
	n := b.names[b.Selected]
	switch b.Rows[b.Selected].Kind {
	case "SKIP":
		b.Message = "SPECIAL FILE OR LINK"
		return
	case "APP":
		b.Message = "INSTALLER ONLY"
		return
	case "FOLD":
		b.history = append(b.history, b.Selected)
		b.parts = append(b.parts, n)
		b.Refresh()
		return
	}
	f, e := b.open(n)
	if e != nil {
		b.Message = "FILE UNAVAILABLE"
		return
	}
	defer f.Close()
	data, e := io.ReadAll(io.LimitReader(f, PreviewBytes+1))
	if e != nil {
		b.Message = "READ ERROR"
		return
	}
	b.history = append(b.history, b.Selected)
	b.preview = n
	b.Rows = nil
	b.Selected = 0
	b.Offset = 0
	b.Message = "READ ONLY"
	if len(data) > PreviewBytes {
		data = data[:PreviewBytes]
		b.Message = "FIRST 32 KIB"
		// A text preview can end in the middle of a UTF-8 rune.
		start := len(data) - 1
		for start > len(data)-utf8.UTFMax && !utf8.RuneStart(data[start]) {
			start--
		}
		if !utf8.FullRune(data[start:]) && utf8.Valid(data[:start]) {
			data = data[:start]
		}
	}
	if utf8.Valid(data) && bytes.IndexByte(data, 0) < 0 {
		for _, line := range strings.Split(strings.ReplaceAll(string(data), "\r\n", "\n"), "\n") {
			r := []rune(display(strings.ReplaceAll(line, "\t", "    ")))
			for {
				count := min(32, len(r))
				b.Rows = append(b.Rows, Row{"", string(r[:count])})
				r = r[count:]
				if len(r) == 0 {
					break
				}
			}
		}
	} else {
		for i := 0; i < len(data); i += 8 {
			b.Rows = append(b.Rows, Row{fmt.Sprintf("%04X", i), fmt.Sprintf("% X", data[i:min(i+8, len(data))])})
		}
	}
}
