package main

import (
	"encoding/json"
	"errors"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"path"
	"strings"
	"time"
	"unicode/utf8"
)

type entry struct {
	Path, Key, Type string
	Size, Modified  int64
	Text            string `json:",omitempty"`
}

func (m *Manager) walk(dir string, depth int, recursive bool, show func(entry, *os.File) error) error {
	if depth > 64 {
		return errors.New("directory depth limit")
	}
	f, e := m.open(dir)
	if e != nil {
		return e
	}
	defer f.Close()
	for {
		names, e := f.Readdirnames(128)
		if e == io.EOF {
			return nil
		}
		if e != nil {
			return e
		}
		for _, name := range names {
			p := path.Join(dir, name)
			file, e := m.open(p)
			if e != nil {
				continue
			}
			st, e := file.Stat()
			if e != nil {
				file.Close()
				continue
			}
			kind := extensions[ext(name)]
			if st.IsDir() {
				kind = "fold"
			} else if kind == "" || kind == "fold" {
				kind = "tim"
			}
			row := entry{p, key(file), kind, st.Size(), st.ModTime().UnixNano(), ""}
			e = show(row, file)
			file.Close()
			if e == skipBranch {
				continue
			}
			if e != nil {
				return e
			}
			if recursive && st.IsDir() {
				if e = m.walk(p, depth+1, true, show); e != nil {
					return e
				}
			}
		}
	}
}
func (m *Manager) index(full bool) error {
	return m.atomic("index", func(out *os.File) error {
		enc := json.NewEncoder(out)
		budget := int64(32 << 20)
		return m.walk(".", 0, true, func(v entry, f *os.File) error {
			if full && budget > 0 && (v.Type == "txt" || v.Type == "src" || v.Type == "cfg") {
				b, e := io.ReadAll(io.LimitReader(f, min(32768, budget)))
				budget -= int64(len(b))
				if e == nil && utf8.Valid(b) && !strings.ContainsRune(string(b), 0) {
					v.Text = strings.ToLower(string(b))
				}
			}
			return enc.Encode(v)
		})
	})
}
func matches(v entry, q string, now time.Time) bool {
	d := time.Unix(0, v.Modified)
	summer := now.Year()
	if now.Month() < 9 {
		summer--
	}
	q = strings.ReplaceAll(strings.ToLower(q), "за прошлое лето", "@summer")
	for _, w := range strings.Fields(q) {
		switch w {
		case "фото", "фотографии", "изображения":
			if v.Type != "art" {
				return false
			}
		case "видео":
			if v.Type != "vid" {
				return false
			}
		case "папки":
			if v.Type != "fold" {
				return false
			}
		case "@summer":
			if d.Year() != summer || d.Month() < 6 || d.Month() > 8 {
				return false
			}
		case "сегодня", "вчера":
			day := now
			if w == "вчера" {
				day = now.AddDate(0, 0, -1)
			}
			if d.Year() != day.Year() || d.YearDay() != day.YearDay() {
				return false
			}
		case "за":
		default:
			if !strings.Contains(strings.ToLower(v.Path), w) && !strings.Contains(v.Text, w) {
				return false
			}
		}
	}
	return true
}
func (m *Manager) search(op string, a []string) error {
	switch op {
	case "list":
		return m.walk(a[0], 0, false, func(v entry, _ *os.File) error {
			if mark, ok := m.state.Marks[v.Key]; ok {
				return m.emit(struct {
					entry
					Mark
				}{v, mark})
			}
			return m.emit(v)
		})
	case "index", "index-text":
		return m.index(op == "index-text")
	case "watch":
		root := m.root.Name()
		for {
			if e := m.index(false); e != nil {
				m.close()
				return e
			}
			m.close()
			time.Sleep(10 * time.Minute)
			var e error
			m, e = start(root)
			if e != nil {
				return e
			}
		}
	case "duplicates":
		return m.duplicates()
	}
	file, e := at(m.store, "index", unix.O_RDONLY, 0)
	if e != nil {
		return e
	}
	defer file.Close()
	dec := json.NewDecoder(file)
	now := time.Now()
	for {
		var v entry
		e = dec.Decode(&v)
		if e == io.EOF {
			return nil
		}
		if e != nil {
			return e
		}
		if op == "exact" {
			if !strings.Contains(path.Base(v.Path), a[0]) {
				continue
			}
		} else if !matches(v, a[0], now) {
			continue
		}
		f, e := m.open(v.Path)
		if e != nil {
			continue
		}
		st, e := f.Stat()
		ok := e == nil && key(f) == v.Key && st.ModTime().UnixNano() == v.Modified && v.Size == st.Size()
		f.Close()
		if !ok {
			continue
		}
		v.Text = ""
		if e = m.emit(v); e != nil {
			return e
		}
	}
}

// Partition by size on disk. Only files of a repeated size need hashing.
func (m *Manager) duplicates() error {
	prefix := "dup-" + id()
	var buckets [64]*os.File
	defer func() {
		for _, f := range buckets {
			if f != nil {
				f.Close()
				unix.Unlinkat(fd(m.store), f.Name(), 0)
			}
		}
	}()
	e := m.walk(".", 0, true, func(v entry, _ *os.File) error {
		if v.Type == "fold" {
			return nil
		}
		i := (v.Size ^ (v.Size >> 10)) & 63
		if buckets[i] == nil {
			f, e := at(m.store, prefix+string(rune('A'+i)), unix.O_RDWR|unix.O_CREAT|unix.O_EXCL, 0600)
			if e != nil {
				return e
			}
			buckets[i] = f
		}
		return json.NewEncoder(buckets[i]).Encode(v)
	})
	if e != nil {
		return e
	}
	for _, bucket := range buckets {
		if bucket == nil {
			continue
		}
		counts := map[int64]int{}
		seen := map[string]string{}
		for pass := 0; pass < 2; pass++ {
			if _, e = bucket.Seek(0, 0); e != nil {
				return e
			}
			dec := json.NewDecoder(bucket)
			for {
				var v entry
				e = dec.Decode(&v)
				if e == io.EOF {
					break
				}
				if e != nil {
					return e
				}
				if pass == 0 {
					counts[v.Size]++
					continue
				}
				if counts[v.Size] < 2 {
					continue
				}
				f, e := m.open(v.Path)
				if e != nil {
					return e
				}
				h, e := digest(f)
				f.Close()
				if e != nil {
					return e
				}
				if p, ok := seen[h]; ok {
					if e = m.emit([]string{p, v.Path, h}); e != nil {
						return e
					}
				} else {
					seen[h] = v.Path
				}
			}
		}
	}
	return nil
}
