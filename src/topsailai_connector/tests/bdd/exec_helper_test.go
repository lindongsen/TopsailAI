//go:build bdd

package bdd

import (
	"os"
	"testing"
)

// TestExecHelperProcess is the child side of the command.exec scenarios.
//
// It is not a test of the product: it is a program the product runs. The mode travels
// as the last positional argument rather than in the environment, because Scope.Exec
// builds the child environment itself from the parent environment, so a caller cannot
// inject a per-call variable. A positional argument survives the testing package's flag
// parsing, which stops at the first non-flag argument.
//
// The gate is the mode itself: a normal run of this test binary has no such trailing
// argument, so the function returns and the test passes without doing anything. That is
// what keeps the helper from exiting the parent process, which os.Exit would do.
func TestExecHelperProcess(t *testing.T) {
	mode := ""
	if len(os.Args) > 0 {
		mode = os.Args[len(os.Args)-1]
	}

	switch mode {
	case "echo":
		os.Stdout.WriteString("helper-stdout")
		os.Stderr.WriteString("helper-stderr")
		os.Exit(0)
	case "exit3":
		os.Exit(3)
	case "env":
		os.Stdout.WriteString(os.Getenv("CONNECTOR_NODE_TUNNEL_TOKEN"))
		os.Exit(0)
	}
}

// execHelperArgv builds the argv that runs the helper in one mode.
//
// os.Args[0] is the test binary itself, so the same program runs on Linux, Windows and
// macOS and no scenario depends on a shell being present.
func execHelperArgv(mode string) []string {
	return []string{os.Args[0], "-test.run=TestExecHelperProcess", mode}
}
