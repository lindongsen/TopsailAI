//go:build integration

package integration

import (
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"testing"
	"time"

	"topsailai_connector/internal/protocol"
	"topsailai_connector/internal/security"
	"topsailai_connector/internal/server/cli"
)

// execLiveFixture is one live Server and one live Node whose policy grants `exec`
// on a second scope.
//
// The scope is separate from the `project` scope the other tests use, because
// widening `project` would change the assumption `TestEndToEndRefusesAnUngrantedPermission`
// relies on: that scope grants `read` only, and the refusal it asserts is a real
// refusal rather than a grant that happens to be missing one permission.
//
// The Node runs in this process, but the command runs in a child process of it, so
// the process boundary that matters for `command.exec` is present: the argv crosses
// the wire, is verified by the Node, and is executed by the operating system.
type execLiveFixture struct {
	serverURL        string
	clientCredential security.Credential
	nodeCredential   security.Credential
	nodeID           string
	toolDir          string
}

// newExecLiveFixture starts a Server and a Node whose policy grants exec on `tool`.
func newExecLiveFixture(t *testing.T) *execLiveFixture {
	t.Helper()

	root := t.TempDir()
	scopeDir := filepath.Join(root, "project")
	toolDir := filepath.Join(root, "tool")
	for _, directory := range []string{scopeDir, toolDir} {
		if err := os.MkdirAll(directory, 0o755); err != nil {
			t.Fatalf("create %s: %v", directory, err)
		}
	}

	// The policy grants read on `project` and exec on `tool`, so a test can prove
	// that the exec gate is a grant on one scope rather than a property of the Node.
	policyPath := filepath.Join(root, "policy.yaml")
	policy := "version: 1\nscopes:\n  project:\n    path: " + scopeDir +
		"\n  tool:\n    path: " + toolDir +
		"\ngrants:\n  - scope: project\n    permissions: [read]\n" +
		"  - scope: tool\n    permissions: [exec]\n"
	if err := os.WriteFile(policyPath, []byte(policy), 0o644); err != nil {
		t.Fatalf("write the policy file: %v", err)
	}

	fixture := newLivePair(t, root, policyPath)
	return &execLiveFixture{
		serverURL:        fixture.serverURL,
		clientCredential: fixture.clientCredential,
		nodeCredential:   fixture.nodeCredential,
		nodeID:           fixture.nodeID,
		toolDir:          toolDir,
	}
}

// options returns the CLI options for one exec request against this fixture.
func (f *execLiveFixture) options(argv []string) cli.Options {
	return cli.Options{
		ServerURL:        f.serverURL,
		ClientCredential: f.clientCredential,
		NodeCredential:   f.nodeCredential,
		NodeID:           f.nodeID,
		Operation:        protocol.OperationCommandExec,
		Scope:            security.Scope("tool"),
		Argv:             argv,
	}
}

// execResult mirrors the payload the Node returns for command.exec.
//
// The two streams are byte slices, so the JSON decoder base64-decodes them. A
// command's output is bytes rather than text, which is why the assertion compares
// bytes and not a string.
type execResult struct {
	Stdout    []byte `json:"stdout"`
	Stderr    []byte `json:"stderr"`
	ExitCode  int    `json:"exit_code"`
	Truncated bool   `json:"truncated"`
}

// shellArgv returns an argv that runs one shell command line on this platform.
//
// The executor never invokes a shell itself, so a test that wants shell semantics
// passes the shell explicitly. That is the documented contract, and it is also the
// only way one test can run on all three platforms: `sh -c` does not exist on
// Windows and `cmd /c` does not exist on POSIX.
func shellArgv(script string) []string {
	if runtime.GOOS == "windows" {
		return []string{"cmd", "/c", script}
	}
	return []string{"/bin/sh", "-c", script}
}

// TestLiveCommandExecRunsAndReturnsBothStreams drives one command.exec from the CLI
// through the Server to the Node and back over a real socket.
//
// The command writes to both streams and exits non-zero, so one request proves three
// properties at once: stdout and stderr are separated, the exit status is reported
// rather than turned into a failure, and a non-zero exit is a successful execution.
func TestLiveCommandExecRunsAndReturnsBothStreams(t *testing.T) {
	fixture := newExecLiveFixture(t)

	client := &cli.Client{HTTP: &http.Client{Timeout: 20 * time.Second}}
	envelope, err := client.Send(fixture.options(shellArgv("echo out; echo err 1>&2; exit 7")))
	if err != nil {
		t.Fatalf("send the exec: %v", err)
	}
	if !envelope.Succeeded() {
		t.Fatalf("the exec was refused with code %d and message %q", envelope.Code, envelope.Message)
	}

	var result execResult
	if err := json.Unmarshal(envelope.Data, &result); err != nil {
		t.Fatalf("decode the exec payload: %v", err)
	}
	if got := string(result.Stdout); got != "out\n" {
		t.Fatalf("stdout is %q, want %q", got, "out\n")
	}
	if got := string(result.Stderr); got != "err\n" {
		t.Fatalf("stderr is %q, want %q", got, "err\n")
	}
	if result.ExitCode != 7 {
		t.Fatalf("exit code is %d, want 7", result.ExitCode)
	}
	if result.Truncated {
		t.Fatal("a short output was reported as truncated")
	}
}

// TestLiveCommandExecRefusesAScopeWithoutTheGrant proves the exec gate is the scope's
// grant rather than a property of the Node.
//
// The same Node serves `project` with `read` only, so the identical request must be
// refused there. The refusal must be `denied` rather than `not_found`, because an
// answer that distinguished "the program does not exist" from "you may not run it"
// would let a caller probe the machine.
func TestLiveCommandExecRefusesAScopeWithoutTheGrant(t *testing.T) {
	fixture := newExecLiveFixture(t)

	options := fixture.options(shellArgv("echo nope"))
	options.Scope = security.Scope("project")

	client := &cli.Client{HTTP: &http.Client{Timeout: 20 * time.Second}}
	envelope, err := client.Send(options)
	if err != nil {
		t.Fatalf("send the exec: %v", err)
	}
	if envelope.Code != protocol.CodeDenied {
		t.Fatalf("code is %d, want %d", envelope.Code, protocol.CodeDenied)
	}
}

// TestLiveCommandExecCannotReadTheNodeSecret proves the child environment is scrubbed
// across the real wire.
//
// The Node's own environment holds CONNECTOR_NODE_TUNNEL_TOKEN, a Server-wide
// credential. A command that could read it would turn one node credential into a
// credential for every Node on the Server, so the scrub is a security property rather
// than a tidiness rule. The assertion is that the variable is absent, not that its
// value is empty: an empty variable would still be present and would still be a
// disclosure if the Node ever set one.
func TestLiveCommandExecCannotReadTheNodeSecret(t *testing.T) {
	fixture := newExecLiveFixture(t)

	script := `echo "[${CONNECTOR_NODE_TUNNEL_TOKEN-unset}]"`
	if runtime.GOOS == "windows" {
		script = `echo [%CONNECTOR_NODE_TUNNEL_TOKEN%]`
	}

	client := &cli.Client{HTTP: &http.Client{Timeout: 20 * time.Second}}
	envelope, err := client.Send(fixture.options(shellArgv(script)))
	if err != nil {
		t.Fatalf("send the exec: %v", err)
	}
	if !envelope.Succeeded() {
		t.Fatalf("the exec was refused with code %d and message %q", envelope.Code, envelope.Message)
	}

	var result execResult
	if err := json.Unmarshal(envelope.Data, &result); err != nil {
		t.Fatalf("decode the exec payload: %v", err)
	}
	// On POSIX the expansion of an unset variable is the literal "unset" marker, so
	// the output is "[unset]". On Windows an unset variable expands to nothing, so
	// the output is "[]". Both mean the variable was absent.
	want := "[unset]\n"
	if runtime.GOOS == "windows" {
		want = "[]\r\n"
	}
	if got := string(result.Stdout); got != want {
		t.Fatalf("stdout is %q, want %q: the child could read a CONNECTOR_ variable", got, want)
	}
}

// TestLiveCommandExecRefusesAnEmptyArgv proves an empty argv never reaches the wire.
//
// The CLI refuses it locally, so the Node's own refusal is unreachable through this
// path. That is defence in depth rather than a gap: the Node still refuses an empty
// argv, which `TestExecRefusesAnEmptyArgv` proves at the unit layer, and the CLI
// refuses it earlier so a malformed request is never sent.
//
// The assertion is on the wrapped ErrUsage rather than on the message alone, because
// the message is a display detail and the sentinel is the contract a caller branches
// on.
func TestLiveCommandExecRefusesAnEmptyArgv(t *testing.T) {
	fixture := newExecLiveFixture(t)

	client := &cli.Client{HTTP: &http.Client{Timeout: 20 * time.Second}}
	_, err := client.Send(fixture.options(nil))
	if err == nil {
		t.Fatal("an empty argv was accepted, want a refusal")
	}
	if !errors.Is(err, cli.ErrUsage) {
		t.Fatalf("error is %v, want it to wrap cli.ErrUsage", err)
	}
}

// TestLiveCommandExecReportsAMissingProgram proves a program that does not exist is
// `not_found` rather than `internal`.
//
// The distinction is what a caller acts on: `internal` says the Node has a defect and
// retrying is pointless, while `not_found` says the program is absent. A Node that
// reported a missing program as `internal` would send an operator looking for a bug
// that does not exist.
func TestLiveCommandExecReportsAMissingProgram(t *testing.T) {
	fixture := newExecLiveFixture(t)

	client := &cli.Client{HTTP: &http.Client{Timeout: 20 * time.Second}}
	envelope, err := client.Send(fixture.options([]string{"connector-no-such-program-xyz"}))
	if err != nil {
		t.Fatalf("send the exec: %v", err)
	}
	if envelope.Code != protocol.CodeNotFound {
		t.Fatalf("code is %d, want %d", envelope.Code, protocol.CodeNotFound)
	}
}

// TestLiveCommandExecRunsInTheScopeRoot proves the working directory is the scope
// root when the request names no path.
//
// A command that ran in the Node's own working directory would read files the policy
// never named, so the default directory is a fence property rather than a
// convenience.
func TestLiveCommandExecRunsInTheScopeRoot(t *testing.T) {
	fixture := newExecLiveFixture(t)

	script := "pwd"
	if runtime.GOOS == "windows" {
		script = "cd"
	}

	client := &cli.Client{HTTP: &http.Client{Timeout: 20 * time.Second}}
	envelope, err := client.Send(fixture.options(shellArgv(script)))
	if err != nil {
		t.Fatalf("send the exec: %v", err)
	}
	if !envelope.Succeeded() {
		t.Fatalf("the exec was refused with code %d and message %q", envelope.Code, envelope.Message)
	}

	var result execResult
	if err := json.Unmarshal(envelope.Data, &result); err != nil {
		t.Fatalf("decode the exec payload: %v", err)
	}

	// The scope root is a temporary directory, and on macOS it is reached through a
	// symlink, so the reported path is resolved before it is compared. Comparing the
	// unresolved form would fail on a platform where /var is a link to /private/var,
	// which is a difference in the harness rather than in the product.
	got := trimTrailingNewline(string(result.Stdout))
	want, err := filepath.EvalSymlinks(fixture.toolDir)
	if err != nil {
		t.Fatalf("resolve the scope root: %v", err)
	}
	gotResolved, err := filepath.EvalSymlinks(got)
	if err != nil {
		t.Fatalf("resolve the reported directory %q: %v", got, err)
	}
	if gotResolved != want {
		t.Fatalf("the command ran in %q, want the scope root %q", gotResolved, want)
	}
}

// trimTrailingNewline removes one trailing CRLF or LF.
//
// The shell appends a newline to its output, and Windows uses CRLF, so a comparison
// against a bare path would fail for a reason that has nothing to do with the
// product.
func trimTrailingNewline(value string) string {
	if len(value) >= 2 && value[len(value)-2:] == "\r\n" {
		return value[:len(value)-2]
	}
	if len(value) >= 1 && value[len(value)-1:] == "\n" {
		return value[:len(value)-1]
	}
	return value
}
