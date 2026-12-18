package main

import (
	"archive/zip"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path"
	"strings"
	"time"
	"unicode/utf8"

	"golang.org/x/sys/unix"
)

var skipBranch = errors.New("skip branch")
var endPage = errors.New("end page")

type filters struct {
	Query, Mode, Type, Extension, Tag string
	Min, Max, Since, Before           int64
	Recursive, Hidden, Favorite       bool
	Offset, Limit                     int
}

// Page in walk order. Searches read only visible metadata, never the text index.
func (m *Manager) query(dir string, q filters) error {
	if q.Mode != "exact" && q.Mode != "smart" || len(q.Query) > 1024 || q.Offset < 0 || q.Offset > 1000000 ||
		q.Limit < 1 || q.Limit > 500 || q.Min < 0 || q.Max < 0 || q.Max != 0 && q.Max < q.Min ||
		q.Before != 0 && q.Since >= q.Before {
		return errors.New("invalid search bounds")
	}
	now := time.Now()
	count := 0
	err := m.walk(dir, 0, q.Recursive, func(v entry, _ *os.File) error {
		name := path.Base(v.Path)
		if !q.Hidden && strings.HasPrefix(name, ".") {
			return skipBranch
		}
		mark := m.state.Marks[v.Key]
		if q.Favorite && !mark.Favorite || q.Tag != "" && !strings.EqualFold(mark.Tag, q.Tag) ||
			q.Type != "" && q.Type != v.Type || q.Extension != "" && (v.Type == "fold" || !strings.EqualFold(ext(name), strings.TrimPrefix(q.Extension, "."))) ||
			q.Since != 0 && v.Modified < q.Since || q.Before != 0 && v.Modified >= q.Before ||
			(q.Min != 0 || q.Max != 0) && (v.Type == "fold" || v.Size < q.Min || q.Max != 0 && v.Size > q.Max) {
			return nil
		}
		if q.Mode == "exact" {
			if !strings.Contains(name, q.Query) {
				return nil
			}
		} else if !matches(v, q.Query, now) {
			return nil
		}
		count++
		if count <= q.Offset {
			return nil
		}
		if count > q.Offset+q.Limit {
			return endPage
		}
		return m.emit(struct {
			entry
			Mark
		}{v, mark})
	})
	if err != nil && err != endPage {
		return err
	}
	return m.emit(struct{ More bool }{err == endPage})
}

type sourceRef struct{ Path, Key string }

// A ZIP contains only explicitly selected regular files from one directory.
// STORE keeps the output readable under UniFA's decompression-ratio policy.
func (m *Manager) pack(to string, sources []sourceRef) error {
	if !m.allowed(to) || (ext(to) != "zip" && ext(to) != "pak") || len(sources) < 1 || len(sources) > 256 {
		return denied
	}
	seen := map[string]bool{}
	tmp := "tmp-" + id()
	out, err := at(m.store, tmp, unix.O_CREAT|unix.O_EXCL|unix.O_RDWR, 0600)
	if err != nil {
		return err
	}
	defer out.Close()
	defer unix.Unlinkat(fd(m.store), tmp, 0)
	writer := zip.NewWriter(out)
	if ext(to) == "pak" {
		if e := writer.SetComment("IOMMU-PAK/1 ZIP-STORE"); e != nil {
			return e
		}
	}
	var total int64
	for _, src := range sources {
		name := path.Base(src.Path)
		if path.Dir(src.Path) != path.Dir(to) || !safeName(name) || seen[name] || src.Key == "" || src.Path == to {
			return denied
		}
		seen[name] = true
		if err := func() error {
			f, e := m.open(src.Path)
			if e != nil {
				return e
			}
			defer f.Close()
			st, e := f.Stat()
			if e != nil {
				return e
			}
			total += st.Size()
			if !st.Mode().IsRegular() || key(f) != src.Key || st.Size() > maxMember || total > maxArchive {
				return denied
			}
			if e = m.available(st.Size() + 4096); e != nil {
				return e
			}
			h := &zip.FileHeader{Name: name, Method: zip.Store, Modified: st.ModTime()}
			h.SetMode(0600)
			dst, e := writer.CreateHeader(h)
			if e != nil {
				return e
			}
			if _, e = io.CopyN(dst, f, st.Size()); e != nil {
				return e
			}
			after, e := f.Stat()
			if e != nil || after.Size() != st.Size() || !after.ModTime().Equal(st.ModTime()) {
				return errors.New("source changed")
			}
			return nil
		}(); err != nil {
			return err
		}
	}
	if err = writer.Close(); err != nil {
		return err
	}
	if _, err = out.Seek(0, 0); err != nil {
		return err
	}
	if err = m.publish(to, out); err != nil {
		return err
	}
	return m.created("pack", to)
}

func (m *Manager) workspace(op string, args []string) error {
	switch op {
	case "template":
		return m.createTemplate(args[0], args[1])
	case "restore-as":
		token, to := args[0], args[1]
		old, ok := m.state.Trash[token]
		if !ok || old.Key == "" || !m.internal(old.To) || path.Base(old.To) != token || !m.allowed(old.From) || to == "." || !m.allowed(to) {
			return denied
		}
		a := Action{Op: "restore", From: old.To, To: to, Key: old.Key}
		if err := m.relocate(a); err != nil {
			return err
		}
		return m.record(a)
	case "versions":
		return m.versions(args[0])
	}
	if op == "rename-if" {
		from, to, k := args[0], args[1], args[2]
		if from == "." || to == "." || k == "" || !m.allowed(from) || !m.allowed(to) || path.Dir(from) != path.Dir(to) {
			return denied
		}
		action := Action{Op: "move", From: from, To: to, Key: k}
		if e := m.relocate(action); e != nil {
			return e
		}
		return m.record(action)
	}
	raw := args[1]
	if len(raw) > 65536 || !utf8.ValidString(raw) {
		return denied
	}
	dec := json.NewDecoder(strings.NewReader(raw))
	dec.DisallowUnknownFields()
	if op == "query" {
		var q filters
		if dec.Decode(&q) != nil || dec.Decode(new(any)) != io.EOF {
			return denied
		}
		return m.query(args[0], q)
	}
	var sources []sourceRef
	if dec.Decode(&sources) != nil || dec.Decode(new(any)) != io.EOF {
		return denied
	}
	return m.pack(args[0], sources)
}

func (m *Manager) versions(p string) error {
	if !m.allowed(p) || p == "." {
		return denied
	}
	k, e := m.identity(p)
	if e != nil {
		return e
	}
	uid := m.state.IDs[k]
	if uid == "" {
		return nil
	}
	if len(uid) != 32 || strings.Trim(uid, "0123456789abcdef") != "" {
		return denied
	}
	for _, name := range []string{"original", "latest"} {
		f, e := at(m.store, uid+"-"+name, unix.O_RDONLY, 0)
		if errors.Is(e, unix.ENOENT) {
			continue
		}
		if e != nil {
			return e
		}
		st, e := f.Stat()
		f.Close()
		if e != nil || !st.Mode().IsRegular() {
			return denied
		}
		if e = m.emit(struct {
			Name           string
			Size, Modified int64
		}{name, st.Size(), st.ModTime().UnixNano()}); e != nil {
			return e
		}
	}
	return nil
}

// Fixed templates are data, never shell commands or importable scripts.
func (m *Manager) createTemplate(to, kind string) error {
	choices := map[string][]string{
		"project": {"Documents", "Sources", "Resources", "Export"},
		"media":   {"Images", "Video", "Audio", "Export"},
		"study":   {"Notes", "Materials", "Assignments", "Archive"},
	}
	names, ok := choices[kind]
	if !ok {
		return denied
	}
	if e := m.stageTree(to, func(target *Manager) error {
		for _, name := range names {
			if !m.allowed(path.Join(to, name)) {
				return denied
			}
			if e := unix.Mkdirat(fd(target.root), name, 0700); e != nil {
				return e
			}
		}
		return nil
	}); e != nil {
		return e
	}
	return m.created("template", to)
}
