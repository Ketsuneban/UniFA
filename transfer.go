package main

import (
	"context"
	"io"
	"os"
	"path"
	"time"

	"golang.org/x/sys/unix"
)

// The private stdin pipe belongs to the scheduler. EOF means its owner died.
// Pause at chunk boundaries, including the independent verification pass.
func control(ctx context.Context, input int) func() error {
	paused := false
	return func() error {
		for {
			if e := ctx.Err(); e != nil {
				return e
			}
			timeout := 0
			if paused {
				timeout = 100
			}
			fds := []unix.PollFd{{Fd: int32(input), Events: unix.POLLIN}}
			n, e := unix.Poll(fds, timeout)
			if e == unix.EINTR {
				continue
			}
			if e != nil {
				return e
			}
			if n == 0 {
				if paused {
					continue
				}
				return nil
			}
			var b [1]byte
			n, e = unix.Read(input, b[:])
			if e == unix.EINTR {
				continue
			}
			if n != 1 || e != nil {
				return context.Canceled
			}
			switch b[0] {
			case 'P':
				paused = true
			case 'R':
				paused = false
			default:
				return context.Canceled
			}
		}
	}
}

// Unlike search, preflight must not skip inaccessible descendants.
func (m *Manager) measure(src, expected string, depth int, remaining *int64) error {
	if depth > 64 {
		return denied
	}
	if e := m.cancelled(); e != nil {
		return e
	}
	f, e := m.open(src)
	if e != nil {
		return e
	}
	defer f.Close()
	if expected != "" && key(f) != expected {
		return denied
	}
	st, e := f.Stat()
	if e != nil {
		return e
	}
	if !st.IsDir() {
		if st.Size() > *remaining {
			return unix.ENOSPC
		}
		*remaining -= st.Size()
		return nil
	}
	for {
		names, e := f.Readdirnames(128)
		if e == io.EOF {
			return nil
		}
		if e != nil {
			return e
		}
		for _, n := range names {
			if e = m.measure(path.Join(src, n), "", depth+1, remaining); e != nil {
				return e
			}
		}
	}
}

func (m *Manager) controlled(ctx context.Context, src, dst, k string, input *os.File) error {
	if k == "" || src == "." || !m.allowed(src) || !m.allowed(dst) || dst == "." {
		return denied
	}
	m.gate = control(ctx, fd(input))
	defer func() { m.gate = nil }()
	free, e := m.free()
	if e != nil {
		return e
	}
	remaining := free
	if e = m.measure(src, k, 0, &remaining); e != nil {
		return e
	}
	total := free - remaining
	if e = m.emit(map[string]int64{"total": total}); e != nil {
		return e
	}
	return m.transfer(ctx, src, dst, k)
}

type estimate struct {
	stamp   time.Time
	bytes   int64
	speed   float64
	samples int
}

func (s *estimate) sample(now time.Time, done int64) int64 {
	elapsed := now.Sub(s.stamp).Seconds()
	if s.stamp.IsZero() || elapsed > 3 || done < s.bytes {
		*s = estimate{stamp: now, bytes: done}
		return 0
	}
	if elapsed >= 0.15 {
		rate := float64(done-s.bytes) / elapsed
		if s.samples == 0 {
			s.speed = rate
		} else {
			s.speed += (rate - s.speed) * elapsed / (elapsed + 0.9)
		}
		s.stamp = now
		s.bytes = done
		s.samples++
	}
	if s.samples < 2 {
		return 0
	}
	return int64(s.speed)
}
