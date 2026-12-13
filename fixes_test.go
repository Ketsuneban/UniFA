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
