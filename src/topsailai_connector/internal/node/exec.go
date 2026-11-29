package node

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"topsailai_connector/internal/protocol"
)

// DefaultExecTimeout bounds one `command.exec` when the operator configured none.
//
// The bound exists because a command that never exits would hold an admission slot
// forever, which is a denial of service reachable with a valid credential. Thirty
// seconds is long enough for an ordinary build or a test run and short enough that a
// stuck command does not outlive the caller's patience.
const DefaultExecTimeout = 30 * time.Second

// MaxExecTimeout bounds the configured timeout. A timeout measured in hours is a
// timeout that does not bound anything.
const MaxExecTimeout = time.Hour

// DefaultExecOutputBytes caps the combined stdout and stderr of one command.
//
// The cap exists because a command that prints without end would otherwise exhaust the
// Node's memory, and the Node runs on a personal computer its owner is also using.
const DefaultExecOutputBytes = 256 * 1024

// MinExecOutputBytes and MaxExecOutputBytes bound the configured cap. The minimum is
// large enough that an ordinary command's output is not silently cut, and the maximum
// is small enough that one response cannot grow the Node's memory by an unbounded
// amount.
const (
	MinExecOutputBytes = 1024
	MaxExecOutputBytes = 4 * 1024 * 1024
)

// MaxArgvCount bounds the number of arguments one request may carry.
//
// The bound is generous for a real command line and small enough that the argv cannot
// be used to grow the Node's memory or its log line without limit.
const MaxArgvCount = 256

// MaxArgvBytes bounds the total size of the argv.
const MaxArgvBytes = 64 * 1024

// ExecResult is the outcome of one command that ran to completion or was killed.
//
// ExitCode is the program's own exit status. A non-zero value is a successful
// execution, not a Node failure: `grep` exits 1 to mean "no match", and reporting that
// as a Node error would make ordinary use look broken and would leave a caller unable
// to tell "the command ran and said no" from "the command never ran".
type ExecResult struct {
	Stdout    []byte
	Stderr    []byte
	ExitCode  int
	Truncated bool
}

// outputBudget is the shared byte allowance of one command's two output streams.
//
// The allowance is shared rather than per stream so the documented cap is the cap on
// what the caller receives. Two independent caps would let a command deliver twice the
// configured amount, and the operator who set the value would have bounded something
// other than the response.
type outputBudget struct {
	mutex     sync.Mutex
	remaining int
	truncated bool
}

// take reports how many bytes of a write the budget allows and records truncation.
//
// It never returns an error: a command whose output is cut is a command that ran, and
// failing the write would make the child see a broken pipe and exit for a reason the
// caller did not cause.
func (b *outputBudget) take(want int) int {
	b.mutex.Lock()
	defer b.mutex.Unlock()
	if want <= 0 {
		return 0
	}
	if b.remaining <= 0 {
		b.truncated = true
		return 0
	}
	if want > b.remaining {
		allowed := b.remaining
		b.remaining = 0
		b.truncated = true
		return allowed
	}
	b.remaining -= want
	return want
}

// cappedStream is one output stream that keeps only what the shared budget allows.
type cappedStream struct {
	budget *outputBudget
	buffer bytes.Buffer
}

// Write keeps the allowed prefix and reports the whole write as accepted.
//
// Reporting the full length is deliberate: a short count makes os/exec treat the write
// as failed and close the pipe, which would kill a command merely because it was
// talkative.
func (s *cappedStream) Write(payload []byte) (int, error) {
	allowed := s.budget.take(len(payload))
	if allowed > 0 {
		s.buffer.Write(payload[:allowed])
	}
	return len(payload), nil
}

// Exec runs one argv inside the scope and returns its output and exit status.
//
// The argv is executed directly, with no shell, on every platform. A shell string is
// not portable: `sh -c` does not exist on Windows, `cmd /c` does not exist on POSIX,
// and the quoting rules differ in every shell. A caller who wants shell semantics
// passes `sh -c ...` or `cmd /c ...` explicitly, and that choice is theirs.
//
// The child is not contained by the fence. `os.Root` bounds path resolution inside the
// Node's own process; a child process runs with the Node user's privileges and can
// touch anything that user can. That is what the operation is, and it is stated in
// docs/permission-design.md rather than implied. What the Node does bound is the child
// environment, the run time and the output size.
//
// dir is the working directory: empty means the scope root, and a non-empty value must
// pass the path grammar, resolve inside the root and be a directory. Starting a command
// in a directory the policy never named would be a second, unvalidated scope.
func (s *Scope) Exec(argv []string, dir string, timeout time.Duration, maxOutput int) (ExecResult, error) {
	if err := validateArgv(argv); err != nil {
		return ExecResult{}, err
	}
	if timeout <= 0 {
		timeout = DefaultExecTimeout
	}
	if maxOutput <= 0 {
		maxOutput = DefaultExecOutputBytes
	}

	workingDirectory, err := s.execDirectory(dir)
	if err != nil {
		return ExecResult{}, err
	}

	budget := &outputBudget{remaining: maxOutput}
	stdout := &cappedStream{budget: budget}
	stderr := &cappedStream{budget: budget}

	command := exec.Command(argv[0], argv[1:]...)
	command.Dir = workingDirectory
	command.Env = childEnvironment(os.Environ())
	command.Stdout = stdout
	command.Stderr = stderr
	// A child that reads stdin would block forever waiting for input no caller can
	// supply, so stdin is an empty reader rather than the Node's own terminal.
	command.Stdin = strings.NewReader("")
	configureProcessGroup(command)

	if err := command.Start(); err != nil {
		return ExecResult{}, classifyExecStartError(argv[0], err)
	}

	finished := make(chan error, 1)
	go func() { finished <- command.Wait() }()

	timer := time.NewTimer(timeout)
	defer timer.Stop()

	select {
	case waitErr := <-finished:
		return ExecResult{
			Stdout:    stdout.buffer.Bytes(),
			Stderr:    stderr.buffer.Bytes(),
			ExitCode:  exitCodeOf(command, waitErr),
			Truncated: budget.truncated,
		}, nil
	case <-timer.C:
		// The whole process group is killed, not the direct child. A wrapper such as
		// `sh -c 'sleep 100'` leaves the real work as an orphan when only the direct
		// child is killed, and the orphan keeps burning CPU after the caller was told
		// the request timed out.
		killProcessGroup(command)
		<-finished
		return ExecResult{}, newError(protocol.CodeNodeTimeout,
			"command %q did not finish within %s and was killed", argv[0], timeout)
	}
}

// validateArgv checks the shape of a command line before anything is started.
//
// Every rule is a refusal rather than a repair, because a repaired argv is a command
// the caller did not ask for. A NUL byte is refused because it truncates the argument
// at the syscall boundary, so the checked value and the executed value would differ.
func validateArgv(argv []string) error {
	if len(argv) == 0 {
		return newError(protocol.CodeInvalidArgument, "argv is empty; a command needs at least a program name")
	}
	if len(argv) > MaxArgvCount {
		return newError(protocol.CodeInvalidArgument, "argv has %d elements, want at most %d", len(argv), MaxArgvCount)
	}
	if argv[0] == "" {
		return newError(protocol.CodeInvalidArgument, "argv[0] is empty; a command needs a program name")
	}

	total := 0
	for index, argument := range argv {
		if strings.ContainsRune(argument, 0) {
			return newError(protocol.CodeInvalidArgument, "argv[%d] contains a NUL byte; a NUL truncates the argument at the syscall boundary", index)
		}
		total += len(argument)
	}
	if total > MaxArgvBytes {
		return newError(protocol.CodeInvalidArgument, "argv is %d bytes, want at most %d", total, MaxArgvBytes)
	}
	return nil
}

// execDirectory resolves the working directory of one command.
//
// An empty value is the scope root. A non-empty value goes through the same grammar and
// the same deny list as a file operation, so a command cannot be started in the Node's
// own config directory or outside the scope by a written path. The result is an
// absolute path because the child resolves it itself.
//
// The check is necessarily weaker than the fence: the child opens the directory after
// the Node has validated it, so a component swapped in between is followed by the
// child. That window is inherent to running a program and is stated in the design
// document rather than papered over.
func (s *Scope) execDirectory(dir string) (string, error) {
	if s.absent {
		return "", newError(protocol.CodeNotFound, "scope %q has no directory", s.name)
	}
	if dir == "" {
		return s.resolved, nil
	}

	file, info, err := s.openValidated(dir, false)
	if err != nil {
		return "", err
	}
	defer file.Close()

	if !info.IsDir() {
		return "", newError(protocol.CodeInvalidArgument, "path %q is not a directory", dir)
	}
	return filepath.Join(s.resolved, filepath.FromSlash(dir)), nil
}

// childEnvironment returns the parent environment minus every CONNECTOR_* variable.
//
// The Node's own environment holds CONNECTOR_NODE_TUNNEL_TOKEN, a Server-wide
// credential. A child that inherited it would hand that secret to any command a caller
// runs, which is the escalation the whole credential model exists to prevent. The
// prefix is the project's own namespace, so a future CONNECTOR_* secret is covered
// without a second rule.
//
// Everything else is kept, because PATH, HOME and TEMP are what make a command work.
func childEnvironment(parent []string) []string {
	environment := make([]string, 0, len(parent))
	for _, entry := range parent {
		name := entry
		if index := strings.IndexByte(entry, '='); index >= 0 {
			name = entry[:index]
		}
		if strings.HasPrefix(strings.ToUpper(name), "CONNECTOR_") {
			continue
		}
		environment = append(environment, entry)
	}
	return environment
}

// exitCodeOf reports the program's exit status.
//
// A command that was killed by a signal has no exit code, so the platform's convention
// is used: a non-zero value that is not a Node failure. The caller learns that the
// command did not succeed, which is the truth, without the Node inventing a code.
func exitCodeOf(command *exec.Cmd, waitErr error) int {
	if command.ProcessState != nil {
		return command.ProcessState.ExitCode()
	}
	var exitError *exec.ExitError
	if errors.As(waitErr, &exitError) {
		return exitError.ExitCode()
	}
	if waitErr != nil {
		return -1
	}
	return 0
}

// classifyExecStartError maps a failure to start a program to a code.
//
// A program that does not exist is not_found, because that is what it is and a caller
// can act on it. Every other start failure is denied, because the distinction between
// "the fence refused" and "the kernel refused" is not something a caller may probe for.
// The mapping is fail-closed: an error nobody classified is a refusal, never a success.
func classifyExecStartError(program string, err error) *Error {
	if errors.Is(err, exec.ErrNotFound) || errors.Is(err, os.ErrNotExist) {
		return newError(protocol.CodeNotFound, "program %q was not found: %v", program, err)
	}
	return newError(protocol.CodeDenied, "program %q could not be started: %v", program, err)
}

// execResultPayload is the wire shape of a successful `command.exec`.
//
// The two streams are byte slices, so the JSON encoder emits base64, which is the same
// encoding `file.read` uses for its content. A command's output is bytes, not text: a
// program that prints a binary blob must survive the trip unchanged.
type execResultPayload struct {
	Stdout    []byte `json:"stdout"`
	Stderr    []byte `json:"stderr"`
	ExitCode  int    `json:"exit_code"`
	Truncated bool   `json:"truncated"`
}

// execPayload runs one command and encodes the documented result shape.
func execPayload(scope *Scope, request protocol.Request, timeout time.Duration, maxOutput int) ([]byte, error) {
	result, err := scope.Exec(request.Argv, request.Path, timeout, maxOutput)
	if err != nil {
		return nil, err
	}
	return marshalExecResult(result)
}

// marshalExecResult encodes one result. It is separate from execPayload so a test can
// assert the wire shape without starting a process.
func marshalExecResult(result ExecResult) ([]byte, error) {
	payload, err := json.Marshal(execResultPayload{
		Stdout:    result.Stdout,
		Stderr:    result.Stderr,
		ExitCode:  result.ExitCode,
		Truncated: result.Truncated,
	})
	if err != nil {
		return nil, fmt.Errorf("encode exec result: %w", err)
	}
	return payload, nil
}

// ExecLimits is the pair of bounds a dispatcher applies to `command.exec`.
//
// It is a value rather than two parameters so a caller cannot pass one and forget the
// other, and so the zero value is meaningful: a zero field means "use the default",
// which is what a test that does not care about the bound wants.
type ExecLimits struct {
	// Timeout bounds one command. Zero uses DefaultExecTimeout.
	Timeout time.Duration
	// OutputBytes caps the combined output. Zero uses DefaultExecOutputBytes.
	OutputBytes int
}

// resolved substitutes the defaults for unset fields.
//
// The substitution happens once, here, so the bound that is enforced is the bound that
// was validated. A verification path that read a zero field directly would kill every
// command immediately, which is the defect this method prevents.
func (l ExecLimits) resolved() ExecLimits {
	if l.Timeout <= 0 {
		l.Timeout = DefaultExecTimeout
	}
	if l.OutputBytes <= 0 {
		l.OutputBytes = DefaultExecOutputBytes
	}
	return l
}
