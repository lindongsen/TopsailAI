package node

import (
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"topsailai_connector/internal/protocol"
)

// execHelperModeEnv names the behaviour the helper process performs.
//
// The helper is the test binary itself, re-executed with a mode, so every test runs
// the same program on Linux, macOS and Windows. A test that shelled out to `sh` would
// be a POSIX-only test, and a test that shelled out to `cmd` would be a Windows-only
// one; neither would prove the executor works on the other platform.
const execHelperModeEnv = "GO_EXEC_HELPER_MODE"

// execHelperMarkerEnv names the file the helper's grandchild writes after a delay.
const execHelperMarkerEnv = "GO_EXEC_HELPER_MARKER"

// TestExecHelperProcess is the child side of every executor test.
//
// It is not a test of the product: it is a program the product runs. It exits with
// os.Exit rather than returning, because the testing framework prints `PASS` on
// stdout when a test returns, and that line would corrupt an assertion about the
// command's own output.
func TestExecHelperProcess(t *testing.T) {
	if os.Getenv("GO_WANT_EXEC_HELPER") != "1" {
		return
	}

	switch os.Getenv(execHelperModeEnv) {
	case "echo":
		os.Stdout.WriteString("helper-stdout")
		os.Stderr.WriteString("helper-stderr")
		os.Exit(0)
	case "exit3":
		os.Exit(3)
	case "flood":
		chunk := strings.Repeat("x", 1024)
		for index := 0; index < 64; index++ {
			os.Stdout.WriteString(chunk)
		}
		os.Exit(0)
	case "env":
		os.Stdout.WriteString(os.Getenv("CONNECTOR_NODE_TUNNEL_TOKEN"))
		os.Exit(0)
	case "cwd":
		directory, err := os.Getwd()
		if err != nil {
			os.Exit(9)
		}
		os.Stdout.WriteString(directory)
		os.Exit(0)
	case "spawn":
		// The grandchild is what makes the process-group kill observable. It is
		// started without its own group, so it inherits the group the Node created
		// for the direct child. Killing only the direct child leaves it running.
		grandchild := exec.Command(os.Args[0], "-test.run=TestExecHelperProcess")
		grandchild.Env = append(os.Environ(), execHelperModeEnv+"=latewrite")
		if err := grandchild.Start(); err != nil {
			os.Exit(8)
		}
		time.Sleep(30 * time.Second)
		os.Exit(0)
	case "latewrite":
		time.Sleep(time.Second)
		_ = os.WriteFile(os.Getenv(execHelperMarkerEnv), []byte("late"), 0o644)
		os.Exit(0)
	}
	os.Exit(0)
}

// execHelperArgv builds the argv that runs the helper in one mode.
//
// The mode travels in the environment rather than in argv, because argv is the field
// under test in several cases and a mode argument would change the command line those
// cases assert.
func execHelperArgv(t *testing.T, mode string) []string {
	t.Helper()
	executable, err := os.Executable()
	if err != nil {
		t.Fatalf("os.Executable() = %v", err)
	}
	t.Setenv("GO_WANT_EXEC_HELPER", "1")
	t.Setenv(execHelperModeEnv, mode)
	return []string{executable, "-test.run=TestExecHelperProcess"}
}

// TestExecRunsACommandAndSeparatesItsStreams checks that stdout and stderr arrive on
// their own streams and that a zero exit status is reported as zero.
//
// The separation is what makes a pipeline usable: a caller that pipes stdout must not
// receive the command's diagnostics in the same stream.
func TestExecRunsACommandAndSeparatesItsStreams(t *testing.T) {
	root, _ := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	result, err := scope.Exec(execHelperArgv(t, "echo"), "", 10*time.Second, DefaultExecOutputBytes)
	if err != nil {
		t.Fatalf("Exec() = %v, want nil", err)
	}
	if string(result.Stdout) != "helper-stdout" {
		t.Errorf("Stdout = %q, want %q", result.Stdout, "helper-stdout")
	}
	if string(result.Stderr) != "helper-stderr" {
		t.Errorf("Stderr = %q, want %q", result.Stderr, "helper-stderr")
	}
	if result.ExitCode != 0 {
		t.Errorf("ExitCode = %d, want 0", result.ExitCode)
	}
	if result.Truncated {
		t.Error("Truncated = true, want false")
	}
}

// TestExecReportsANonZeroExitStatusAsSuccess checks that a command that exits non-zero
// is a successful execution carrying the status, not a Node failure.
//
// `grep` exits 1 to mean "no match". Reporting that as a Node error would make
// ordinary use look broken and would leave a caller unable to tell "the command ran
// and said no" from "the command never ran".
func TestExecReportsANonZeroExitStatusAsSuccess(t *testing.T) {
	root, _ := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	result, err := scope.Exec(execHelperArgv(t, "exit3"), "", 10*time.Second, DefaultExecOutputBytes)
	if err != nil {
		t.Fatalf("Exec() = %v, want nil; a non-zero exit status is not a Node failure", err)
	}
	if result.ExitCode != 3 {
		t.Errorf("ExitCode = %d, want 3", result.ExitCode)
	}
}

// TestExecCapsTheCombinedOutput checks that output past the cap is discarded and
// reported, and that the command is not killed for being talkative.
//
// The cap is shared between the two streams, so the documented number is the cap on
// what the caller receives rather than twice that.
func TestExecCapsTheCombinedOutput(t *testing.T) {
	root, _ := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	const cap = 1024
	result, err := scope.Exec(execHelperArgv(t, "flood"), "", 10*time.Second, cap)
	if err != nil {
		t.Fatalf("Exec() = %v, want nil; a talkative command is not a failure", err)
	}
	if len(result.Stdout) != cap {
		t.Errorf("len(Stdout) = %d, want %d", len(result.Stdout), cap)
	}
	if !result.Truncated {
		t.Error("Truncated = false, want true")
	}
	if result.ExitCode != 0 {
		t.Errorf("ExitCode = %d, want 0; the command ran to completion", result.ExitCode)
	}
}

// TestExecKillsTheWholeProcessGroupOnTimeout checks that a timeout ends the
// grandchild as well as the direct child.
//
// The helper starts a grandchild that writes a marker after one second and then
// sleeps. The timeout fires long before that. If only the direct child were killed,
// the grandchild would survive and write the marker, so the marker's absence is the
// evidence that the group was killed rather than the process.
func TestExecKillsTheWholeProcessGroupOnTimeout(t *testing.T) {
	root, _ := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	marker := filepath.Join(t.TempDir(), "late-marker")
	t.Setenv(execHelperMarkerEnv, marker)

	started := time.Now()
	_, err := scope.Exec(execHelperArgv(t, "spawn"), "", 300*time.Millisecond, DefaultExecOutputBytes)
	if err == nil {
		t.Fatal("Exec() = nil error, want a timeout refusal")
	}
	if code := CodeOf(err); code != protocol.CodeNodeTimeout {
		t.Fatalf("CodeOf(Exec()) = %v, want %v", code, protocol.CodeNodeTimeout)
	}
	if elapsed := time.Since(started); elapsed > 10*time.Second {
		t.Fatalf("Exec() took %s, want the timeout to return promptly", elapsed)
	}

	// The grandchild writes at one second. Waiting past that is what turns "the
	// marker is absent" into evidence rather than a race.
	time.Sleep(2 * time.Second)
	if _, statErr := os.Stat(marker); statErr == nil {
		t.Fatal("the grandchild wrote its marker after the timeout, so the process group was not killed")
	}
}

// TestExecRefusesAnEmptyArgv checks that a command with no program name is refused
// before anything is started.
func TestExecRefusesAnEmptyArgv(t *testing.T) {
	root, _ := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	_, err := scope.Exec(nil, "", time.Second, DefaultExecOutputBytes)
	if err == nil {
		t.Fatal("Exec(nil) = nil error, want a refusal")
	}
	if code := CodeOf(err); code != protocol.CodeInvalidArgument {
		t.Fatalf("CodeOf(Exec(nil)) = %v, want %v", code, protocol.CodeInvalidArgument)
	}
}

// TestExecRefusesAnArgvThatBreaksTheGrammar checks the shape rules that are refused
// rather than repaired.
//
// A NUL byte is refused because it truncates the argument at the syscall boundary, so
// the checked value and the executed value would differ. An oversized argv is refused
// because it would grow the Node's memory and its log line without limit.
func TestExecRefusesAnArgvThatBreaksTheGrammar(t *testing.T) {
	root, _ := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	tooMany := make([]string, MaxArgvCount+1)
	for index := range tooMany {
		tooMany[index] = "a"
	}

	cases := map[string][]string{
		"empty program name": {"", "argument"},
		"nul byte":           {"program", "a\x00b"},
		"too many elements":  tooMany,
		"too many bytes":     {"program", strings.Repeat("a", MaxArgvBytes+1)},
	}

	for name, argv := range cases {
		t.Run(name, func(t *testing.T) {
			_, err := scope.Exec(argv, "", time.Second, DefaultExecOutputBytes)
			if err == nil {
				t.Fatal("Exec() = nil error, want a refusal")
			}
			if code := CodeOf(err); code != protocol.CodeInvalidArgument {
				t.Fatalf("CodeOf(Exec()) = %v, want %v", code, protocol.CodeInvalidArgument)
			}
		})
	}
}

// TestExecReportsAMissingProgramAsNotFound checks that a program that does not exist
// is not_found rather than internal.
//
// The distinction is what a caller can act on: not_found says the program is not on
// this machine, while internal says the Node has a defect and retrying is pointless.
func TestExecReportsAMissingProgramAsNotFound(t *testing.T) {
	root, _ := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	_, err := scope.Exec([]string{"connector-test-program-that-does-not-exist"}, "", time.Second, DefaultExecOutputBytes)
	if err == nil {
		t.Fatal("Exec() = nil error, want a refusal")
	}
	if code := CodeOf(err); code != protocol.CodeNotFound {
		t.Fatalf("CodeOf(Exec()) = %v, want %v", code, protocol.CodeNotFound)
	}
}

// TestExecRunsInTheScopeRootByDefault checks that an empty working directory is the
// scope root, so a caller does not have to name it.
func TestExecRunsInTheScopeRootByDefault(t *testing.T) {
	root, _ := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	result, err := scope.Exec(execHelperArgv(t, "cwd"), "", 10*time.Second, DefaultExecOutputBytes)
	if err != nil {
		t.Fatalf("Exec() = %v, want nil", err)
	}
	if got := string(result.Stdout); got != root {
		t.Errorf("working directory = %q, want the scope root %q", got, root)
	}
}

// TestExecRunsInAValidatedSubdirectory checks that a named working directory is
// resolved inside the scope and used.
func TestExecRunsInAValidatedSubdirectory(t *testing.T) {
	root, _ := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	result, err := scope.Exec(execHelperArgv(t, "cwd"), "sub", 10*time.Second, DefaultExecOutputBytes)
	if err != nil {
		t.Fatalf("Exec() = %v, want nil", err)
	}
	want := filepath.Join(root, "sub")
	if got := string(result.Stdout); got != want {
		t.Errorf("working directory = %q, want %q", got, want)
	}
}

// TestExecRefusesAWorkingDirectoryThatIsNotADirectory checks that a file cannot be
// used as a working directory.
func TestExecRefusesAWorkingDirectoryThatIsNotADirectory(t *testing.T) {
	root, _ := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	_, err := scope.Exec(execHelperArgv(t, "cwd"), "inside.txt", 10*time.Second, DefaultExecOutputBytes)
	if err == nil {
		t.Fatal("Exec() = nil error, want a refusal")
	}
	if code := CodeOf(err); code != protocol.CodeInvalidArgument {
		t.Fatalf("CodeOf(Exec()) = %v, want %v", code, protocol.CodeInvalidArgument)
	}
}

// TestExecRefusesAWorkingDirectoryThatEscapesTheScope checks that the fence applies to
// the working directory as well as to a file path.
//
// Starting a command in a directory the policy never named would be a second,
// unvalidated scope. Two spellings are covered because they are refused by different
// layers: a `..` component is refused by the path grammar before anything is opened,
// and a symlink that leaves the root is refused by the root handle itself.
func TestExecRefusesAWorkingDirectoryThatEscapesTheScope(t *testing.T) {
	root, outside := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	t.Run("dot-dot component", func(t *testing.T) {
		_, err := scope.Exec(execHelperArgv(t, "cwd"), "../scope-secret", 10*time.Second, DefaultExecOutputBytes)
		if err == nil {
			t.Fatal("Exec() = nil error, want a refusal")
		}
		if code := CodeOf(err); code != protocol.CodeInvalidArgument {
			t.Fatalf("CodeOf(Exec()) = %v, want %v", code, protocol.CodeInvalidArgument)
		}
	})

	t.Run("symlink out of the root", func(t *testing.T) {
		mustSymlink(t, outside, filepath.Join(root, "escape"))

		_, err := scope.Exec(execHelperArgv(t, "cwd"), "escape", 10*time.Second, DefaultExecOutputBytes)
		if err == nil {
			t.Fatal("Exec() = nil error, want a refusal")
		}
		if code := CodeOf(err); code != protocol.CodeDenied {
			t.Fatalf("CodeOf(Exec()) = %v, want %v", code, protocol.CodeDenied)
		}
	})
}

// TestExecRefusesAnAbsentScope checks that a scope whose directory does not exist
// answers not_found, the same answer its read operations give.
func TestExecRefusesAnAbsentScope(t *testing.T) {
	missing := filepath.Join(t.TempDir(), "not-created")
	scope, err := OpenScope("gone", missing, nil, "")
	if err != nil {
		t.Fatalf("OpenScope(%q) = %v, want nil; an absent scope is tolerated", missing, err)
	}
	t.Cleanup(func() { scope.Close() })

	_, execErr := scope.Exec(execHelperArgv(t, "echo"), "", time.Second, DefaultExecOutputBytes)
	if execErr == nil {
		t.Fatal("Exec() = nil error, want a refusal")
	}
	if code := CodeOf(execErr); code != protocol.CodeNotFound {
		t.Fatalf("CodeOf(Exec()) = %v, want %v", code, protocol.CodeNotFound)
	}
}

// TestChildEnvironmentDropsEveryConnectorVariable checks the scrub that keeps the
// Node's own secrets out of a child process.
//
// The Node's environment holds CONNECTOR_NODE_TUNNEL_TOKEN, a Server-wide credential.
// A child that inherited it would hand that secret to any command a caller runs.
func TestChildEnvironmentDropsEveryConnectorVariable(t *testing.T) {
	parent := []string{
		"PATH=/usr/bin",
		"HOME=/home/me",
		"CONNECTOR_NODE_TUNNEL_TOKEN=server-wide-secret",
		"CONNECTOR_NODE_CONFIG_DIR=/etc/connector",
		"connector_lowercase=kept-because-the-prefix-is-upper-case",
		"NOT_CONNECTOR=kept",
	}

	child := childEnvironment(parent)

	for _, entry := range child {
		if strings.HasPrefix(strings.ToUpper(entry), "CONNECTOR_") {
			t.Fatalf("child environment kept %q, want every CONNECTOR_* variable dropped", entry)
		}
	}
	for _, wanted := range []string{"PATH=/usr/bin", "HOME=/home/me", "NOT_CONNECTOR=kept"} {
		found := false
		for _, entry := range child {
			if entry == wanted {
				found = true
				break
			}
		}
		if !found {
			t.Errorf("child environment dropped %q, want it kept", wanted)
		}
	}
}

// TestExecChildCannotReadTheTunnelToken checks the scrub end to end: a command that
// prints the variable prints nothing.
//
// The unit test above proves the filter; this one proves the filter is applied to the
// process that actually runs.
func TestExecChildCannotReadTheTunnelToken(t *testing.T) {
	root, _ := newScopeFixture(t)
	scope := openFixtureScope(t, root)

	t.Setenv("CONNECTOR_NODE_TUNNEL_TOKEN", "server-wide-secret")

	result, err := scope.Exec(execHelperArgv(t, "env"), "", 10*time.Second, DefaultExecOutputBytes)
	if err != nil {
		t.Fatalf("Exec() = %v, want nil", err)
	}
	if len(result.Stdout) != 0 {
		t.Fatalf("the child read %q from CONNECTOR_NODE_TUNNEL_TOKEN, want nothing", result.Stdout)
	}
}

// TestMarshalExecResultUsesTheDocumentedFieldNames checks the wire shape, because a
// field name is a contract a caller parses.
func TestMarshalExecResultUsesTheDocumentedFieldNames(t *testing.T) {
	payload, err := marshalExecResult(ExecResult{
		Stdout:    []byte("out"),
		Stderr:    []byte("err"),
		ExitCode:  7,
		Truncated: true,
	})
	if err != nil {
		t.Fatalf("marshalExecResult() = %v, want nil", err)
	}

	var decoded map[string]any
	if err := json.Unmarshal(payload, &decoded); err != nil {
		t.Fatalf("decode payload: %v", err)
	}
	for _, field := range []string{"stdout", "stderr", "exit_code", "truncated"} {
		if _, present := decoded[field]; !present {
			t.Errorf("payload has no %q field; got %v", field, decoded)
		}
	}
	if decoded["exit_code"] != float64(7) {
		t.Errorf("exit_code = %v, want 7", decoded["exit_code"])
	}
	if decoded["truncated"] != true {
		t.Errorf("truncated = %v, want true", decoded["truncated"])
	}
}

// TestExecLimitsResolveTheDefaults checks that an unset bound becomes the documented
// default rather than zero.
//
// A zero timeout would kill every command immediately, which is the defect the
// substitution exists to prevent.
func TestExecLimitsResolveTheDefaults(t *testing.T) {
	resolved := ExecLimits{}.resolved()
	if resolved.Timeout != DefaultExecTimeout {
		t.Errorf("Timeout = %s, want %s", resolved.Timeout, DefaultExecTimeout)
	}
	if resolved.OutputBytes != DefaultExecOutputBytes {
		t.Errorf("OutputBytes = %d, want %d", resolved.OutputBytes, DefaultExecOutputBytes)
	}

	explicit := ExecLimits{Timeout: 5 * time.Second, OutputBytes: 2048}.resolved()
	if explicit.Timeout != 5*time.Second {
		t.Errorf("Timeout = %s, want 5s", explicit.Timeout)
	}
	if explicit.OutputBytes != 2048 {
		t.Errorf("OutputBytes = %d, want 2048", explicit.OutputBytes)
	}
}
