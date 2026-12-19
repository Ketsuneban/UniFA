package main

import (
	"os"
	"testing"
)

func TestVolumeGrants(t *testing.T) {
	base := t.TempDir()
	must(t, os.Mkdir(base+"/usb-test", 0700))
	must(t, os.Symlink("usb-test", base+"/net-link"))
	f, e := os.Open(base)
	must(t, e)
	defer f.Close()
	for _, p := range []string{"usb-test", "net-link", "../usb-test", "rw-usb-../a", "local-internal", "cloud-", "usb-x\n"} {
		_, _, e := volume(f, p)
		reject(t, e)
	}
	for _, p := range []string{"net-Samba", "rw-usb-Files", "cloud-office"} {
		if !grantID.MatchString(p) {
			t.Fatal(p)
		}
	}
}
func TestBetweenVolumes(t *testing.T) {
	src, s := setup(t)
	dst, d := setup(t)
	must(t, os.MkdirAll(s+"Photo/empty", 0700))
	put(t, s+"Photo/tree.txt", "tree")
	file, e := src.identity("Photo/tree.txt")
	must(t, e)
	folder, e := src.identity("Photo")
	must(t, e)
	ok := func() error { return nil }
	reject(t, copyBetween(src, dst, "Photo", "dir", "bad", ok))
	calls := 0
	revoked := func() error {
		calls++
		if calls > 1 {
			return denied
		}
		return nil
	}
	reject(t, copyBetween(src, dst, "Photo/tree.txt", "test", file, revoked))
	if _, e = os.Stat(d + "test"); !os.IsNotExist(e) {
		t.Fatal("published despite revoked grant")
	}
	must(t, copyBetween(src, dst, "Photo", "dir", folder, ok))
	if get(t, d+"dir/tree.txt") != "tree" {
		t.Fatal("content")
	}
	reject(t, copyBetween(src, dst, "Photo/tree.txt", "dir/tree.txt", file, ok))
	must(t, copyBetween(src, dst, "Photo/tree.txt", "test", file, ok))
	must(t, dst.created("copy", "test"))
	must(t, dst.run([]string{"undo"}))
	if _, e = os.Stat(d + "test"); !os.IsNotExist(e) {
		t.Fatal(e)
	}
	must(t, dst.run([]string{"redo"}))
	must(t, os.Symlink("tree.txt", s+"Photo/escape"))
	reject(t, copyBetween(src, dst, "Photo", "blocked", folder, ok))
	if _, e = os.Stat(d + "blocked"); !os.IsNotExist(e) {
		t.Fatal(e)
	}
	src.state.Protected["Photo"] = true
	reject(t, copyBetween(src, dst, "Photo/tree.txt", "another", file, ok))
}
