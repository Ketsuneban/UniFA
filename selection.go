package main

import (
	"archive/zip"
	"encoding/json"
	"errors"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"path"
	"strings"
	"unicode"
	"unicode/utf8"
)

// Selection keys are hints from a previous listing. Open the object under
// policy first, then compare the key of that descriptor, never just the name.
func (m *Manager) selected(op string, args []string) error {
	expected := args[len(args)-1]
	if expected == "" {
		return denied
	}
	return m.changeSelected(op, args[:len(args)-1], expected)
}

func (m *Manager) annotate(p, expected, raw string) error {
	if p == "." || !m.allowed(p) || expected == "" || len(raw) > 8192 || !utf8.ValidString(raw) {
		return denied
	}
	k, e := m.identity(p)
	if e != nil || k != expected {
		return denied
	}
	var v struct {
		Favorite    bool
		Tags        []string
		Color, Note string
	}
	d := json.NewDecoder(strings.NewReader(raw))
	d.DisallowUnknownFields()
	if d.Decode(&v) != nil || d.Decode(new(any)) != io.EOF || len(v.Tags) > 12 || len(v.Note) > 2048 ||
		strings.IndexFunc(v.Note, func(r rune) bool { return unicode.IsControl(r) && r != '\n' && r != '\t' }) >= 0 {
		return denied
	}
	switch v.Color {
	case "", "red", "amber", "green", "blue", "violet":
	default:
		return denied
	}
	seen := map[string]bool{}
	for i, t := range v.Tags {
		t = strings.TrimSpace(t)
		lower := strings.ToLower(t)
		if t == "" || len(t) > 96 || strings.Contains(t, ",") || strings.IndexFunc(t, unicode.IsControl) >= 0 || seen[lower] {
			return denied
		}
		seen[lower] = true
		v.Tags[i] = t
	}
	if m.state.Marks == nil {
		m.state.Marks = map[string]Mark{}
	}
	if !v.Favorite && len(v.Tags) == 0 && v.Color == "" && v.Note == "" {
		delete(m.state.Marks, k)
	} else {
		m.state.Marks[k] = Mark{Favorite: v.Favorite, Tag: strings.Join(v.Tags, ", "), Tags: v.Tags, Color: v.Color, Note: v.Note}
	}
	return m.save()
}
func (v Mark) hasTag(tag string) bool {
	if len(v.Tags) == 0 {
		return strings.EqualFold(tag, v.Tag)
	}
	for _, t := range v.Tags {
		if strings.EqualFold(tag, t) {
			return true
		}
	}
	return false
}

type packer struct {
	m      *Manager
	writer *zip.Writer
	seen   map[string]bool
	total  int64
	dirs   int
}

// Unlike the search walker, this traversal must fail on an unreadable child.
// A successful archive includes empty directories and all selected descendants.
func (a *packer) add(src, name, expected string, depth int) error {
	if depth >= 64 || len(a.seen) >= maxFiles || !safeName(name) || a.seen[name] {
		return unsafeArchive
	}
	if e := a.m.cancelled(); e != nil {
		return e
	}
	a.seen[name] = true
	f, e := a.m.open(src)
	if e != nil {
		return e
	}
	defer f.Close()
	k := key(f)
	if k == "" || expected != "" && expected != k {
		return denied
	}
	st, e := f.Stat()
	if e != nil {
		return e
	}
	h := &zip.FileHeader{Name: name, Method: zip.Store, Modified: st.ModTime()}
	if st.IsDir() {
		a.dirs++
		if a.dirs >= maxFiles {
			return unsafeArchive
		}
		h.Name += "/"
		h.SetMode(os.ModeDir | 0700)
		if _, e = a.writer.CreateHeader(h); e != nil {
			return e
		}
		for {
			names, err := f.Readdirnames(128)
			if err == io.EOF {
				break
			}
			if err != nil {
				return err
			}
			for _, n := range names {
				if err = a.add(path.Join(src, n), path.Join(name, n), "", depth+1); err != nil {
					return err
				}
			}
		}
	} else {
		if !st.Mode().IsRegular() || st.Size() > maxMember || a.total > maxArchive-st.Size() {
			return denied
		}
		a.total += st.Size()
		if e = a.m.available(st.Size() + 4096); e != nil {
			return e
		}
		h.SetMode(0600)
		dst, err := a.writer.CreateHeader(h)
		if err != nil {
			return err
		}
		if _, e = io.CopyN(dst, &meter{a.m, f}, st.Size()); e != nil {
			return e
		}
	}
	after, e := f.Stat()
	now, err := a.m.identity(src)
	if e != nil || err != nil || now != k || after.Size() != st.Size() || !after.ModTime().Equal(st.ModTime()) {
		return errors.New("source changed")
	}
	return nil
}

// Prepare personal locations without polluting undo history. Refuse aliases,
// submounts, file collisions and hidden locations instead of replacing them.
func (m *Manager) home() error {
	for _, name := range []string{"Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "Apps"} {
		if !m.allowed(name) {
			continue
		}
		e := unix.Mkdirat(fd(m.root), name, 0700)
		if e != nil && !errors.Is(e, unix.EEXIST) {
			return e
		}
		f, err := at(m.root, name, unix.O_DIRECTORY, 0)
		if err != nil {
			continue
		}
		f.Close()
		if err = m.emit(map[string]string{"Path": name}); err != nil {
			return err
		}
	}
	return m.root.Sync()
}
