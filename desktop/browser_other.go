//go:build !windows

package main

import (
	"os/exec"
	"path/filepath"
)

func openBrowser(u string) { _ = exec.Command("xdg-open", u).Start() }

func reveal(path string) { _ = exec.Command("xdg-open", filepath.Dir(path)).Start() }
