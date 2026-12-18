package main

import (
	"context"
	"encoding/json"
	"os"
	"testing"
)

func TestFolderPackRoundtrip(t *testing.T) {
	m, d := setup(t)
	must(t, os.MkdirAll(d+"Фото/Пусто", 0700))
	put(t, d+"Фото/год.txt", "данные")
	key, e := m.identity("Фото")
	must(t, e)
	raw, e := json.Marshal([]sourceRef{{"Фото", key}})
	must(t, e)
	for _, ext := range []string{"pak", "zip"} {
		name := "data." + ext
		must(t, m.run([]string{"pack", name, string(raw)}))
		must(t, m.run([]string{"check", name}))
		must(t, m.run([]string{"unpack", name, ext}))
		if get(t, d+ext+"/Фото/год.txt") != "данные" {
			t.Fatal("contents")
		}
		st, e := os.Stat(d + ext + "/Фото/Пусто")
		must(t, e)
		if !st.IsDir() {
			t.Fatal(st)
		}
		reject(t, m.run([]string{"pack", name, string(raw)}))
		must(t, m.run([]string{"undo"}))
		must(t, m.run([]string{"redo"}))
	}
	must(t, os.Symlink("../data.zip", d+"Фото/link"))
	reject(t, m.run([]string{"pack", "bad.zip", string(raw)}))
	if _, e = os.Stat(d + "bad.zip"); !os.IsNotExist(e) {
		t.Fatal(e)
	}
}
func TestGuardSelection(t *testing.T) {
	m, d := setup(t)
	put(t, d+"item", "A")
	k, e := m.identity("item")
	must(t, e)
	must(t, os.Rename(d+"item", d+"old"))
	put(t, d+"item", "B")
	for _, cmd := range [][]string{{"trash-if", "item", k}, {"move-if", "item", "b", k}, {"copy-if", "item", "b", k}, {"annotate", "item", k, "{}"}} {
		reject(t, m.run(cmd))
	}
	reject(t, m.transfer(context.Background(), "item", "b", k))
	if get(t, d+"item") != "B" || len(m.state.Trash) > 0 {
		t.Fatal("changed replacement")
	}
	must(t, m.run([]string{"move-if", "old", "new", k}))
	must(t, m.run([]string{"trash-if", "new", k}))
	must(t, m.run([]string{"undo"}))
	if get(t, d+"new") != "A" {
		t.Fatal("lost original")
	}
}
func TestAnnotations(t *testing.T) {
	m, d := setup(t)
	put(t, d+"a.txt", "payload")
	k, e := m.identity("a.txt")
	must(t, e)
	for _, raw := range []string{`{"Tags":["one","ONE"]}`, `{"Tags":["x,y"]}`, `{"Color":"unknown"}`, `{"Extra":1}`} {
		reject(t, m.annotate("a.txt", k, raw))
	}
	must(t, m.annotate("a.txt", k, `{"Tags":["Зима","Фото"],"Color":"blue","Note":"Лёд","Favorite":true}`))
	must(t, m.run([]string{"rename-if", "a.txt", "b.txt", k}))
	total := 0
	m.output = func(v any) error { total++; return nil }
	must(t, m.query(".", filters{Mode: "exact", Tag: "фото", Favorite: true, Limit: 1}))
	if total != 2 || m.state.Marks[k].Note != "Лёд" || get(t, d+"b.txt") != "payload" {
		t.Fatal(total)
	}
	must(t, m.annotate("b.txt", k, "{}"))
	if len(m.state.Marks) != 0 {
		t.Fatal("not cleared")
	}
}
func TestHome(t *testing.T) {
	m, d := setup(t)
	put(t, d+"Downloads", "original")
	must(t, os.Symlink("Desktop", d+"Videos"))
	for i := 0; i < 2; i++ {
		count := 0
		m.output = func(v any) error { count++; return nil }
		must(t, m.run([]string{"home"}))
		if count != 5 || len(m.state.Undo) > 0 || get(t, d+"Downloads") != "original" {
			t.Fatal(count)
		}
	}
}
