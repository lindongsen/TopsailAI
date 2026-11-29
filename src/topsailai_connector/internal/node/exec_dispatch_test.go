package node

import (
	"bytes"
	"encoding/json"
	"log/slog"
	"os"
	"path/filepath"
	"testing"
	"time"

	"topsailai_connector/internal/protocol"
	"topsailai_connector/internal/security"
)

// execDispatchFixture is a dispatcher over a policy that grants `exec`.
//
// The shared dispatch fixture grants read, list and stat only, which is what makes it
// the right fixture for the refusal test. A test that must observe a command actually
// running needs the grant, so it builds its own policy rather than widening the shared
// one and weakening every other test's assumption.
type execDispatchFixture struct {
	t          *testing.T
	nodeID     string
	dispatcher *Dispatcher
	root       string
	logs       *bytes.Buffer
}

// newExecDispatchFixture builds a dispatcher whose single scope grants every
// permission, including `exec`.
func newExecDispatchFixture(t *testing.T) *execDispatchFixture {
	t.Helper()

	base := t.TempDir()
	root := filepath.Join(base, "project")
	if err := os.Mkdir(root, 0o755); err != nil {
		t.Fatalf("mkdir %q: %v", root, err)
	}
	writeFile(t, filepath.Join(root, "inside.txt"), "inside content")

	policyPath := filepath.Join(base, "policy.yaml")
	writeFile(t, policyPath, "version: 1\n"+
		"scopes:\n"+
		"  project:\n"+
		"    path: "+root+"\n"+
		"grants:\n"+
		"  - scope: project\n"+
		"    permissions: [read, list, stat, exec]\n")

	authority, err := LoadAuthority(policyPath, nil, "")
	if err != nil {
		t.Fatalf("LoadAuthority() = %v, want nil", err)
	}
	t.Cleanup(func() { authority.Close() })

	nodeID, err := security.NewNodeID()
	if err != nil {
		t.Fatalf("NewNodeID() = %v, want nil", err)
	}
	holder := NewIdentityHolder(nodeID, nodeTestCredentialSet(t))

	logs := &bytes.Buffer{}
	logger := slog.New(slog.NewTextHandler(logs, &slog.HandlerOptions{Level: slog.LevelDebug}))

	dispatcher, err := NewDispatcher(authority, holder, security.DefaultReplayWindow, security.DefaultReplayCapacity, logger)
	if err != nil {
		t.Fatalf("NewDispatcher() = %v, want nil", err)
	}

	return &execDispatchFixture{
		t:          t,
		nodeID:     nodeID,
		dispatcher: dispatcher,
		root:       root,
		logs:       logs,
	}
}

// request builds a signed `command.exec` request for this Node.
func (f *execDispatchFixture) request(argv []string, path string) protocol.Request {
	f.t.Helper()
	return signNodeRequest(f.t, protocol.Request{
		NodeID:    f.nodeID,
		Operation: protocol.OperationCommandExec,
		Scope:     security.Scope("project"),
		Path:      path,
		Argv:      argv,
	}, nodeTestCredential)
}

// TestDispatchExecRunsTheCommand checks the whole path: a granted scope, a verified
// proof, a real process, and the documented payload.
func TestDispatchExecRunsTheCommand(t *testing.T) {
	fixture := newExecDispatchFixture(t)

	response := fixture.dispatcher.Dispatch(fixture.request(execHelperArgv(t, "echo"), ""))
	if !response.Succeeded() {
		t.Fatalf("Dispatch() code = %s, want success", response.Code.Name())
	}

	var payload execResultPayload
	if err := json.Unmarshal(response.Data, &payload); err != nil {
		t.Fatalf("decode payload: %v", err)
	}
	if string(payload.Stdout) != "helper-stdout" {
		t.Errorf("stdout = %q, want %q", payload.Stdout, "helper-stdout")
	}
	if string(payload.Stderr) != "helper-stderr" {
		t.Errorf("stderr = %q, want %q", payload.Stderr, "helper-stderr")
	}
	if payload.ExitCode != 0 {
		t.Errorf("exit_code = %d, want 0", payload.ExitCode)
	}
}

// TestDispatchExecReportsANonZeroExitAsSuccess checks that the dispatch layer keeps the
// same rule the executor holds: a command that ran and said no is a success.
func TestDispatchExecReportsANonZeroExitAsSuccess(t *testing.T) {
	fixture := newExecDispatchFixture(t)

	response := fixture.dispatcher.Dispatch(fixture.request(execHelperArgv(t, "exit3"), ""))
	if !response.Succeeded() {
		t.Fatalf("Dispatch() code = %s, want success; a non-zero exit status is not a Node failure", response.Code.Name())
	}

	var payload execResultPayload
	if err := json.Unmarshal(response.Data, &payload); err != nil {
		t.Fatalf("decode payload: %v", err)
	}
	if payload.ExitCode != 3 {
		t.Errorf("exit_code = %d, want 3", payload.ExitCode)
	}
}

// TestDispatchRefusesArgvOnANonExecOperation checks that a read carrying a command is
// refused rather than having the command silently ignored.
//
// The refusal is what stops a caller from believing a field is in effect when the Node
// would drop it.
func TestDispatchRefusesArgvOnANonExecOperation(t *testing.T) {
	fixture := newExecDispatchFixture(t)

	request := signNodeRequest(t, protocol.Request{
		NodeID:    fixture.nodeID,
		Operation: protocol.OperationFileRead,
		Scope:     security.Scope("project"),
		Path:      "inside.txt",
		Argv:      []string{"echo", "ignored"},
	}, nodeTestCredential)

	response := fixture.dispatcher.Dispatch(request)
	if response.Code != protocol.CodeInvalidArgument {
		t.Fatalf("Dispatch() code = %s, want invalid_argument", response.Code.Name())
	}
}

// signExecRequestWithoutArgv builds a proof whose canonical form omits the command.
//
// It reproduces what a CLI built before `command.exec` existed would produce, and it is
// the only shape that can tell the two implementations apart. A proof signed *with* the
// argv verifies under the binding and fails without it, so a test built that way passes
// for either reason and measures nothing. A proof signed *without* the argv verifies
// only when the Node ignores the command, so a refusal here is evidence that the
// command is inside the signature.
func signExecRequestWithoutArgv(t *testing.T, nodeID string, argv []string) protocol.Request {
	t.Helper()

	requestID, err := security.NewRequestID()
	if err != nil {
		t.Fatalf("NewRequestID() = %v, want nil", err)
	}
	nonce, err := security.NewNonce()
	if err != nil {
		t.Fatalf("NewNonce() = %v, want nil", err)
	}
	timestamp := time.Now().UnixMilli()

	canonical := security.CanonicalNodeOperation(
		nodeID,
		nodeTestCredential.KeyID,
		string(protocol.OperationCommandExec),
		"project",
		"",
		0,
		0,
		requestID,
		timestamp,
		nonce,
	)
	return protocol.Request{
		NodeID:    nodeID,
		RequestID: requestID,
		Operation: protocol.OperationCommandExec,
		Scope:     security.Scope("project"),
		Argv:      argv,
		NodeAuth: security.Proof{
			Scheme:      security.SchemeNode,
			Version:     security.ProofVersion,
			KeyID:       nodeTestCredential.KeyID,
			TimestampMS: timestamp,
			Nonce:       nonce,
			Signature:   security.Sign(nodeTestCredential.Secret, canonical),
		},
	}
}

// TestDispatchRefusesAProofThatDoesNotCoverTheCommand checks that the command is inside
// the signature.
//
// The proof is built over a canonical form with no argv, which is what a CLI from before
// the feature produces. If the Node ignored the command when it rebuilt the canonical
// form, this proof would verify and the command would run; the refusal is therefore the
// evidence that the binding exists. Without the binding, a party that can alter the
// forwarded request could substitute the command while the signature still verified.
func TestDispatchRefusesAProofThatDoesNotCoverTheCommand(t *testing.T) {
	fixture := newExecDispatchFixture(t)

	request := signExecRequestWithoutArgv(t, fixture.nodeID, []string{"echo", "substituted"})

	response := fixture.dispatcher.Dispatch(request)
	if response.Code != protocol.CodeUnauthenticated {
		t.Fatalf("Dispatch() code = %s, want unauthenticated; a proof that does not cover the command was accepted", response.Code.Name())
	}
}

// TestDispatchRefusesAProofBuiltForADifferentArgvOrder checks that the order of the
// elements is signed, not only their set.
//
// `cp a b` and `cp b a` are different commands, so a canonical form that sorted the
// elements would let one be substituted for the other.
func TestDispatchRefusesAProofBuiltForADifferentArgvOrder(t *testing.T) {
	fixture := newExecDispatchFixture(t)

	request := fixture.request([]string{"echo", "first", "second"}, "")
	request.Argv = []string{"echo", "second", "first"}

	response := fixture.dispatcher.Dispatch(request)
	if response.Code != protocol.CodeUnauthenticated {
		t.Fatalf("Dispatch() code = %s, want unauthenticated; the argv order is not bound into the proof", response.Code.Name())
	}
}

// TestDispatchExecRefusesAnEmptyArgv checks that a signed request with no command is
// refused as a shape error rather than run as something.
func TestDispatchExecRefusesAnEmptyArgv(t *testing.T) {
	fixture := newExecDispatchFixture(t)

	response := fixture.dispatcher.Dispatch(fixture.request(nil, ""))
	if response.Code != protocol.CodeInvalidArgument {
		t.Fatalf("Dispatch() code = %s, want invalid_argument", response.Code.Name())
	}
}

// TestDispatchExecReportsATimeout checks that a command that outlives its bound is
// reported as node_timeout, which is the retryable code a caller expects.
func TestDispatchExecReportsATimeout(t *testing.T) {
	fixture := newExecDispatchFixture(t)

	// The bound is passed at construction so the dispatcher enforces the value the
	// test states rather than the default.
	authority, err := LoadAuthority(filepath.Join(fixture.root, "..", "policy.yaml"), nil, "")
	if err != nil {
		t.Fatalf("LoadAuthority() = %v, want nil", err)
	}
	t.Cleanup(func() { authority.Close() })

	holder := NewIdentityHolder(fixture.nodeID, nodeTestCredentialSet(t))
	dispatcher, err := NewDispatcher(authority, holder, security.DefaultReplayWindow, security.DefaultReplayCapacity, nil,
		ExecLimits{Timeout: 200 * time.Millisecond})
	if err != nil {
		t.Fatalf("NewDispatcher() = %v, want nil", err)
	}

	request := signNodeRequest(t, protocol.Request{
		NodeID:    fixture.nodeID,
		Operation: protocol.OperationCommandExec,
		Scope:     security.Scope("project"),
		Argv:      execHelperArgv(t, "spawn"),
	}, nodeTestCredential)

	response := dispatcher.Dispatch(request)
	if response.Code != protocol.CodeNodeTimeout {
		t.Fatalf("Dispatch() code = %s, want node_timeout", response.Code.Name())
	}
}

// TestDispatchExecRefusesAMissingProgram checks that a program that is not on the
// machine is not_found, so a caller can tell "not installed" from "the Node is broken".
func TestDispatchExecRefusesAMissingProgram(t *testing.T) {
	fixture := newExecDispatchFixture(t)

	response := fixture.dispatcher.Dispatch(fixture.request([]string{"connector-test-program-that-does-not-exist"}, ""))
	if response.Code != protocol.CodeNotFound {
		t.Fatalf("Dispatch() code = %s, want not_found", response.Code.Name())
	}
}
