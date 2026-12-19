package main

import (
	"context"
	"errors"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

const maxState = 16 << 20

type Mark struct {
	Favorite bool
	Tag      string
	Tags     []string `json:",omitempty"`
	Note     string   `json:",omitempty"`
	Color    string   `json:",omitempty"`
}

func reserved(part string) bool {
	for _, name := range []string{"System", "TVL", "Quarantine", private} {
		if strings.EqualFold(part, name) {
			return true
		}
	}
	return false
}
func (m *Manager) cancelled() error {
	if m.gate != nil {
		return m.gate()
	}
	if m.ctx == nil {
		return nil
	}
	return m.ctx.Err()
}
func (m *Manager) sameParent(p string, old *os.File) error {
	current, e := m.location(p)
	if e != nil {
		return e
	}
	defer current.Close()
	if k := key(old); k == "" || key(current) != k {
		return denied
	}
	return nil
}
func (m *Manager) beforePublish(p string, dir *os.File) error {
	if e := m.cancelled(); e != nil {
		return e
	}
	if m.revalidate != nil {
		if e := m.revalidate(); e != nil {
			return e
		}
	}
	return m.sameParent(p, dir)
}
func (m *Manager) free() (int64, error) {
	var st unix.Statfs_t
	if e := unix.Fstatfs(fd(m.root), &st); e != nil {
		return 0, e
	}
	if st.Bsize < 1 {
		return 0, denied
	}
	return int64(min(st.Bavail, uint64((1<<63-1)/st.Bsize))) * st.Bsize, nil
}
func (m *Manager) available(n int64) error {
	space, e := m.free()
	if e != nil {
		return e
	}
	if n < 0 || space < n {
		return unix.ENOSPC
	}
	return nil
}

type meter struct {
	m *Manager
	r io.Reader
}

func (r *meter) Read(p []byte) (int, error) {
	if e := r.m.cancelled(); e != nil {
		return 0, e
	}
	n, e := r.r.Read(p)
	if n > 0 && r.m.progress != nil {
		if err := r.m.progress(int64(n)); err != nil {
			return 0, err
		}
	}
	return n, e
}
func (m *Manager) transfer(ctx context.Context, src, dst string, selection ...string) error {
	var done, last int64
	var rate estimate
	m.ctx = ctx
	m.progress = func(n int64) error {
		done += n
		if done-last < 1<<20 {
			return nil
		}
		last = done
		msg := map[string]int64{"bytes": done}
		if m.gate != nil {
			msg["speed"] = rate.sample(time.Now(), done)
		}
		return m.emit(msg)
	}
	defer func() { m.ctx = nil; m.progress = nil }()
	expected := ""
	if len(selection) > 0 {
		expected = selection[0]
		if expected == "" {
			return denied
		}
	}
	if e := m.changeSelected("copy", []string{src, dst}, expected); e != nil {
		return e
	}
	return m.emit(map[string]int64{"committed": done})
}

// The descriptor is opened once under policy. The receiver never resolves a user path.
func (m *Manager) handoff(p string, socket int) error {
	if socket < 3 {
		return denied
	}
	typ, e := unix.GetsockoptInt(socket, unix.SOL_SOCKET, unix.SO_TYPE)
	if e != nil || typ != unix.SOCK_SEQPACKET {
		return denied
	}
	peer, e := unix.GetsockoptUcred(socket, unix.SOL_SOCKET, unix.SO_PEERCRED)
	if e != nil || peer.Uid != uint32(os.Geteuid()) {
		return denied
	}
	f, e := m.open(p)
	if e != nil {
		return e
	}
	defer f.Close()
	info, e := inspect(f, p)
	if e != nil {
		return e
	}
	if info.Route != "soot" || info.Mismatch || !set("txt src cfg art lyr vid")[info.Type] {
		return denied
	}
	_, e = unix.SendmsgN(socket, []byte("V1 "+info.Type), unix.UnixRights(fd(f)), nil, unix.MSG_DONTWAIT|unix.MSG_NOSIGNAL)
	return e
}
func (m *Manager) service(op string, a []string) error {
	switch op {
	case "touch":
		if e := m.publish(a[0], strings.NewReader("")); e != nil {
			return e
		}
		return m.created(op, a[0])
	case "put":
		n, e := strconv.ParseInt(a[1], 10, 64)
		if e != nil || n < 0 || n > 256<<20 {
			return errors.New("invalid save length")
		}
		if e = m.available(n); e != nil {
			return e
		}
		if e = m.publish(a[0], &exact{os.Stdin, n}); e != nil {
			return e
		}
		return m.created(op, a[0])
	case "handoff":
		s, e := strconv.Atoi(a[1])
		if e != nil {
			return denied
		}
		return m.handoff(a[0], s)
	case "mark":
		k, e := m.identity(a[0])
		if e != nil || !m.allowed(a[0]) || a[0] == "." || len(a[2]) > 96 || !utf8.ValidString(a[2]) || strings.ContainsAny(a[2], "\r\n\x00") || (a[1] != "0" && a[1] != "1") {
			return denied
		}
		if m.state.Marks == nil {
			m.state.Marks = map[string]Mark{}
		}
		if a[2] == "" && a[1] == "0" {
			delete(m.state.Marks, k)
		} else {
			m.state.Marks[k] = Mark{Favorite: a[1] == "1", Tag: a[2]}
		}
		return m.save()
	case "marks":
		if len(m.state.Marks) == 0 {
			return nil
		}
		return m.walk(".", 0, true, func(v entry, f *os.File) error {
			if mark, ok := m.state.Marks[v.Key]; ok {
				return m.emit(struct {
					entry
					Mark
				}{v, mark})
			}
			return nil
		})
	case "space":
		free, e := m.free()
		if e != nil {
			return e
		}
		result := struct{ Free, Files, Bytes int64 }{Free: free}
		e = m.walk(a[0], 0, true, func(v entry, _ *os.File) error {
			if v.Type != "fold" {
				result.Files++
				result.Bytes += v.Size
			}
			return nil
		})
		if e != nil {
			return e
		}
		return m.emit(result)
	}
	return denied
}
