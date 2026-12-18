package main

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"encoding/json"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
)

func TestGzipFooter(t *testing.T) {
	m, d := setup(t)
	var buf bytes.Buffer
	gzipOut := gzip.NewWriter(&buf)
	w := tar.NewWriter(gzipOut)
	must(t, w.WriteHeader(&tar.Header{Name: "x", Size: 1, Mode: 0600}))
	_, e := w.Write([]byte("X"))
	must(t, e)
	must(t, w.Close())
	must(t, gzipOut.Close())
	put(t, d+"a", buf.String())
	must(t, m.run([]string{"check", "a"}))
	buf.Bytes()[buf.Len()-5] ^= 1
	put(t, d+"a", buf.String())
	reject(t, m.run([]string{"check", "a"}))
	reject(t, m.run([]string{"extract", "a", "x", "out"}))
	if _, e = os.Stat(d + "out"); !os.IsNotExist(e) {
		t.Fatal(e)
	}
}
func TestProbeUTF8(t *testing.T) {
	m, d := setup(t)
	put(t, d+"t", strings.Repeat("x", 8191)+"й")
	f, e := m.open("t")
	must(t, e)
	defer f.Close()
	i, e := inspect(f, "t")
	must(t, e)
	if i.Type != "txt" {
		t.Fatal(i)
	}
}
func TestUI(t *testing.T) {
	m, d := setup(t)
	put(t, d+"a", "file")
	h := interfaceHandler(m, "localhost", "secret")
	for _, tc := range []struct {
		origin, token string
		status        int
	}{{"http://other", "secret", 403}, {"http://localhost", "bad", 403}, {"http://localhost", "secret", 200}} {
		req := httptest.NewRequest("POST", "http://localhost/api", strings.NewReader(`["list","."]`))
		req.Header.Set("Authorization", "Bearer "+tc.token)
		req.Header.Set("Origin", tc.origin)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, req)
		if w.Code != tc.status {
			t.Fatal(w.Code)
		}
		if w.Code == 200 && (!json.Valid(w.Body.Bytes()) || !strings.Contains(w.Body.String(), `"Path":"a"`)) {
			t.Fatal(w.Body)
		}
	}
}

func TestReserveActions(t *testing.T) {
	m, d := setup(t)
	put(t, d+"x", "item")
	k, e := m.identity("x")
	must(t, e)
	h := interfaceHandler(m, "localhost", "test")
	send := func(status int, args ...string) {
		t.Helper()
		data, e := json.Marshal(args)
		must(t, e)
		r := httptest.NewRequest("POST", "http://localhost/api", bytes.NewReader(data))
		r.Header.Set("Origin", "http://localhost")
		r.Header.Set("Authorization", "Bearer test")
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		if w.Code != status {
			t.Fatalf("%s: %d %s", args[0], w.Code, w.Body.String())
		}
	}
	send(200, "annotate", "x", k, `{"Favorite":true,"Tags":["важное"]}`)
	send(400, "annotate", "x", "stale", "{}")
	send(200, "trash-if", "x", k)
	if len(m.state.Trash) != 1 {
		t.Fatal("missing trash item")
	}
	put(t, d+"x", "new")
	for token := range m.state.Trash {
		send(400, "restore-as", token, "x")
		send(200, "restore-as", token, "y")
	}
	if !m.state.Marks[k].Favorite || get(t, d+"x") != "new" || get(t, d+"y") != "item" {
		t.Fatal("restore")
	}
}
