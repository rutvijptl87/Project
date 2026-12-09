// Creator DWG for Windows: serves the DWG to DXF + PDF tool on this PC only
// (http://127.0.0.1:47815) and opens it in the default browser.
package main

import (
	"embed"
	"fmt"
	"io"
	"io/fs"
	"mime"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"time"
)

//go:embed www
var site embed.FS

const addr = "127.0.0.1:47815"

var lastPing atomic.Int64

func main() {
	start := ""
	if len(os.Args) > 1 {
		if st, err := os.Stat(os.Args[1]); err == nil && !st.IsDir() {
			start, _ = filepath.Abs(os.Args[1])
		}
	}
	ln, err := net.Listen("tcp", addr)
	if err != nil {
		// already running: just open another tab
		openBrowser("http://" + addr + "/")
		return
	}
	_ = mime.AddExtensionType(".wasm", "application/wasm")
	_ = mime.AddExtensionType(".js", "text/javascript; charset=utf-8")

	root, _ := fs.Sub(site, "www")
	files := http.FileServer(http.FS(root))
	served := false
	mux := http.NewServeMux()
	mux.HandleFunc("/api/ping", func(w http.ResponseWriter, r *http.Request) {
		lastPing.Store(time.Now().Unix())
		w.WriteHeader(204)
	})
	mux.HandleFunc("/api/startfile", func(w http.ResponseWriter, r *http.Request) {
		lastPing.Store(time.Now().Unix())
		if start == "" || served {
			w.WriteHeader(204)
			return
		}
		served = true
		w.Header().Set("X-File-Name", url.PathEscape(filepath.Base(start)))
		w.Header().Set("Cache-Control", "no-store")
		http.ServeFile(w, r, start)
	})
	// share fallback: save the file in Downloads\Creator DWG and select it in Explorer
	mux.HandleFunc("/api/reveal", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || !strings.HasPrefix(r.Header.Get("Origin")+"http://"+addr, "http://"+addr) {
			http.Error(w, "bad request", 400)
			return
		}
		name, err := url.PathUnescape(r.Header.Get("X-File-Name"))
		name = filepath.Base(strings.TrimSpace(name))
		if err != nil || name == "" || name == "." || strings.ContainsAny(name, `\/:*?"<>|`) {
			http.Error(w, "bad name", 400)
			return
		}
		home, _ := os.UserHomeDir()
		dir := filepath.Join(home, "Downloads", "Creator DWG")
		if err := os.MkdirAll(dir, 0o755); err != nil {
			http.Error(w, err.Error(), 500)
			return
		}
		ext := filepath.Ext(name)
		base := strings.TrimSuffix(name, ext)
		path := filepath.Join(dir, name)
		for i := 2; ; i++ {
			if _, err := os.Stat(path); os.IsNotExist(err) {
				break
			}
			path = filepath.Join(dir, fmt.Sprintf("%s (%d)%s", base, i, ext))
		}
		f, err := os.Create(path)
		if err == nil {
			_, err = io.Copy(f, http.MaxBytesReader(w, r.Body, 1<<30))
			f.Close()
		}
		if err != nil {
			http.Error(w, err.Error(), 500)
			return
		}
		reveal(path)
		w.Write([]byte(`Downloads\Creator DWG`))
	})
	mux.Handle("/", http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-cache")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		files.ServeHTTP(w, r)
	}))

	lastPing.Store(time.Now().Unix() + 60) // first minute to open the browser
	go func() {
		for range time.Tick(5 * time.Second) {
			if time.Now().Unix()-lastPing.Load() > 45 {
				os.Exit(0) // browser tab closed
			}
		}
	}()
	openBrowser("http://" + addr + "/")
	srv := &http.Server{Handler: mux, ReadHeaderTimeout: 10 * time.Second}
	_ = srv.Serve(ln)
}
