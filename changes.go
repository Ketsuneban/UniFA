package main

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"path"
	"strings"
	"time"
)

func digest(f io.Reader) (string, error) {
	h := sha256.New()
	_, e := io.CopyBuffer(h, f, make([]byte, 128<<10))
	return fmt.Sprintf("%x", h.Sum(nil)), e
}
func (m *Manager) parent(p string) (*os.File, error) {
	if !m.allowed(p) || p == "." {
		return nil, denied
	}
	return at(m.root, path.Dir(p), unix.O_DIRECTORY, 0)
}
func (m *Manager) publish(to string, r io.Reader) error {
	dir, e := m.parent(to)
	if e != nil {
		return e
	}
	defer dir.Close()
	var before os.FileInfo
	if f, ok := r.(*os.File); ok {
		info, err := f.Stat()
		if err != nil {
			return err
		}
		before = info
		if err = m.available(info.Size()); err != nil {
			return err
		}
	}
	tmp := "tmp-" + id()
	out, e := at(m.store, tmp, unix.O_CREAT|unix.O_EXCL|unix.O_RDWR, 0600)
	if e != nil {
		return e
	}
	defer out.Close()
	defer unix.Unlinkat(fd(m.store), tmp, 0)
	h := sha256.New()
	if _, e = io.CopyBuffer(io.MultiWriter(out, h), &meter{m, r}, make([]byte, 128<<10)); e != nil {
		return e
	}
	if e = out.Sync(); e != nil {
		return e
	}
	if _, e = out.Seek(0, 0); e != nil {
		return e
	}
	got, e := digest(&meter{&Manager{ctx: m.ctx, gate: m.gate}, out})
	if e != nil {
		return e
	}
	if got != fmt.Sprintf("%x", h.Sum(nil)) {
		return errors.New("copy verification failed")
	}
	if before != nil {
		after, err := r.(*os.File).Stat()
		if err != nil || after.Size() != before.Size() || !after.ModTime().Equal(before.ModTime()) {
			return errors.New("source changed")
		}
	}
	if e = m.beforePublish(to, dir); e != nil {
		return e
	}
	if e = unix.Renameat2(fd(m.store), tmp, fd(dir), path.Base(to), unix.RENAME_NOREPLACE); e != nil {
		return e
	}
	return dir.Sync()
}
func (m *Manager) internal(p string) bool {
	return strings.HasPrefix(p, private+"/trash-") && path.Dir(p) == private
}
func (m *Manager) location(p string) (*os.File, error) {
	if m.internal(p) {
		return at(m.store, ".", unix.O_DIRECTORY, 0)
	}
	return m.parent(p)
}
func (m *Manager) identity(p string) (string, error) {
	var f *os.File
	var e error
	if m.internal(p) {
		f, e = at(m.store, path.Base(p), unix.O_PATH, 0)
	} else {
		f, e = m.open(p)
	}
	if e != nil {
		return "", e
	}
	defer f.Close()
	k := key(f)
	if k == "" {
		return "", denied
	}
	return k, nil
}
func (m *Manager) relocate(a Action) error {
	for k := range m.state.Protected {
		if strings.HasPrefix(k, a.From+"/") || strings.HasPrefix(k, a.To+"/") {
			return denied
		}
	}
	src, e := m.location(a.From)
	if e != nil {
		return e
	}
	defer src.Close()
	dst, e := m.location(a.To)
	if e != nil {
		return e
	}
	defer dst.Close()
	k, e := m.identity(a.From)
	if e != nil {
		return e
	}
	if k != a.Key {
		return errors.New("object changed")
	}
	m.state.Pending = &a
	if e = m.save(); e != nil {
		return e
	}
	m.state.Pending = nil
	if e = m.sameParent(a.From, src); e != nil {
		return errors.Join(e, m.save())
	}
	if e = m.sameParent(a.To, dst); e != nil {
		return errors.Join(e, m.save())
	}
	if now, err := m.identity(a.From); err != nil || now != a.Key {
		return errors.Join(denied, m.save())
	}
	if e = unix.Renameat2(fd(src), path.Base(a.From), fd(dst), path.Base(a.To), unix.RENAME_NOREPLACE); e != nil {
		return errors.Join(e, m.save())
	}
	if m.internal(a.To) {
		m.state.Trash[path.Base(a.To)] = a
	}
	if m.internal(a.From) {
		delete(m.state.Trash, path.Base(a.From))
	}
	return errors.Join(src.Sync(), dst.Sync())
}
func (m *Manager) record(a Action) error {
	a.At = time.Now().UTC().Format(time.RFC3339Nano)
	m.state.Undo = append(m.state.Undo, a)
	m.state.Redo = nil
	if len(m.state.Undo) > 256 {
		m.state.Undo = m.state.Undo[len(m.state.Undo)-256:]
	}
	return errors.Join(m.save(), m.log(a))
}
func (m *Manager) created(op, to string) error {
	k, e := m.identity(to)
	if e != nil {
		return e
	}
	return m.record(Action{Op: op, From: private + "/trash-" + id(), To: to, Key: k})
}
func (m *Manager) change(op string, args []string) error {
	return m.changeSelected(op, args, "")
}
func (m *Manager) changeSelected(op string, args []string, expected string) error {
	if op == "undo" || op == "redo" {
		src, dst := &m.state.Undo, &m.state.Redo
		if op == "redo" {
			src, dst = dst, src
		}
		if len(*src) == 0 {
			return errors.New("empty history")
		}
		a := (*src)[len(*src)-1]
		b := a
		if op == "undo" {
			b.From, b.To = b.To, b.From
		}
		b.At = time.Now().UTC().Format(time.RFC3339Nano)
		if e := m.relocate(b); e != nil {
			return e
		}
		*src = (*src)[:len(*src)-1]
		*dst = append(*dst, a)
		b.Op = op
		return errors.Join(m.save(), m.log(b))
	}
	p := args[0]
	if op == "restore" {
		old, ok := m.state.Trash[p]
		if !ok {
			return denied
		}
		a := Action{Op: op, From: old.To, To: old.From, Key: old.Key}
		if e := m.relocate(a); e != nil {
			return e
		}
		return m.record(a)
	}
	if p == "." || !valid(p) {
		return denied
	}
	if op == "unprotect" {
		delete(m.state.Protected, p)
		return errors.Join(m.save(), m.log(Action{Op: op, From: p}))
	}
	if op == "mkdir" {
		dir, e := m.parent(p)
		if e != nil {
			return e
		}
		defer dir.Close()
		if e = unix.Mkdirat(fd(dir), path.Base(p), 0700); e != nil {
			return e
		}
		if e = dir.Sync(); e != nil {
			return e
		}
		return m.created(op, p)
	}
	f, e := m.open(p)
	if e != nil {
		return e
	}
	defer f.Close()
	k := key(f)
	if k == "" || expected != "" && k != expected {
		return denied
	}
	switch op {
	case "protect":
		m.state.Protected[p] = true
		if e = m.save(); e != nil {
			return e
		}
		if e = unix.Unlinkat(fd(m.store), "index", 0); e != nil && !errors.Is(e, unix.ENOENT) {
			return e
		}
		return m.log(Action{Op: op, From: p})
	case "snapshot", "recover":
		uid := m.state.IDs[k]
		if uid == "" {
			uid = id()
			m.state.IDs[k] = uid
			if e = m.save(); e != nil {
				return e
			}
		}
		if op == "recover" {
			if args[1] != "original" && args[1] != "latest" {
				return denied
			}
			old, e := at(m.store, uid+"-"+args[1], unix.O_RDONLY, 0)
			if e != nil {
				return e
			}
			defer old.Close()
			if e = m.publish(args[2], old); e != nil {
				return e
			}
			return m.created(op, args[2])
		}
		const limit = 16 << 20
		stat, e := f.Stat()
		if e != nil || !stat.Mode().IsRegular() || stat.Size() > limit {
			return denied
		}
		save := func(out *os.File) error {
			n, e := io.Copy(out, io.NewSectionReader(f, 0, limit+1))
			if n != stat.Size() {
				return errors.New("changed during snapshot")
			}
			return e
		}
		orig, e := at(m.store, uid+"-original", unix.O_RDONLY, 0)
		if e == nil {
			orig.Close()
		} else if errors.Is(e, unix.ENOENT) {
			if e = m.atomic(uid+"-original", save); e != nil {
				return e
			}
		} else {
			return e
		}
		if e = m.atomic(uid+"-latest", save); e != nil {
			return e
		}
		return m.log(Action{Op: op, From: p})
	case "copy":
		stat, err := f.Stat()
		if err != nil {
			return err
		}
		if stat.IsDir() {
			if e = m.copyFolder(p, args[1], k); e != nil {
				return e
			}
			return m.created(op, args[1])
		}
		if e = m.publish(args[1], f); e != nil {
			return e
		}
		return m.created(op, args[1])
	case "move", "trash":
		to := private + "/trash-" + id()
		if op == "move" {
			to = args[1]
			if !m.allowed(to) {
				return denied
			}
		}
		a := Action{Op: op, From: p, To: to, Key: k, At: time.Now().UTC().Format(time.RFC3339Nano)}
		if e = m.relocate(a); e != nil {
			return e
		}
		return m.record(a)
	}
	return denied
}

// A committed rename and the history update may be separated by a crash.
// Never repeat a rename blindly. Recover trash ownership from the inode.
func (m *Manager) reconcile() error {
	if m.state.Pending == nil {
		return nil
	}
	a := *m.state.Pending
	if k, e := m.identity(a.To); e == nil && k == a.Key {
		if m.internal(a.To) {
			m.state.Trash[path.Base(a.To)] = a
		}
		if m.internal(a.From) {
			delete(m.state.Trash, path.Base(a.From))
		}
		m.state.Undo = nil
		m.state.Redo = nil
		a.Op = "reconciled"
		if e = m.log(a); e != nil {
			return e
		}
	} else if k, e = m.identity(a.From); e != nil || k != a.Key {
		return errors.New("pending operation requires manual recovery")
	}
	m.state.Pending = nil
	return m.save()
}
