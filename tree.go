package main

import (
	"errors"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"path"
	"strconv"
	"strings"
)

// Prepare an entire tree privately. Abort on inaccessible or unsupported children.
func (m *Manager) copyFolder(src, to string) error {
	if strings.HasPrefix(to+"/", src+"/") {
		return denied
	}
	parent, e := m.parent(to)
	if e != nil {
		return e
	}
	defer parent.Close()
	tmp := "tree-" + id()
	if e = unix.Mkdirat(fd(m.store), tmp, 0700); e != nil {
		return e
	}
	root, e := os.OpenRoot("/proc/self/fd/" + strconv.Itoa(fd(m.store)))
	if e != nil {
		return e
	}
	defer root.Close()
	defer root.RemoveAll(tmp)
	dest, e := at(m.store, tmp, unix.O_DIRECTORY, 0)
	if e != nil {
		return e
	}
	defer dest.Close()
	target := &Manager{root: dest, store: m.store, ctx: m.ctx, progress: m.progress}
	var visit func(string, string, int) error
	visit = func(p, rel string, depth int) error {
		if e := m.cancelled(); e != nil {
			return e
		}
		if depth > 64 {
			return errors.New("tree too deep")
		}
		f, e := m.open(p)
		if e != nil {
			return e
		}
		defer f.Close()
		st, e := f.Stat()
		if e != nil {
			return e
		}
		if !st.IsDir() {
			return target.publish(rel, f)
		}
		if rel != "." {
			d, err := target.parent(rel)
			if err != nil {
				return err
			}
			e = unix.Mkdirat(fd(d), path.Base(rel), 0700)
			d.Close()
			if e != nil {
				return e
			}
		}
		for {
			names, e := f.Readdirnames(128)
			if e == io.EOF {
				break
			}
			if e != nil {
				return e
			}
			for _, n := range names {
				if e = visit(path.Join(p, n), path.Join(rel, n), depth+1); e != nil {
					return e
				}
			}
		}
		d, e := at(dest, rel, unix.O_DIRECTORY, 0)
		if e != nil {
			return e
		}
		defer d.Close()
		return d.Sync()
	}
	if e = visit(src, ".", 0); e != nil {
		return e
	}
	if e = m.beforePublish(to, parent); e != nil {
		return e
	}
	if e = unix.Renameat2(fd(m.store), tmp, fd(parent), path.Base(to), unix.RENAME_NOREPLACE); e != nil {
		return e
	}
	return parent.Sync()
}
