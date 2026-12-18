package main

import (
	"io"
	"os"
	"testing"
	"time"
)

func TestObserve(t *testing.T) {
	m, d := setup(t)
	must(t, os.Mkdir(d+"Desktop", 0700))
	must(t, os.Symlink("Desktop", d+"alias"))
	put(t, d+"file", "x")
	for _, p := range []string{"alias", "file", "../", ".unifa"} {
		reject(t, m.observe(p, -1, io.Discard))
	}
	r, w, e := os.Pipe()
	must(t, e)
	defer r.Close()
	defer w.Close()
	changes, sink, e := os.Pipe()
	must(t, e)
	defer changes.Close()
	defer sink.Close()
	must(t, changes.SetReadDeadline(time.Now().Add(4*time.Second)))
	done := make(chan error, 1)
	go func() { done <- m.observe("Desktop", fd(r), sink) }()
	check := func(expected string) {
		b := make([]byte, 1)
		_, e := io.ReadFull(changes, b)
		must(t, e)
		if string(b) != expected {
			t.Fatalf("unexpected notification %q", b)
		}
	}
	check("R")
	other, e := start(d)
	must(t, e)
	defer other.close()
	must(t, other.run([]string{"touch", "Desktop/item"}))
	check("C")
	must(t, os.Rename(d+"Desktop", d+"moved"))
	select {
	case e := <-done:
		must(t, e)
	case <-time.After(3 * time.Second):
		t.Fatal("watch was not revoked")
	}
}
