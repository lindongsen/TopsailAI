//go:build unix

package node

import (
	"os/exec"
	"syscall"
)

// configureProcessGroup starts the child in its own process group.
//
// The group is what makes the timeout kill complete. A wrapper such as
// `sh -c 'sleep 100'` starts the real work as a child of the shell, so signalling only
// the shell leaves the work running as an orphan that keeps burning CPU after the
// caller was told the request timed out. With its own group, one signal reaches every
// descendant that did not deliberately leave the group.
//
// Setpgid is used rather than Setsid because a session leader that allocates a
// controlling terminal can be stopped by a terminal signal, and the Node has no
// terminal to give it.
func configureProcessGroup(command *exec.Cmd) {
	if command.SysProcAttr == nil {
		command.SysProcAttr = &syscall.SysProcAttr{}
	}
	command.SysProcAttr.Setpgid = true
}

// killProcessGroup kills the child and every process in its group.
//
// The negative pid is what addresses the group rather than the process. A failure is
// ignored on purpose: the process may already have exited between the timeout firing
// and this call, and reporting that as an error would replace the timeout the caller
// needs to see with a kill failure it cannot act on.
func killProcessGroup(command *exec.Cmd) {
	if command.Process == nil {
		return
	}
	pid := command.Process.Pid
	_ = syscall.Kill(-pid, syscall.SIGKILL)
	_ = command.Process.Kill()
}
