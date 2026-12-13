package main

import (
	"archive/tar"
	"archive/zip"
	"bytes"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func must(t *testing.T, e error) {
	t.Helper()
	if e != nil {
		t.Fatal(e)
	}
}
func setup(t *testing.T) (*Manager, string) {
	t.Helper()
	d := t.TempDir()
	m, e := start(d)
	must(t, e)
	t.Cleanup(m.close)
	return m, d + "/"
}
func put(t *testing.T, p, s string) { t.Helper(); must(t, os.WriteFile(p, []byte(s), 0600)) }
func get(t *testing.T, p string) string {
	t.Helper()
	b, e := os.ReadFile(p)
	must(t, e)
	return string(b)
}
func reject(t *testing.T, e error) {
	t.Helper()
	if e == nil {
		t.Fatal("expected rejection")
	}
}
func TestPersistence(t *testing.T) {
	m, d := setup(t)
	put(t, d+"a", "one")
	must(t, m.run([]string{"inspect", "a"}))
	k, e := m.identity("a")
	must(t, e)
	uid := m.state.IDs[k]
	must(t, m.change("move", []string{"a", "b"}))
	must(t, m.change("trash", []string{"b"}))
	m.close()
	m, e = start(d)
	must(t, e)
	defer m.close()
	if len(m.state.Trash) != 1 {
		t.Fatal(m.state)
	}
	for n := range m.state.Trash {
		must(t, m.change("restore", []string{n}))
	}
	k, e = m.identity("b")
	must(t, e)
	if uid == "" || uid != m.state.IDs[k] {
		t.Fatal("id changed")
	}
	for range 3 {
		must(t, m.change("undo", nil))
	}
	if get(t, d+"a") != "one" {
		t.Fatal()
	}
	for range 3 {
		must(t, m.change("redo", nil))
	}
	if get(t, d+"b") != "one" {
		t.Fatal()
	}
}
func TestConflict(t *testing.T) {
	m, d := setup(t)
	put(t, d+"a", "a")
	put(t, d+"b", "b")
	for _, op := range []string{"copy", "move"} {
		reject(t, m.change(op, []string{"a", "b"}))
	}
	if get(t, d+"b") != "b" || get(t, d+"a") != "a" {
		t.Fatal()
	}
	must(t, m.change("copy", []string{"a", "copy"}))
	must(t, m.change("undo", nil))
	put(t, d+"copy", "new")
	reject(t, m.change("redo", nil))
	if get(t, d+"copy") != "new" {
		t.Fatal()
	}
}
func TestFolderCopy(t *testing.T) {
	m, d := setup(t)
	must(t, m.change("mkdir", []string{"one"}))
	put(t, d+"one/t", "ok")
	must(t, m.change("copy", []string{"one", "two"}))
	if get(t, d+"two/t") != "ok" {
		t.Fatal()
	}
	must(t, os.Symlink("../two", d+"one/link"))
	reject(t, m.change("copy", []string{"one", "three"}))
	_, e := os.Stat(d + "three")
	reject(t, e)
}
func TestIsolation(t *testing.T) {
	m, d := setup(t)
	must(t, os.Mkdir(d+"System", 0700))
	put(t, d+"System/private", "secret")
	must(t, os.Symlink("System", d+"alias"))
	must(t, os.Link(d+"System/private", d+"hard"))
	must(t, unix.Mkfifo(d+"pipe", 0600))
	put(t, d+"bad.dax", "restricted")
	put(t, d+"user", "ok")
	for _, p := range []string{"System/private", "alias/private", "hard", "pipe", "bad.dax", "../a", "/etc", "x/../user", ".unifa/state"} {
		_, e := m.open(p)
		reject(t, e)
	}
	for k := range system {
		reject(t, m.change("move", []string{"user", "new." + k}))
	}
	must(t, m.index(true))
	s := get(t, d+".unifa/index")
	if strings.Contains(s, "secret") || !strings.Contains(s, "user") {
		t.Fatal(s)
	}
	must(t, m.change("protect", []string{"user"}))
	reject(t, m.change("trash", []string{"user"}))
	must(t, m.index(true))
	if get(t, d+".unifa/index") != "" {
		t.Fatal()
	}
}
func TestVersions(t *testing.T) {
	m, d := setup(t)
	for _, s := range []string{"first", "middle", "last"} {
		put(t, d+"a", s)
		must(t, m.change("snapshot", []string{"a"}))
	}
	for k, v := range map[string]string{"original": "first", "latest": "last"} {
		must(t, m.change("recover", []string{"a", k, k}))
		if get(t, d+k) != v {
			t.Fatal()
		}
	}
	must(t, os.Truncate(d+"a", 17<<20))
	reject(t, m.change("snapshot", []string{"a"}))
}
func TestRoutes(t *testing.T) {
	m, d := setup(t)
	if len(user) != 24 || len(system) != 10 {
		t.Fatal()
	}
	for _, v := range [][4]string{{"x.txt", "\x89PNG\r\n\x1a\n", "art", "review"}, {"a.sh", "#!/bin/sh", "run", "consent"}, {"a.desktop", "[Desktop Entry]", "yrl", "soot"}, {"b.pdf", "%PDF-1.6", "txt", "soot"}, {"z", "\x00\x01", "tim", "unknown"}} {
		put(t, d+v[0], v[1])
		f, e := m.open(v[0])
		must(t, e)
		i, e := inspect(f, v[0])
		f.Close()
		must(t, e)
		if i.Type != v[2] || i.Route != v[3] {
			t.Fatal(i)
		}
	}
}
func makeZip(t *testing.T, p, n string, b []byte) {
	var buf bytes.Buffer
	z := zip.NewWriter(&buf)
	w, e := z.Create(n)
	must(t, e)
	_, e = w.Write(b)
	must(t, e)
	must(t, z.Close())
	put(t, p, buf.String())
}
func TestArchives(t *testing.T) {
	m, d := setup(t)
	for _, n := range []string{"../bad", "/abs", "a\\..\\b", "System/test", "a.dax"} {
		makeZip(t, d+"z", n, nil)
		reject(t, m.run([]string{"check", "z"}))
	}
	makeZip(t, d+"z", "bomb", make([]byte, 3<<20))
	reject(t, m.run([]string{"check", "z"}))
	makeZip(t, d+"z", "ok", []byte("hello"))
	must(t, m.run([]string{"extract", "z", "ok", "saved"}))
	if get(t, d+"saved") != "hello" {
		t.Fatal()
	}
	reject(t, m.run([]string{"extract", "z", "ok", "saved"}))
	b := []byte(get(t, d+"z"))
	b[33] ^= 255
	put(t, d+"z", string(b))
	reject(t, m.run([]string{"extract", "z", "ok", "broken"}))
	_, e := os.Stat(d + "broken")
	reject(t, e)
}
func TestTar(t *testing.T) {
	m, d := setup(t)
	var b bytes.Buffer
	w := tar.NewWriter(&b)
	must(t, w.WriteHeader(&tar.Header{Name: "item", Size: 2, Mode: 0600}))
	_, e := io.WriteString(w, "ok")
	must(t, e)
	must(t, w.Close())
	put(t, d+"a.tar", b.String())
	must(t, m.run([]string{"extract", "a.tar", "item", "b"}))
	if get(t, d+"b") != "ok" {
		t.Fatal()
	}
}
func TestIndex(t *testing.T) {
	m, d := setup(t)
	for _, n := range []string{"a.txt", "b.txt"} {
		put(t, d+n, "Unique phrase")
	}
	must(t, m.index(false))
	if strings.Contains(get(t, d+".unifa/index"), "phrase") {
		t.Fatal()
	}
	must(t, m.index(true))
	if !strings.Contains(get(t, d+".unifa/index"), "phrase") {
		t.Fatal()
	}
	must(t, m.duplicates())
	files, e := filepath.Glob(d + ".unifa/dup-*")
	must(t, e)
	if len(files) != 0 {
		t.Fatal()
	}
	if !matches(entry{Type: "art", Modified: time.Date(2026, 7, 10, 12, 0, 0, 0, time.Local).UnixNano()}, "фотографии за прошлое лето", time.Date(2026, 12, 10, 12, 0, 0, 0, time.Local)) {
		t.Fatal()
	}
}

func TestCrashRecovery(t *testing.T) {
	m, d := setup(t)
	put(t, d+"a", "data")
	k, e := m.identity("a")
	must(t, e)
	m.state.Pending = &Action{Op: "trash", From: "a", To: ".unifa/trash-test", Key: k}
	must(t, m.save())
	must(t, os.Rename(d+"a", d+".unifa/trash-test"))
	m.close()
	n, e := start(d)
	must(t, e)
	defer n.close()
	must(t, n.change("restore", []string{"trash-test"}))
	if get(t, d+"a") != "data" {
		t.Fatal()
	}
}
