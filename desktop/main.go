// Creator DWG for Windows: serves the DWG to DXF + PDF tool on this PC only
// (http://127.0.0.1:47815) and opens it in the default browser.
package main

import (
	"embed"
	"io/fs"
	"mime"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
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
