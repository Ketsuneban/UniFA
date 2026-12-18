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
func (m *Manager) copyFolder(src, to, expected string) error {
	if strings.HasPrefix(to+"/", src+"/") {
		return denied
	}
	return m.stageTree(to, func(target *Manager) error {
		return m.populateTree(src, target, expected)
	})
}

// Both copy and archive extraction publish a complete private tree in one rename.
func (m *Manager) stageTree(to string, populate func(*Manager) error) error {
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
	target := &Manager{root: dest, store: m.store, ctx: m.ctx, gate: m.gate, progress: m.progress}
	if e = populate(target); e != nil {
		return e
	}
	if e = dest.Sync(); e != nil {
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

func (m *Manager) populateTree(src string, target *Manager, expected string) error {
	dest := target.root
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
		if depth == 0 && key(f) != expected {
			return denied
		}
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
		after, err := f.Stat()
		if err != nil || !after.ModTime().Equal(st.ModTime()) {
			return errors.New("source changed")
		}
		d, e := at(dest, rel, unix.O_DIRECTORY, 0)
		if e != nil {
			return e
		}
		defer d.Close()
		return d.Sync()
	}
	return visit(src, ".", 0)
}
