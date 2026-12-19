package main

import (
	"errors"
	"fmt"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"regexp"
	"strconv"
)

// A system provider mounts each grant below an administrator-owned per-UID
// directory. Clients can request an ID and a generation, never a mount path.
var grantID = regexp.MustCompile(`^(rw-)?(usb|net|cloud)-[A-Za-z0-9][A-Za-z0-9_.-]{0,47}$`)

type volumeInfo struct {
	ID, Kind, Generation string
	Writable             bool
}

func grantRoot() (*os.File, error) {
	p := "/run/unifa-volumes/" + strconv.Itoa(os.Geteuid())
	n, e := unix.Openat2(unix.AT_FDCWD, p, &unix.OpenHow{Flags: unix.O_RDONLY | unix.O_DIRECTORY | unix.O_CLOEXEC, Resolve: unix.RESOLVE_NO_SYMLINKS})
	if e != nil {
		return nil, e
	}
	f := os.NewFile(uintptr(n), p)
	var s unix.Stat_t
	if unix.Fstat(n, &s) != nil || s.Uid != 0 || s.Mode&0022 != 0 {
		f.Close()
		return nil, denied
	}
	return f, nil
}

func mountID(f *os.File) uint64 {
	var s unix.Statx_t
	if unix.Statx(fd(f), "", unix.AT_EMPTY_PATH, unix.STATX_MNT_ID, &s) != nil || s.Mask&unix.STATX_MNT_ID == 0 {
		return 0
	}
	return s.Mnt_id
}

func volume(base *os.File, name string) (*Manager, volumeInfo, error) {
	var info volumeInfo
	parts := grantID.FindStringSubmatch(name)
	if parts == nil {
		return nil, info, denied
	}
	n, e := unix.Openat2(fd(base), name, &unix.OpenHow{Flags: unix.O_RDONLY | unix.O_DIRECTORY | unix.O_CLOEXEC, Resolve: unix.RESOLVE_BENEATH | unix.RESOLVE_NO_SYMLINKS})
	if e != nil {
		return nil, info, e
	}
	root := os.NewFile(uintptr(n), name)
	mid, parent := mountID(root), mountID(base)
	var st unix.Statfs_t
	k := key(root)
	if mid == 0 || parent == 0 || mid == parent || k == "" || unix.Fstatfs(n, &st) != nil {
		root.Close()
		return nil, info, denied
	}
	info = volumeInfo{name, parts[2], fmt.Sprintf("%d:%s", mid, k), parts[1] != "" && st.Flags&unix.ST_RDONLY == 0}
	return &Manager{root: root}, info, nil
}

func (m *Manager) volumes(op string, a []string) error {
	base, e := grantRoot()
	if op == "volumes" && errors.Is(e, unix.ENOENT) {
		return nil
	}
	if e != nil {
		return e
	}
	defer base.Close()
	if op == "volumes" {
		names, e := base.Readdirnames(129)
		if e != nil && e != io.EOF {
			return e
		}
		if len(names) > 128 {
			return errors.New("volume grant limit")
		}
		for _, n := range names {
			external, info, e := volume(base, n)
			if e != nil {
				continue
			}
			external.close()
			if e = m.emit(info); e != nil {
				return e
			}
		}
		return nil
	}
	external, info, e := volume(base, a[0])
	if e != nil {
		return e
	}
	defer external.close()
	if info.Generation != a[1] {
		return errors.New("volume changed")
	}
	if op == "volume-list" {
		return external.walk(a[2], 0, false, func(v entry, _ *os.File) error { return m.emit(v) })
	}
	check := func() error {
		current, next, e := volume(base, a[0])
		if e != nil {
			return e
		}
		current.close()
		if info != next {
			return errors.New("volume changed")
		}
		return nil
	}
	if op == "volume-import" {
		if e = copyBetween(external, m, a[2], a[3], a[4], check); e != nil {
			return e
		}
		return m.created("copy", a[3])
	}
	if op != "volume-export" || !info.Writable {
		return denied
	}
	// Never load a journal from untrusted media.
	tmp := ".unifa-export-" + id()
	if e = unix.Mkdirat(fd(external.root), tmp, 0700); e != nil {
		return e
	}
	defer unix.Unlinkat(fd(external.root), tmp, unix.AT_REMOVEDIR)
	external.store, e = at(external.root, tmp, unix.O_DIRECTORY, 0)
	if e != nil {
		return e
	}
	var st unix.Stat_t
	if unix.Fstat(fd(external.store), &st) != nil || st.Uid != uint32(os.Geteuid()) || st.Mode&0077 != 0 {
		return denied
	}
	return copyBetween(m, external, a[2], a[3], a[4], check)
}

func copyBetween(src, dst *Manager, from, to, expected string, check func() error) error {
	if from == "." || to == "." || expected == "" || !src.allowed(from) || !dst.allowed(to) {
		return denied
	}
	if e := check(); e != nil {
		return e
	}
	f, e := src.open(from)
	if e != nil {
		return e
	}
	defer f.Close()
	if key(f) != expected {
		return denied
	}
	st, e := f.Stat()
	if e != nil {
		return e
	}
	remaining, e := dst.free()
	if e != nil {
		return e
	}
	if e = src.measure(from, expected, 0, &remaining); e != nil {
		return e
	}
	previous := dst.revalidate
	defer func() { dst.revalidate = previous }()
	dst.revalidate = func() error {
		if e := check(); e != nil {
			return e
		}
		now, e := src.identity(from)
		if e != nil || now != expected {
			return denied
		}
		return nil
	}
	if st.IsDir() {
		return dst.stageTree(to, func(t *Manager) error { return src.populateTree(from, t, expected) })
	}
	return dst.publish(to, f)
}
