package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"golang.org/x/sys/unix"
	"io"
	"os"
	"os/signal"
	"path"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unicode/utf8"
)

const private = ".unifa"

type Manager struct {
	revalidate  func() error
	ctx         context.Context
	gate        func() error
	progress    func(int64) error
	output      func(any) error
	root, store *os.File
	state       State
}
type State struct {
	Marks      map[string]Mark `json:",omitempty"`
	Pending    *Action
	Undo, Redo []Action
	Protected  map[string]bool
	Trash      map[string]Action
	IDs        map[string]string
}
type Action struct{ Op, From, To, Key, At string }

func id() string        { var b [16]byte; rand.Read(b[:]); return hex.EncodeToString(b[:]) }
func fd(f *os.File) int { return int(f.Fd()) }
func at(dir *os.File, p string, flags int, mode uint64) (*os.File, error) {
	if flags&unix.O_PATH == 0 {
		flags |= unix.O_NONBLOCK
	}
	n, e := unix.Openat2(fd(dir), p, &unix.OpenHow{Flags: uint64(flags | unix.O_CLOEXEC), Mode: mode, Resolve: unix.RESOLVE_BENEATH | unix.RESOLVE_NO_SYMLINKS | unix.RESOLVE_NO_XDEV})
	if e != nil {
		return nil, e
	}
	return os.NewFile(uintptr(n), p), nil
}
func start(root string) (*Manager, error) {
	raw, e := unix.Openat2(unix.AT_FDCWD, root, &unix.OpenHow{
		Flags: unix.O_RDONLY | unix.O_DIRECTORY | unix.O_CLOEXEC, Resolve: unix.RESOLVE_NO_SYMLINKS,
	})
	if e != nil {
		return nil, e
	}
	f := os.NewFile(uintptr(raw), root)
	actual, e := os.Readlink("/proc/self/fd/" + strconv.Itoa(fd(f)))
	if e != nil {
		f.Close()
		return nil, e
	}
	for _, part := range strings.Split(actual, "/") {
		if reserved(part) {
			f.Close()
			return nil, denied
		}
	}
	m := &Manager{root: f}
	good := false
	defer func() {
		if !good {
			m.close()
		}
	}()
	if e = unix.Mkdirat(fd(f), private, 0700); e != nil && !errors.Is(e, unix.EEXIST) {
		return nil, e
	}
	m.store, e = at(f, private, unix.O_DIRECTORY, 0)
	if e != nil {
		return nil, e
	}
	var st unix.Stat_t
	if unix.Fstat(fd(m.store), &st) != nil || st.Uid != uint32(os.Geteuid()) || st.Mode&0077 != 0 {
		return nil, errors.New("private state permissions")
	}
	if e = unix.Flock(fd(m.store), unix.LOCK_EX|unix.LOCK_NB); e != nil {
		return nil, e
	}
	m.state = State{Protected: map[string]bool{}, IDs: map[string]string{}, Trash: map[string]Action{}}
	s, e := at(m.store, "state", unix.O_RDONLY, 0)
	if e == nil {
		defer s.Close()
		st, err := s.Stat()
		if err != nil || !st.Mode().IsRegular() || st.Size() > maxState {
			return nil, denied
		}
		dec := json.NewDecoder(io.LimitReader(s, maxState+1))
		e = dec.Decode(&m.state)
		if dec.Decode(new(any)) != io.EOF {
			return nil, denied
		}
		for _, uid := range m.state.IDs {
			raw, err := hex.DecodeString(uid)
			if err != nil || len(raw) != 16 {
				return nil, denied
			}
		}
		if e != nil || m.state.Protected == nil || m.state.Trash == nil || m.state.IDs == nil {
			return nil, errors.New("invalid state")
		}
	} else if !errors.Is(e, unix.ENOENT) {
		return nil, e
	}
	if e = m.reconcile(); e != nil {
		return nil, e
	}
	good = true
	return m, nil
}
func (m *Manager) close() {
	if m.store != nil {
		m.store.Close()
	}
	m.root.Close()
}
func (m *Manager) atomic(name string, write func(*os.File) error) error {
	tmp := id()
	f, e := at(m.store, tmp, unix.O_CREAT|unix.O_EXCL|unix.O_WRONLY, 0600)
	if e != nil {
		return e
	}
	defer unix.Unlinkat(fd(m.store), tmp, 0)
	defer f.Close()
	if e = write(f); e != nil {
		return e
	}
	if e = f.Sync(); e != nil {
		return e
	}
	if e = unix.Renameat(fd(m.store), tmp, fd(m.store), name); e != nil {
		return e
	}
	return m.store.Sync()
}
func (m *Manager) save() error {
	return m.atomic("state", func(f *os.File) error {
		if e := json.NewEncoder(f).Encode(m.state); e != nil {
			return e
		}
		n, e := f.Seek(0, io.SeekCurrent)
		if n > maxState {
			return errors.New("metadata limit reached")
		}
		return e
	})
}
func (m *Manager) log(a Action) error {
	f, e := at(m.store, "events", unix.O_WRONLY|unix.O_APPEND|unix.O_CREAT, 0600)
	if e != nil {
		return e
	}
	defer f.Close()
	a.At = time.Now().UTC().Format(time.RFC3339Nano)
	if e = json.NewEncoder(f).Encode(a); e != nil {
		return e
	}
	return f.Sync()
}

var denied = errors.New("restricted path or file type")

func ext(p string) string { return strings.ToLower(strings.TrimPrefix(path.Ext(p), ".")) }
func valid(p string) bool {
	if !utf8.ValidString(p) || p == "" || p != path.Clean(p) || path.IsAbs(p) || strings.ContainsRune(p, 0) {
		return false
	}
	for _, s := range strings.Split(p, "/") {
		if s == ".." || reserved(s) || system[ext(s)] {
			return false
		}
	}
	return true
}
func (m *Manager) allowed(p string) bool {
	if !valid(p) {
		return false
	}
	for k := range m.state.Protected {
		if p == k || strings.HasPrefix(p, k+"/") {
			return false
		}
	}
	return true
}
func (m *Manager) open(p string) (*os.File, error) {
	if !m.allowed(p) {
		return nil, denied
	}
	pin, e := at(m.root, p, unix.O_PATH, 0)
	if e != nil {
		return nil, e
	}
	defer pin.Close()
	var s unix.Stat_t
	if e = unix.Fstat(fd(pin), &s); e != nil {
		return nil, e
	}
	if s.Mode&unix.S_IFMT != unix.S_IFDIR && (s.Mode&unix.S_IFMT != unix.S_IFREG || s.Nlink != 1) {
		return nil, denied
	}
	return os.Open("/proc/self/fd/" + strconv.Itoa(fd(pin)))
}
func key(f *os.File) string {
	var s unix.Statx_t
	if unix.Statx(fd(f), "", unix.AT_EMPTY_PATH, unix.STATX_BASIC_STATS|unix.STATX_BTIME, &s) != nil {
		return ""
	}
	return fmt.Sprintf("%d:%d:%d:%d:%d", s.Dev_major, s.Dev_minor, s.Ino, s.Btime.Sec, s.Btime.Nsec)
}
func (m *Manager) emit(v any) error {
	if m.output != nil {
		return m.output(v)
	}
	return json.NewEncoder(os.Stdout).Encode(v)
}
func (m *Manager) run(a []string) error {
	if len(a) == 0 {
		return denied
	}
	op := a[0]
	a = a[1:]
	count, ok := map[string]int{"volumes": 0, "volume-list": 3, "volume-import": 5, "volume-export": 5, "home": 0, "annotate": 3, "move-if": 3, "trash-if": 2, "copy-if": 3, "restore-as": 2, "versions": 1, "template": 2, "unpack": 2, "query": 2, "rename-if": 3, "pack": 2, "touch": 1, "put": 2, "handoff": 2, "mark": 3, "marks": 0, "space": 1, "exact": 1, "list": 1, "inspect": 1, "archive": 1, "extract": 3, "copy": 2, "move": 2, "mkdir": 1, "trash": 1, "restore": 1, "bin": 0, "undo": 0, "redo": 0, "protect": 1, "unprotect": 1, "index": 0, "index-text": 0, "find": 1, "duplicates": 0, "watch": 0, "history": 0, "clear-history": 0, "snapshot": 1, "recover": 3, "formats": 0, "check": 1, "hash": 1, "verify": 2}[op]
	if !ok || len(a) != count {
		return errors.New("usage: unifa ROOT annotate|move-if|copy-if|trash-if|versions|restore-as|template|unpack|query|rename-if|pack|list|inspect|archive|extract|copy|move|mkdir|trash|restore|bin|undo|redo|protect|unprotect|index|index-text|find|duplicates|watch|history|clear-history|snapshot|recover|formats|check|hash|verify ARGS")
	}
	switch op {
	case "volumes", "volume-list", "volume-import", "volume-export":
		return m.volumes(op, a)
	case "home":
		return m.home()
	case "annotate":
		return m.annotate(a[0], a[1], a[2])
	case "move-if", "trash-if", "copy-if":
		return m.selected(strings.TrimSuffix(op, "-if"), a)
	case "unpack":
		return m.unpack(a[0], a[1])
	case "query", "rename-if", "pack", "restore-as", "versions", "template":
		return m.workspace(op, a)
	case "touch", "put", "handoff", "mark", "marks", "space":
		return m.service(op, a)
	case "formats":
		return m.emit(map[string]any{"user": user, "system": system, "extensions": extensions})
	case "bin":
		return m.emit(m.state.Trash)
	case "history":
		f, e := at(m.store, "events", unix.O_RDONLY, 0)
		if errors.Is(e, unix.ENOENT) {
			return nil
		}
		if e != nil {
			return e
		}
		defer f.Close()
		_, e = io.Copy(os.Stdout, f)
		return e
	case "clear-history":
		return m.atomic("events", func(*os.File) error { return nil })
	case "list", "find", "exact", "index", "index-text", "watch", "duplicates":
		return m.search(op, a)
	case "inspect", "archive", "extract", "check", "hash", "verify":
		f, e := m.open(a[0])
		if e != nil {
			return e
		}
		defer f.Close()
		if op == "archive" || op == "extract" || op == "check" {
			return m.archive(f, a, op == "check")
		}
		if op == "hash" || op == "verify" {
			h, e := digest(f)
			if e != nil {
				return e
			}
			if op == "verify" && h != a[1] {
				return errors.New("checksum mismatch; recover into a new file from original or latest snapshot")
			}
			return m.emit(h)
		}
		info, e := inspect(f, a[0])
		if e != nil {
			return e
		}
		k := key(f)
		if k == "" {
			return denied
		}
		if m.state.IDs[k] == "" {
			m.state.IDs[k] = id()
			if e = m.save(); e != nil {
				return e
			}
		}
		info.ID = m.state.IDs[k]
		return m.emit(info)
	default:
		return m.change(op, a)
	}
}
func main() {
	if len(os.Args) == 3 && os.Args[2] == "ui" {
		if e := serve(os.Args[1]); e != nil {
			fmt.Fprintln(os.Stderr, e)
			os.Exit(1)
		}
		return
	}
	if len(os.Args) < 3 {
		fmt.Fprintln(os.Stderr, "unifa ROOT COMMAND [ARGS]")
		os.Exit(2)
	}
	m, e := start(os.Args[1])
	if e == nil {
		if os.Args[2] == "observe" && len(os.Args) == 4 {
			e = m.observe(os.Args[3], fd(os.Stdin), os.Stdout)
		} else if os.Args[2] == "transfer-controlled" && len(os.Args) == 6 {
			ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
			defer stop()
			e = m.controlled(ctx, os.Args[3], os.Args[4], os.Args[5], os.Stdin)
		} else if os.Args[2] == "transfer" && (len(os.Args) == 5 || len(os.Args) == 6) {
			ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
			defer stop()
			e = m.transfer(ctx, os.Args[3], os.Args[4], os.Args[5:]...)
		} else {
			e = m.run(os.Args[2:])
		}
		m.close()
	}
	if e != nil {
		fmt.Fprintln(os.Stderr, e)
		os.Exit(1)
	}
}
