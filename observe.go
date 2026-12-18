package main

import (
	"encoding/binary"
	"golang.org/x/sys/unix"
	"io"
	"strconv"
)

// Pin the granted folder before attaching a watch. Only invalidations leave
// UniFA. A client must list again under the current policy to see any entry.
func (m *Manager) observe(dir string, owner int, out io.Writer) error {
	target, err := m.open(dir)
	if err != nil {
		return err
	}
	defer target.Close()
	events, err := unix.InotifyInit1(unix.IN_NONBLOCK | unix.IN_CLOEXEC)
	if err != nil {
		return err
	}
	defer unix.Close(events)
	const changes = unix.IN_CLOSE_WRITE | unix.IN_ATTRIB | unix.IN_MOVED_FROM | unix.IN_MOVED_TO | unix.IN_CREATE | unix.IN_DELETE
	const revoked = unix.IN_MOVE_SELF | unix.IN_DELETE_SELF | unix.IN_IGNORED | unix.IN_UNMOUNT | unix.IN_Q_OVERFLOW
	_, err = unix.InotifyAddWatch(events, "/proc/self/fd/"+strconv.Itoa(fd(target)), unix.IN_ONLYDIR|changes|unix.IN_MOVE_SELF|unix.IN_DELETE_SELF)
	if err != nil {
		return err
	}
	target.Close()
	m.close() // never keep the transaction lock while waiting for changes
	if _, err = out.Write([]byte{'R'}); err != nil {
		return err
	}
	polls := []unix.PollFd{{Fd: int32(owner), Events: unix.POLLIN}, {Fd: int32(events), Events: unix.POLLIN}}
	var buf [32768]byte
	for {
		_, err = unix.Poll(polls, -1)
		if err == unix.EINTR {
			continue
		}
		if err != nil || polls[0].Revents != 0 {
			return err
		}
		n, e := unix.Read(events, buf[:])
		if e == unix.EAGAIN || e == unix.EINTR {
			continue
		}
		if e != nil {
			return e
		}
		for off := 0; off+unix.SizeofInotifyEvent <= n; {
			mask := binary.NativeEndian.Uint32(buf[off+4:])
			if mask&revoked != 0 {
				return nil
			}
			off += unix.SizeofInotifyEvent + int(binary.NativeEndian.Uint32(buf[off+12:]))
		}
		if _, err = out.Write([]byte{'C'}); err != nil {
			return err
		}
	}
}
