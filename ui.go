package main

import (
	"embed"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"os"
	"time"
)

//go:embed ui/*
var assets embed.FS

func serve(root string) error {
	m, e := start(root)
	if e != nil {
		return e
	}
	defer m.close()
	l, e := net.Listen("tcp4", "127.0.0.1:0")
	if e != nil {
		return e
	}
	host := l.Addr().String()
	token := id()
	fmt.Printf("http://%s/#%s\n", host, token)
	server := http.Server{Handler: interfaceHandler(m, host, token), ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second, IdleTimeout: 30 * time.Second}
	return server.Serve(l)
}
func interfaceHandler(m *Manager, host, token string) http.Handler {
	busy := make(chan struct{}, 1)
	allowed := set("list inspect archive extract bin restore restore-as annotate mkdir copy-if move-if trash-if pack unpack touch undo redo")
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("Referrer-Policy", "no-referrer")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
		if r.Host != host {
			http.Error(w, "host", 403)
			return
		}
		if r.Method == "GET" {
			name := r.URL.Path
			if name == "/" {
				name = "/index.html"
			}
			http.ServeFileFS(w, r, assets, "ui"+name)
			return
		}
		if r.Method != "POST" || r.URL.Path != "/api" || r.Header.Get("Authorization") != "Bearer "+token || r.Header.Get("Origin") != "http://"+host {
			http.Error(w, "session", 403)
			return
		}
		var args []string
		if json.NewDecoder(http.MaxBytesReader(w, r.Body, 32768)).Decode(&args) != nil || len(args) == 0 || !allowed[args[0]] {
			http.Error(w, "request", 400)
			return
		}
		select {
		case busy <- struct{}{}:
			defer func() { <-busy }()
		default:
			http.Error(w, "Операция уже выполняется", 409)
			return
		}
		rows := []any{}
		limited := errors.New("page limit")
		m.output = func(v any) error {
			if len(rows) >= 5000 {
				return limited
			}
			rows = append(rows, v)
			return nil
		}
		defer func() { m.output = nil }()
		e := m.run(args)
		if e != nil && e != limited {
			msg := e.Error()
			switch {
			case errors.Is(e, os.ErrExist):
				msg = "Имя уже занято"
			case errors.Is(e, denied):
				msg = "Путь недоступен"
			case errors.Is(e, os.ErrNotExist):
				msg = "Объект не найден"
			case msg == "empty history":
				msg = "История пуста"
			}
			http.Error(w, msg, 400)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{"rows": rows, "limited": e == limited})
	})
}
