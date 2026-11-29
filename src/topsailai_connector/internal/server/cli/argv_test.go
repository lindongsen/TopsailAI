package cli

import (
	"errors"
	"strings"
	"testing"

	"topsailai_connector/internal/protocol"
)

// TestValidateArgvForOperationRefusesExecWithoutACommand proves the first half of the
// rule: an exec with nothing to run is refused before a request is signed.
//
// The assertion is on the wrapped ErrUsage rather than on the message alone, because the
// message is what a caller reads and the sentinel is what a caller's script branches on.
// A test that checked only the text would pass with the sentinel dropped, and `Run`
// would then report the refusal as a request failure instead of a usage error.
func TestValidateArgvForOperationRefusesExecWithoutACommand(t *testing.T) {
	err := validateArgvForOperation(protocol.OperationCommandExec, nil)
	if err == nil {
		t.Fatal("validateArgvForOperation(command.exec, nil) = nil, want a refusal")
	}
	if !errors.Is(err, ErrUsage) {
		t.Fatalf("error does not wrap ErrUsage: %v", err)
	}
	if !strings.Contains(err.Error(), "--arg") {
		t.Fatalf("message does not name the flag the caller must add: %q", err.Error())
	}
}

// TestValidateArgvForOperationAcceptsExecWithACommand proves the accepted case, so the
// refusal above is not a function that refuses everything.
func TestValidateArgvForOperationAcceptsExecWithACommand(t *testing.T) {
	if err := validateArgvForOperation(protocol.OperationCommandExec, []string{"ls"}); err != nil {
		t.Fatalf("validateArgvForOperation(command.exec, [ls]) = %v, want nil", err)
	}
}

// TestValidateArgvForOperationRefusesArgvOnARead proves the second half: a read that
// carries argv is a caller who believes a field is in effect when the Node would ignore
// it.
//
// The message must name the operation, because the caller wrote a flag that belongs to a
// different operation and needs to be told which one they actually asked for.
func TestValidateArgvForOperationRefusesArgvOnARead(t *testing.T) {
	for _, operation := range []protocol.Operation{
		protocol.OperationFileRead,
		protocol.OperationFileList,
		protocol.OperationFileStat,
	} {
		t.Run(string(operation), func(t *testing.T) {
			err := validateArgvForOperation(operation, []string{"ls"})
			if err == nil {
				t.Fatalf("validateArgvForOperation(%s, [ls]) = nil, want a refusal", operation)
			}
			if !errors.Is(err, ErrUsage) {
				t.Fatalf("error does not wrap ErrUsage: %v", err)
			}
			if !strings.Contains(err.Error(), string(operation)) {
				t.Fatalf("message does not name the operation: %q", err.Error())
			}
		})
	}
}

// TestValidateArgvForOperationAcceptsAReadWithoutArgv proves the read path is unchanged,
// so the refusal above is not a function that refuses every read.
func TestValidateArgvForOperationAcceptsAReadWithoutArgv(t *testing.T) {
	if err := validateArgvForOperation(protocol.OperationFileRead, nil); err != nil {
		t.Fatalf("validateArgvForOperation(file.read, nil) = %v, want nil", err)
	}
}

// TestArgvFlagKeepsTheOrderOfTheFlags proves argv order is preserved.
//
// Order is part of a command's meaning: `cp a b` and `cp b a` are different commands, so
// a collector that sorted or de-duplicated its elements would change what the caller
// asked for.
func TestArgvFlagKeepsTheOrderOfTheFlags(t *testing.T) {
	var flag argvFlag
	for _, element := range []string{"cp", "a", "b"} {
		if err := flag.Set(element); err != nil {
			t.Fatalf("Set(%q) = %v, want nil", element, err)
		}
	}
	want := []string{"cp", "a", "b"}
	if len(flag) != len(want) {
		t.Fatalf("collected %d elements, want %d", len(flag), len(want))
	}
	for i := range want {
		if flag[i] != want[i] {
			t.Fatalf("element %d = %q, want %q", i, flag[i], want[i])
		}
	}
}

// TestArgvFlagAcceptsAnEmptyElement proves an empty argument survives collection.
//
// An empty argument is a real argument: a program that takes a delimiter or a default can
// be told to use the empty string. Refusing it here would make such a command
// inexpressible, and the Node's own validation is the place that decides what a command
// line may contain.
func TestArgvFlagAcceptsAnEmptyElement(t *testing.T) {
	var flag argvFlag
	if err := flag.Set(""); err != nil {
		t.Fatalf("Set(\"\") = %v, want nil", err)
	}
	if len(flag) != 1 || flag[0] != "" {
		t.Fatalf("collected %#v, want one empty element", []string(flag))
	}
}

// TestArgvFlagStringOnANilReceiver proves the display form does not panic.
//
// The flag package calls String on a zero value while building its own error messages, so
// a nil receiver is a real call path rather than a defensive hypothetical.
func TestArgvFlagStringOnANilReceiver(t *testing.T) {
	var flag *argvFlag
	if got := flag.String(); got != "" {
		t.Fatalf("String() on a nil receiver = %q, want empty", got)
	}
}

// TestArgvFlagStringJoinsForDisplayOnly proves the rendering is a display form.
//
// The elements are joined with a space only so the flag package can print them. Nothing
// parses this value back, so the rendering cannot become a second grammar that disagrees
// with the argv the Node executes.
func TestArgvFlagStringJoinsForDisplayOnly(t *testing.T) {
	flag := argvFlag{"cp", "a b", "c"}
	if got := flag.String(); got != "cp a b c" {
		t.Fatalf("String() = %q, want %q", got, "cp a b c")
	}
}
