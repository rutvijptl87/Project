//go:build windows

package main

import (
	"os/exec"
	"syscall"
)

func openBrowser(u string) {
	cmd := exec.Command("rundll32", "url.dll,FileProtocolHandler", u)
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	_ = cmd.Start()
}

// reveal opens Explorer with the file selected.
func reveal(path string) {
	cmd := exec.Command("explorer", "/select,", path)
	_ = cmd.Start()
}
