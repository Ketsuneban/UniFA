package main

import (
	"context"
	"errors"
	"os"
	"strings"
	"testing"

	"golang.org/x/sys/unix"
)

func TestBoundedActions(t *testing.T) {
	m, d := setup(t)
	for _, p := range []string{"tvL/doc", "Quarantine/secret", "System/x", "../x", "private.rm"} {
		reject(t, m.run([]string{"touch", p}))
	}
	must(t, os.Symlink(d, d+"alias"))
	if other, err := start(d + "alias"); err == nil {
		other.close()
		t.Fatal("accepted symlink root")
	}
	must(t, m.run([]string{"touch", "фото"}))
	reject(t, m.run([]string{"touch", "фото"}))
	must(t, m.run([]string{"mark", "фото", "1", "дом"}))
	must(t, m.run([]string{"move", "фото", "фото2"}))
	put(t, d+"pic.png", "123")
	must(t, m.run([]string{"index"}))
	for op, n := range map[string]int{"exact": 1, "marks": 1, "space": 1} {
		total := 0
		m.output = func(v any) error { total++; return nil }
		a := []string{op}
		if op == "exact" {
			a = append(a, "фото")
		} else if op == "space" {
			a = append(a, ".")
		}
		must(t, m.run(a))
		if total != n {
			t.Fatal(op, total)
		}
	}
}
func TestInterruptedCopyAndReplacedParent(t *testing.T) {
	m, d := setup(t)
	put(t, d+"a", strings.Repeat("x", 2<<20))
	must(t, os.Mkdir(d+"dst", 0700))
	ctx, cancel := context.WithCancel(context.Background())
	m.output = func(any) error { cancel(); return nil }
	if e := m.transfer(ctx, "a", "dst/b"); !errors.Is(e, context.Canceled) {
		t.Fatal(e)
	}
	if _, e := os.Stat(d + "dst/b"); !os.IsNotExist(e) {
		t.Fatal(e)
	}
	m.output = func(any) error {
		if _, e := os.Stat(d + "old"); os.IsNotExist(e) {
			must(t, os.Rename(d+"dst", d+"old"))
			must(t, os.Mkdir(d+"dst", 0700))
		}
		return nil
	}
	reject(t, m.transfer(context.Background(), "a", "dst/b"))
	for _, p := range []string{"old/b", "dst/b"} {
		if _, e := os.Stat(d + p); !os.IsNotExist(e) {
			t.Fatal(p, e)
		}
	}
}
func TestHandoff(t *testing.T) {
	m, d := setup(t)
	put(t, d+"a.txt", "first")
	put(t, d+"bad.txt", "#!/bin/sh")
	sockets, e := unix.Socketpair(unix.AF_UNIX, unix.SOCK_SEQPACKET|unix.SOCK_CLOEXEC, 0)
	must(t, e)
	defer unix.Close(sockets[0])
	defer unix.Close(sockets[1])
	reject(t, m.handoff("bad.txt", sockets[0]))
	must(t, m.handoff("a.txt", sockets[0]))
	must(t, os.Rename(d+"bad.txt", d+"a.txt"))
	data, oob := make([]byte, 64), make([]byte, 128)
	n, k, _, _, e := unix.Recvmsg(sockets[1], data, oob, unix.MSG_CMSG_CLOEXEC|unix.MSG_DONTWAIT)
	must(t, e)
	if string(data[:n]) != "V1 txt" {
		t.Fatal(string(data[:n]))
	}
	messages, e := unix.ParseSocketControlMessage(oob[:k])
	must(t, e)
	files, e := unix.ParseUnixRights(&messages[0])
	must(t, e)
	defer unix.Close(files[0])
	n, e = unix.Read(files[0], data)
	must(t, e)
	if string(data[:n]) != "first" {
		t.Fatal("path re-opened")
	}
	if _, e = unix.Write(files[0], data); e == nil {
		t.Fatal("writable grant")
	}
}
