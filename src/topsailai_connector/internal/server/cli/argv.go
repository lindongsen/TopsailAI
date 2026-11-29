package cli

import (
	"fmt"
	"strings"

	"topsailai_connector/internal/protocol"
)

// argvFlag collects repeated --arg values into one command line.
//
// It is a flag.Value rather than a single string because a command line is a list of
// arguments, not a string to be split. Splitting on spaces would make an argument that
// contains a space impossible to express, and it would introduce a quoting grammar the
// caller has to learn and the Node has to reproduce. One --arg per element keeps the
// boundary exact: what the caller typed is what the Node executes.
//
// The order of the elements is the order of the flags, because argv order is part of
// the command's meaning: `cp a b` and `cp b a` are different commands.
type argvFlag []string

// String renders the collected elements for the flag package's error messages.
//
// The elements are joined with a space only for display. Nothing parses this value
// back, so the rendering cannot become a second grammar.
func (a *argvFlag) String() string {
	if a == nil {
		return ""
	}
	return strings.Join(*a, " ")
}

// Set appends one element.
//
// An empty element is accepted, because an empty argument is a real argument: a program
// that takes a delimiter or a default can be told to use the empty string. Refusing it
// here would make such a command inexpressible, and the Node's own validation is the
// place that decides what a command line may contain.
func (a *argvFlag) Set(value string) error {
	*a = append(*a, value)
	return nil
}

// validateArgvForOperation enforces the one rule that ties argv to the operation.
//
// `command.exec` needs a command and every other operation must not carry one. Both
// halves are refusals rather than repairs: an exec without argv has nothing to run, and
// a read that carries argv is a caller who believes a field is in effect when the Node
// would ignore it. The Node refuses the same two cases, so the CLI reports the mistake
// before a request is signed and sent.
func validateArgvForOperation(operation protocol.Operation, argv []string) error {
	if operation == protocol.OperationCommandExec {
		if len(argv) == 0 {
			return fmt.Errorf("%w: command.exec needs at least one --arg; the first is the program", ErrUsage)
		}
		return nil
	}
	if len(argv) > 0 {
		return fmt.Errorf("%w: --arg is only valid for command.exec, not %s", ErrUsage, operation)
	}
	return nil
}
