package main

import (
	"archive/tar"
	"archive/zip"
	"bytes"
	"compress/gzip"
	"encoding/binary"
	"errors"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"path"
	"strings"
)

const maxFiles = 4096
const maxMember = 256 << 20
const maxArchive = 1 << 30

var unsafeArchive = errors.New("archive limit, invalid entry or unsupported format")

func safeName(p string) bool {
	return valid(p) && p != "." && len(p) <= 4096 && !strings.ContainsAny(p, "\\:")
}
func limitedZip(f *os.File, size int64) (*zip.Reader, error) {
	tail := make([]byte, min(size, 65557))
	if _, e := f.ReadAt(tail, size-int64(len(tail))); e != nil {
		return nil, e
	}
	pos := bytes.LastIndex(tail, []byte("PK\x05\x06"))
	if pos < 0 || len(tail)-pos < 22 {
		return nil, unsafeArchive
	}
	end := tail[pos:]
	le := binary.LittleEndian
	count := int(le.Uint16(end[10:]))
	length := int64(le.Uint32(end[12:]))
	offset := int64(le.Uint32(end[16:]))
	if count > maxFiles || length > 8<<20 || offset+length != size-int64(len(end)) || int(le.Uint16(end[20:])) != len(end)-22 || le.Uint32(end[4:]) != 0 {
		return nil, unsafeArchive
	}
	// Check actual records before archive/zip allocates per-entry objects.
	var head [46]byte
	for j := 0; j < count; j++ {
		if length < 46 {
			return nil, unsafeArchive
		}
		if _, e := f.ReadAt(head[:], offset); e != nil || string(head[:4]) != "PK\x01\x02" {
			return nil, unsafeArchive
		}
		n := int64(46) + int64(le.Uint16(head[28:])) + int64(le.Uint16(head[30:])) + int64(le.Uint16(head[32:]))
		length -= n
		offset += n
	}
	if length != 0 {
		return nil, unsafeArchive
	}
	z, e := zip.NewReader(f, size)
	if e != nil {
		return nil, e
	}
	if strings.HasPrefix(z.Comment, "IOMMU-PAK/") && z.Comment != "IOMMU-PAK/1 ZIP-STORE" {
		return nil, unsafeArchive
	}
	seen := map[string]bool{}
	var total uint64
	for _, v := range z.File {
		if z.Comment == "IOMMU-PAK/1 ZIP-STORE" && v.Method != zip.Store {
			return nil, unsafeArchive
		}
		n := strings.TrimSuffix(v.Name, "/")
		if seen[n] || !safeName(n) || v.Flags&1 != 0 || (!v.Mode().IsRegular() && !v.Mode().IsDir()) || v.UncompressedSize64 > maxMember || v.CompressedSize64 > uint64(size) || v.UncompressedSize64 > max(1<<20, v.CompressedSize64*200) {
			return nil, unsafeArchive
		}
		total += v.UncompressedSize64
		if total > maxArchive {
			return nil, unsafeArchive
		}
		seen[n] = true
	}
	return z, nil
}

type exact struct {
	r    io.Reader
	left int64
}

func (x *exact) Read(p []byte) (int, error) {
	n, e := x.r.Read(p[:min(int64(len(p)), x.left+1)])
	x.left -= int64(n)
	if x.left < 0 || e == io.EOF && x.left != 0 {
		return 0, unsafeArchive
	}
	return n, e
}

type archiveVisitor func(string, int64, bool, io.Reader) error

func (m *Manager) unpack(from, to string) error {
	f, err := m.open(from)
	if err != nil {
		return err
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil || !st.Mode().IsRegular() {
		return denied
	}
	err = m.stageTree(to, func(target *Manager) error {
		dirs := map[string]bool{".": true}
		var ensure func(string) error
		ensure = func(dir string) error {
			if dirs[dir] {
				return nil
			}
			if len(dirs) >= maxFiles {
				return unsafeArchive
			}
			if err := ensure(path.Dir(dir)); err != nil {
				return err
			}
			parent, err := target.parent(dir)
			if err != nil {
				return err
			}
			defer parent.Close()
			if err = unix.Mkdirat(fd(parent), path.Base(dir), 0700); err != nil {
				return err
			}
			dirs[dir] = true
			return parent.Sync()
		}
		extract := func(name string, size int64, dir bool, r io.Reader) error {
			if err := m.cancelled(); err != nil {
				return err
			}
			name = strings.TrimSuffix(name, "/")
			if !safeName(name) || strings.Count(name, "/") >= 64 || !m.allowed(path.Join(to, name)) {
				return unsafeArchive
			}
			if dir {
				if size != 0 {
					return unsafeArchive
				}
				return ensure(name)
			}
			if err := ensure(path.Dir(name)); err != nil {
				return err
			}
			if err := m.available(size); err != nil {
				return err
			}
			return target.publish(name, &exact{r, size})
		}
		if e := m.visitArchive(f, []string{from}, false, extract); e != nil {
			return e
		}
		after, e := f.Stat()
		if e != nil || st.Size() != after.Size() || !st.ModTime().Equal(after.ModTime()) {
			return errors.New("archive changed")
		}
		return nil
	})
	if err != nil {
		return err
	}
	return m.created("unpack", to)
}

func (m *Manager) archive(f *os.File, args []string, check bool) error {
	return m.visitArchive(f, args, check, nil)
}
func (m *Manager) visitArchive(f *os.File, args []string, check bool, handler archiveVisitor) error {
	st, e := f.Stat()
	if e != nil {
		return e
	}
	var magic [4]byte
	f.ReadAt(magic[:], 0)
	visit := func(name string, size int64, dir bool, r io.Reader) error {
		if handler != nil {
			return handler(name, size, dir, r)
		}
		if len(args) == 3 {
			if name != args[1] || dir {
				return denied
			}
			if e := m.publish(args[2], &exact{r, size}); e != nil {
				return e
			}
			return m.created("extract", args[2])
		}
		if check {
			if !dir {
				_, e := io.Copy(io.Discard, &exact{r, size})
				return e
			}
			return nil
		}
		return m.emit(struct {
			Name      string
			Size      int64
			Directory bool
		}{name, size, dir})
	}
	if string(magic[:2]) == "PK" {
		z, e := limitedZip(f, st.Size())
		if e != nil {
			return e
		}
		for _, v := range z.File {
			if len(args) == 3 && v.Name != args[1] {
				continue
			}
			r, e := v.Open()
			if e != nil {
				return e
			}
			e = visit(v.Name, int64(v.UncompressedSize64), v.FileInfo().IsDir(), r)
			r.Close()
			if e != nil {
				return e
			}
			if len(args) == 3 {
				return nil
			}
		}
	} else {
		var r io.Reader = f
		if len(args) == 3 {
			if e := m.archive(f, args[:1], true); e != nil {
				return e
			}
			if _, e := f.Seek(0, 0); e != nil {
				return e
			}
		}
		limit := int64(maxArchive + 8<<20)
		if magic[0] == 31 && magic[1] == 139 {
			gz, e := gzip.NewReader(f)
			if e != nil {
				return e
			}
			defer gz.Close()
			r = gz
			if st.Size() < limit/200 {
				limit = max(1<<20, st.Size()*200)
			}
		}
		budget := &io.LimitedReader{R: r, N: limit + 1}
		tr := tar.NewReader(budget)
		seen := map[string]bool{}
		var total int64
		for {
			h, e := tr.Next()
			if e == io.EOF {
				break
			}
			if e != nil {
				return e
			}
			n := strings.TrimSuffix(h.Name, "/")
			total += h.Size
			if !safeName(n) || seen[n] || len(seen) >= maxFiles || h.Size > maxMember || total > maxArchive || h.Typeflag != tar.TypeReg && h.Typeflag != tar.TypeDir {
				return unsafeArchive
			}
			seen[n] = true
			if len(args) == 3 && n != args[1] {
				continue
			}
			if e = visit(n, h.Size, h.FileInfo().IsDir(), tr); e != nil {
				return e
			}
			if len(args) == 3 {
				return nil
			}
		}
		if _, e := io.Copy(io.Discard, budget); e != nil {
			return e
		}
		if budget.N == 0 || len(seen) == 0 {
			return unsafeArchive
		}
	}
	if len(args) == 3 {
		return os.ErrNotExist
	}
	if check {
		return m.emit("ok")
	}
	return nil
}
