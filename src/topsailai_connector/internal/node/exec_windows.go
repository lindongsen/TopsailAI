//go:build windows

package node

import (
	"os/exec"
	"strconv"
	"syscall"
)

// createNewProcessGroup is the Windows creation flag that makes the child the root of
// a new process group, so a console signal can address the whole tree.
const createNewProcessGroup = 0x00000200

// configureProcessGroup starts the child in its own process group.
//
// Windows has no negative-pid equivalent, so the group is created here and the tree is
// terminated by `taskkill /T` in killProcessGroup. Creating the group is still worth
// doing: without it the child shares the Node's group and a console control event
// aimed at the tree would reach the Node itself.
func configureProcessGroup(command *exec.Cmd) {
	if command.SysProcAttr == nil {
		command.SysProcAttr = &syscall.SysProcAttr{}
	}
	command.SysProcAttr.CreationFlags |= createNewProcessGroup
}

// killProcessGroup kills the child and every descendant.
//
// `taskkill /T` walks the process tree, which is the only portable way on Windows to
// reach a grandchild: a wrapper such as `cmd /c timeout 100` starts the real work as a
// child of `cmd`, so killing only `cmd` leaves the work running. `/F` forces
// termination, because a console process that ignores a polite request would otherwise
// outlive the timeout.
//
// The direct Kill is kept as a fallback for the case where taskkill is unavailable or
// refuses, so a timeout always ends the process the Node started even when the tree
// walk fails.
func killProcessGroup(command *exec.Cmd) {
	if command.Process == nil {
		return
	}
	pid := strconv.Itoa(command.Process.Pid)
	_ = exec.Command("taskkill", "/T", "/F", "/PID", pid).Run()
	_ = command.Process.Kill()
}
