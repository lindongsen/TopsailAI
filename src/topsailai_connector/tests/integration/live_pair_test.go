//go:build integration

package integration

import (
	"context"
	"log/slog"
	"os"
	"path/filepath"
	"testing"
	"time"

	"topsailai_connector/internal/node"
	"topsailai_connector/internal/security"
	"topsailai_connector/internal/server"
)

// livePair is one live Server and one live Node wired over a real socket, with the
// policy supplied by the caller.
//
// It exists so the startup sequence has one implementation. Two copies of "bind a
// listener, open a runtime, build a dispatcher, run the dialer, wait for
// registration" would drift, and the drift would appear as one suite passing while
// the other tested a differently configured Node.
type livePair struct {
	serverURL        string
	clientCredential security.Credential
	nodeCredential   security.Credential
	nodeID           string
}

// newLivePair starts a Server and a Node against the given policy file and waits
// until the Node is registered, so a caller never races the handshake.
//
// The Node runs in this process. That is deliberate: the process boundary this layer
// needs is between the CLI and the Node, and between the Node and the command it
// executes, not between the test and the Node. A Node child process is used by the
// tests that specifically need one, such as the regenerate suite.
func newLivePair(t *testing.T, root string, policyPath string) *livePair {
	t.Helper()

	tunnelToken := security.Secret("tunnel-token-for-the-live-pair")
	clientCredential := mustCredential(t, "client-for-the-live-pair")
	logger := slog.New(slog.DiscardHandler)

	registry := server.NewRegistry()
	listener, err := server.NewListener(server.Config{
		Listen:            "127.0.0.1:0",
		TunnelToken:       tunnelToken,
		ClientCredentials: mustCredentialSet(t, clientCredential),
		RequestTimeout:    10 * time.Second,
	}, registry, logger)
	if err != nil {
		t.Fatalf("build the listener: %v", err)
	}

	serverContext, stopServer := context.WithCancel(context.Background())
	serverDone := make(chan error, 1)
	go func() {
		serverDone <- listener.Serve(serverContext)
	}()
	t.Cleanup(func() {
		stopServer()
		select {
		case err := <-serverDone:
			if err != nil {
				t.Errorf("the server returned %v, want nil after a clean shutdown", err)
			}
		case <-time.After(15 * time.Second):
			t.Error("the server did not stop")
		}
	})

	address := waitForBind(t, listener)

	// The config directory must exist before Open: Load creates it, but this helper
	// builds Config directly, so it owns that step.
	configDir := filepath.Join(root, "node")
	if err := os.MkdirAll(configDir, 0o700); err != nil {
		t.Fatalf("create the node config directory: %v", err)
	}

	runtime, err := node.Open(node.Config{
		ServerURL:   "ws://" + address + server.ChannelPath,
		TunnelToken: tunnelToken,
		ConfigDir:   configDir,
		PolicyPath:  policyPath,
	}, logger)
	if err != nil {
		t.Fatalf("open the node runtime: %v", err)
	}
	t.Cleanup(func() {
		if err := runtime.Close(); err != nil {
			t.Errorf("close the node runtime: %v", err)
		}
	})

	// The credential the Node generated on first start is the one a caller must
	// present. It is read from the runtime rather than from the file, because the
	// runtime is the component that decided which credential is in force.
	generated := runtime.NewCredential()
	if generated == nil {
		t.Fatal("the node did not generate a credential on first start")
	}

	dispatcher, err := node.NewDispatcher(runtime.Authority(), runtime.IdentityHolder(), 0, 0, logger)
	if err != nil {
		t.Fatalf("build the dispatcher: %v", err)
	}
	dialer, err := node.NewDialerWithHolder(runtime.Config(), runtime.IdentityHolder(), dispatcher, logger)
	if err != nil {
		t.Fatalf("build the dialer: %v", err)
	}

	nodeContext, stopNode := context.WithCancel(context.Background())
	nodeDone := make(chan error, 1)
	go func() {
		nodeDone <- dialer.Run(nodeContext)
	}()
	t.Cleanup(func() {
		stopNode()
		select {
		case err := <-nodeDone:
			if err != nil {
				t.Errorf("the dialer returned %v, want nil after a clean shutdown", err)
			}
		case <-time.After(15 * time.Second):
			t.Error("the dialer did not stop")
		}
	})

	waitForRegistration(t, registry)

	return &livePair{
		serverURL:        "http://" + address,
		clientCredential: clientCredential,
		nodeCredential:   *generated,
		nodeID:           runtime.IdentityID(),
	}
}
