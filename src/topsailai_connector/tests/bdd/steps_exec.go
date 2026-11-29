//go:build bdd

package bdd

import (
	"fmt"

	"topsailai_connector/internal/node"
	"topsailai_connector/internal/protocol"
	"topsailai_connector/internal/security"
)

// execSteps registers the steps the command.exec scenarios use.
//
// Every step here runs a real program through Scope.Exec rather than asserting on the
// authorization result alone. A scenario that only checked the grant would pass with the
// executor deleted, which is the defect these scenarios exist to catch.
func execSteps(registered *registry) {
	registered.when(`the caller runs the helper in mode "([a-z0-9]+)" on scope "([a-z]+)"`, func(w *world, arguments []string) error {
		return w.runExec(execHelperArgv(arguments[0]), arguments[1])
	})

	registered.when(`the caller runs the program "([a-z0-9-]+)" on scope "([a-z]+)"`, func(w *world, arguments []string) error {
		return w.runExec([]string{arguments[0]}, arguments[1])
	})

	registered.when(`the caller runs a command with no argv on scope "([a-z]+)"`, func(w *world, arguments []string) error {
		return w.runExec(nil, arguments[0])
	})

	registered.given(`the node environment holds a tunnel token`, func(w *world, arguments []string) error {
		// t.Setenv restores the previous value when the scenario ends, so one
		// scenario cannot leak a secret into another.
		w.t.Setenv("CONNECTOR_NODE_TUNNEL_TOKEN", "server-wide-secret-value")
		return nil
	})

	registered.then(`the command's stdout is "([^"]*)"`, func(w *world, arguments []string) error {
		if w.lastError != nil {
			return fmt.Errorf("command failed: %v", w.lastError)
		}
		if string(w.lastExec.Stdout) != arguments[0] {
			return fmt.Errorf("stdout is %q, want %q", string(w.lastExec.Stdout), arguments[0])
		}
		return nil
	})

	registered.then(`the command's stderr is "([^"]*)"`, func(w *world, arguments []string) error {
		if w.lastError != nil {
			return fmt.Errorf("command failed: %v", w.lastError)
		}
		if string(w.lastExec.Stderr) != arguments[0] {
			return fmt.Errorf("stderr is %q, want %q", string(w.lastExec.Stderr), arguments[0])
		}
		return nil
	})

	registered.then(`the command's exit status is ([0-9]+)`, func(w *world, arguments []string) error {
		if w.lastError != nil {
			return fmt.Errorf("command failed: %v", w.lastError)
		}
		want := 0
		if _, err := fmt.Sscanf(arguments[0], "%d", &want); err != nil {
			return fmt.Errorf("parse exit status %q: %w", arguments[0], err)
		}
		if w.lastExec.ExitCode != want {
			return fmt.Errorf("exit status is %d, want %d", w.lastExec.ExitCode, want)
		}
		return nil
	})

	registered.then(`the command succeeded`, func(w *world, arguments []string) error {
		if w.lastError != nil {
			return fmt.Errorf("command failed: %v", w.lastError)
		}
		return nil
	})
}

// runExec authorizes the operation and then runs the argv through the scope.
//
// Authorization comes first because that is the order the Node uses: a caller without
// the grant must not learn whether the program exists, so the grant check has to refuse
// before anything is started.
func (w *world) runExec(argv []string, scopeName string) error {
	scope, err := w.authority.AuthorizeOperation(protocol.OperationCommandExec, security.Scope(scopeName))
	if err != nil {
		w.lastError = err
		w.lastCode = node.CodeOf(err).Name()
		return nil
	}
	result, err := scope.Exec(argv, "", 0, 0)
	w.lastError = err
	w.lastCode = node.CodeOf(err).Name()
	w.lastExec = result
	return nil
}
