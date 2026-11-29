//go:build !unix && !windows

package node

import "os/exec"

// configureProcessGroup does nothing on a platform with no process-group concept.
//
// The Node targets Linux, macOS and Windows. This file exists so a build for any other
// platform still compiles instead of failing on a missing symbol, and so the absence of
// group control is visible here rather than discovered as a link error.
func configureProcessGroup(command *exec.Cmd) {}

// killProcessGroup kills the direct child only.
//
// A descendant may survive on such a platform. That limitation is stated rather than
// hidden: the platforms the product supports all have a group or a tree walk, and this
// branch is a compile fallback, not a supported deployment.
func killProcessGroup(command *exec.Cmd) {
	if command.Process == nil {
		return
	}
	_ = command.Process.Kill()
}
