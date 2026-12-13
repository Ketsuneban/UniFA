package unifa

import (
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
)

func must(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}
func TestFolders(t *testing.T) {
	b := Browser{Root: t.TempDir()}
	for _, name := range []string{"iommu", "Photos", "Видео"} {
		must(t, os.Mkdir(filepath.Join(b.Root, name), 0700))
	}
	for _, name := range []string{"pic10", "pic2", ".hide", "pic1", "sample.fold"} {
		must(t, os.WriteFile(filepath.Join(b.Root, name), nil, 0600))
	}
	b.Refresh()
	if len(b.Rows) != 6 || b.Rows[0].Kind != "FOLD" || b.Rows[3].Label != "pic2" || b.Rows[5].Kind != "FILE" {
		t.Fatal(b.Rows)
	}
	b.Move(1, 1)
	b.Enter()
	if b.Message != "EMPTY" {
		t.Fatal(b)
	}
	b.Back(1)
	if b.Offset != 1 || b.Selected != 1 {
		t.Fatal(b)
	}
	b.Hidden = true
	b.Refresh()
	if len(b.Rows) != 7 {
		t.Fatal(b.Rows)
	}
	b.Query = "PIC"
	b.Refresh()
	if len(b.Rows) != 3 {
		t.Fatal(b.Rows)
	}
}
func TestPreview(t *testing.T) {
	b := Browser{Root: t.TempDir()}
	for _, tc := range []struct{ name, data, label string }{
		{"note", "Привет\r\nмир", "Привет"}, {"bytes", "\x00\xff", "00 FF"}, {"large", strings.Repeat("x", PreviewBytes+1), strings.Repeat("x", 32)}, {"empty", "", ""},
	} {
		path := filepath.Join(b.Root, tc.name)
		must(t, os.WriteFile(path, []byte(tc.data), 0600))
		b.Refresh()
		b.Enter()
		if b.Rows[0].Label != tc.label || b.Path() != path {
			t.Fatal(tc.name, b.Rows[0])
		}
		if tc.name == "large" && (len(b.Rows) != 1024 || b.Message != "FIRST 32 KIB") {
			t.Fatal(len(b.Rows))
		}
		b.Move(50000, 2)
		b.Enter()
		b.Back(2)
		if b.Path() != b.Root || b.Selected != 0 {
			t.Fatal(b)
		}
		must(t, os.Remove(path))
	}
}
func TestReplacement(t *testing.T) {
	b := Browser{Root: t.TempDir()}
	target := filepath.Join(t.TempDir(), "private")
	must(t, os.WriteFile(target, []byte("private"), 0600))
	p := filepath.Join(b.Root, "doc")
	for _, create := range []func() error{func() error { return os.Symlink(target, p) }, func() error { return os.Link(target, p) }, func() error { return syscall.Mkfifo(p, 0600) }} {
		must(t, os.WriteFile(p, nil, 0600))
		b.Refresh()
		must(t, os.Remove(p))
		must(t, create())
		b.Enter()
		if b.Message != "FILE UNAVAILABLE" || b.preview != "" {
			t.Fatal(b)
		}
		must(t, os.Remove(p))
	}
	must(t, os.Mkdir(p, 0700))
	b.Refresh()
	must(t, os.Remove(p))
	must(t, os.Symlink(filepath.Dir(target), p))
	b.Enter()
	if len(b.Rows) != 0 || b.Message != "DIRECTORY UNAVAILABLE" {
		t.Fatal(b)
	}
	b.Back(1)
	b.Enter()
	if b.Rows[0].Kind != "SKIP" {
		t.Fatal(b)
	}
}
func TestRefreshHistory(t *testing.T) {
	b := Browser{Root: t.TempDir()}
	p := filepath.Join(b.Root, "dir")
	must(t, os.Mkdir(p, 0700))
	for _, n := range []string{"a.app", "b.pak"} {
		must(t, os.WriteFile(filepath.Join(p, n), nil, 0600))
	}
	b.Refresh()
	b.Enter()
	b.Enter()
	if b.Message != "INSTALLER ONLY" {
		t.Fatal(b)
	}
	b.Move(1, 1)
	b.Enter()
	b.Refresh()
	b.Back(1)
	if len(b.history) != 0 || b.Path() != b.Root {
		t.Fatal(b)
	}
}

func TestCutRune(t *testing.T) {
	b := Browser{Root: t.TempDir()}
	must(t, os.WriteFile(filepath.Join(b.Root, "text"), []byte(strings.Repeat("x", PreviewBytes-1)+"я"), 0600))
	b.Refresh()
	b.Enter()
	if b.Rows[0].Kind != "" || len(b.Rows) != 1024 {
		t.Fatal(b.Rows[0])
	}
}
