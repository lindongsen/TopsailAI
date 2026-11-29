#!/usr/bin/env bash
# Author: DawsonLin
# Purpose: Drive one file.read through two real processes and assert the answer.
#
# This script assumes start.sh already launched the Server and the Node and wrote
# .tmp/e2e/env.sh. It sends requests, asserts the answers and stops the two
# processes by exact PID. It never launches anything, so a failure here is always
# about behaviour rather than about startup.

set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
WORK="$ROOT/.tmp/e2e"
ENV_FILE="$WORK/env.sh"
BIN="$ROOT/bin"

SERVER_LOG="$WORK/server.log"
NODE_LOG="$WORK/node.log"

fail() {
	echo "run: $*" >&2
	exit 1
}

[ -f "$ENV_FILE" ] || fail "$ENV_FILE is missing; run start.sh first"
# shellcheck source=/dev/null
. "$ENV_FILE"

[ -n "${E2E_SERVER_PID:-}" ] || fail "no Server PID recorded; run start.sh first"
[ -n "${E2E_NODE_PID:-}" ] || fail "no Node PID recorded; run start.sh first"
[ -n "${E2E_CLIENT_CREDENTIAL:-}" ] || fail "no client credential recorded; run start.sh first"
[ -n "${E2E_NODE_CREDENTIAL:-}" ] || fail "no node credential recorded; run start.sh first"
[ -n "${E2E_NODE_ID:-}" ] || fail "no node id recorded; run start.sh first"

# stop_processes stops the two processes by exact PID.
#
# A signal is sent to the PID this run started, never to a name, because a name
# match would also stop an unrelated process the operator happens to be running.
# The wait is bounded and a process that ignores the signal is reported rather
# than escalated to a broader kill.
stop_processes() {
	local pid
	for pid in "${E2E_NODE_PID:-}" "${E2E_SERVER_PID:-}"; do
		[ -n "$pid" ] || continue
		if kill -0 "$pid" 2>/dev/null; then
			kill "$pid" 2>/dev/null || true
		fi
	done
	for pid in "${E2E_NODE_PID:-}" "${E2E_SERVER_PID:-}"; do
		[ -n "$pid" ] || continue
		local deadline=$((SECONDS + 10))
		while kill -0 "$pid" 2>/dev/null && ((SECONDS < deadline)); do
			sleep 0.1
		done
		if kill -0 "$pid" 2>/dev/null; then
			echo "run: pid $pid did not exit within 10s" >&2
		fi
	done
}

trap stop_processes EXIT

echo "run: node id is $E2E_NODE_ID" >&2

cli() {
	"$BIN/connector-server" cli \
		--server "$E2E_BASE_URL" \
		--client-credential "$E2E_CLIENT_CREDENTIAL" \
		--node-credential "$E2E_NODE_CREDENTIAL" \
		--node-id "$E2E_NODE_ID" \
		"$@"
}

# check_read asserts that one file.read returns the exact bytes on disk.
check_read() {
	local got
	got=$(cli --scope project --path hello.txt file.read)
	if [ "$got" != "hello from the end-to-end test" ]; then
		fail "file.read returned $(printf '%q' "$got"), want the file content"
	fi
	echo "run: file.read returned the file content" >&2
}

# check_list asserts that file.list names the file, which proves a second
# operation works over the same channel rather than only the first one.
check_list() {
	local got
	got=$(cli --scope project file.list)
	case "$got" in
	*hello.txt*) ;;
	*) fail "file.list returned $(printf '%q' "$got"), want an entry named hello.txt" ;;
	esac
	echo "run: file.list named hello.txt" >&2
}

# check_stat asserts that file.stat reports the size, which proves the stat path
# reaches the same file the read did. The match is anchored to the size line
# because modified_at is a timestamp that can also contain the digits 31, and a
# loose match would pass for the wrong reason.
check_stat() {
	local got
	got=$(cli --scope project --path hello.txt file.stat)
	case "$got" in
	*$'size\t31'*) ;;
	*) fail "file.stat returned $(printf '%q' "$got"), want a size of 31" ;;
	esac
	echo "run: file.stat reported the size" >&2
}

# check_refusals asserts that the two gates refuse a wrong credential. A run that
# only proved the happy path would not show that the credentials are checked at all.
#
# Each wrong value keeps the right key identifier and carries a different secret, so
# the verifier finds the entry and the signature fails. A wrong key identifier would
# exercise the lookup rather than the signature.
check_refusals() {
	local out
	local wrong_client="${E2E_CLIENT_CREDENTIAL%%.*}.wrongclientsecret0123456789abcdef"
	if out=$("$BIN/connector-server" cli \
		--server "$E2E_BASE_URL" \
		--client-credential "$wrong_client" \
		--node-credential "$E2E_NODE_CREDENTIAL" \
		--node-id "$E2E_NODE_ID" \
		--scope project --path hello.txt file.read 2>&1); then
		fail "a wrong client credential was accepted: $out"
	fi
	case "$out" in
	*unauthenticated*) ;;
	*) fail "a wrong client credential reported $(printf '%q' "$out"), want unauthenticated" ;;
	esac
	echo "run: a wrong client credential was refused" >&2

	local wrong_node="${E2E_NODE_CREDENTIAL%%.*}.wrongnodesecret0123456789abcdefgh"
	if out=$("$BIN/connector-server" cli \
		--server "$E2E_BASE_URL" \
		--client-credential "$E2E_CLIENT_CREDENTIAL" \
		--node-credential "$wrong_node" \
		--node-id "$E2E_NODE_ID" \
		--scope project --path hello.txt file.read 2>&1); then
		fail "a wrong node credential was accepted: $out"
	fi
	case "$out" in
	*unauthenticated*) ;;
	*) fail "a wrong node credential reported $(printf '%q' "$out"), want unauthenticated" ;;
	esac
	echo "run: a wrong node credential was refused" >&2

	if out=$(cli --scope project --path ../policy.yaml file.read 2>&1); then
		fail "a path outside the scope was served: $out"
	fi
	echo "run: a path outside the scope was refused" >&2
}

# check_exec asserts that command.exec works over the real wire.
#
# The BDD suite runs the executor in-process, so it cannot see the CLI's --arg
# collection, the Server's forwarding of argv, the proof binding or the JSON
# encoding of the two streams. This check exercises all four through two real
# processes, which is the only place a disagreement between them can appear.
#
# The program is /bin/sh on POSIX and cmd on Windows, chosen by the platform, so
# the check runs on both. The argv is an array with no shell string, which is the
# documented contract: a caller who wants shell semantics passes the shell
# explicitly, and that is what this does.
check_exec() {
	local got
	local status

	if [ "${OS:-}" = "Windows_NT" ]; then
		got=$(cli --scope tool --arg cmd --arg /c --arg "echo exec-stdout" command.exec)
	else
		got=$(cli --scope tool --arg /bin/sh --arg -c --arg "echo exec-stdout" command.exec)
	fi
	if [ "$got" != "exec-stdout" ]; then
		fail "command.exec returned $(printf '%q' "$got"), want exec-stdout"
	fi
	echo "run: command.exec returned the command's stdout" >&2

	# A non-zero exit status is a successful execution, so the CLI must exit 0 and
	# report the status on the notice stream. A check that only asserted the output
	# would pass with the status turned into a CLI failure.
	if [ "${OS:-}" = "Windows_NT" ]; then
		status=$(cli --scope tool --arg cmd --arg /c --arg "exit 3" command.exec 2>&1 >/dev/null) || true
	else
		status=$(cli --scope tool --arg /bin/sh --arg -c --arg "exit 3" command.exec 2>&1 >/dev/null) || true
	fi
	case "$status" in
	*"command exited with status 3"*) ;;
	*) fail "a non-zero exit reported $(printf '%q' "$status"), want the exit status on the notice stream" ;;
	esac
	echo "run: a non-zero exit status was reported without failing" >&2

	# The project scope grants read, list and stat but not exec, so the same
	# command must be refused there. The refusal must not disclose whether the
	# program exists, so the answer is denied rather than not_found.
	if [ "${OS:-}" = "Windows_NT" ]; then
		got=$(cli --scope project --arg cmd --arg /c --arg "echo nope" command.exec 2>&1) && \
			fail "command.exec on a scope without the exec grant was accepted: $got"
	else
		got=$(cli --scope project --arg /bin/sh --arg -c --arg "echo nope" command.exec 2>&1) && \
			fail "command.exec on a scope without the exec grant was accepted: $got"
	fi
	case "$got" in
	*denied*) ;;
	*) fail "a command without the exec grant reported $(printf '%q' "$got"), want denied" ;;
	esac
	echo "run: a command without the exec grant was refused" >&2

	# The child environment must not carry the Node's own secrets. The Node's
	# tunnel token is in its environment, so a command that prints it must print
	# nothing. This is the escalation the credential model exists to prevent.
	if [ "${OS:-}" = "Windows_NT" ]; then
		got=$(cli --scope tool --arg cmd --arg /c --arg "echo %CONNECTOR_NODE_TUNNEL_TOKEN%" command.exec)
	else
		got=$(cli --scope tool --arg /bin/sh --arg -c --arg 'echo "$CONNECTOR_NODE_TUNNEL_TOKEN"' command.exec)
	fi
	if [ -n "$got" ]; then
		fail "a command read the Node's tunnel token: $(printf '%q' "$got")"
	fi
	echo "run: a command could not read the Node's tunnel token" >&2
}

# check_secrets_absent asserts that no secret reached a log file.
#
# The tunnel token must be absent from both logs. The node credential secret must be
# absent from the Server log specifically, because the Server never receives it: it
# forwards the proof, which is a signature rather than a secret. The Node prints its
# own credential once at generation, on stdout, because the operator has to copy it
# into a CLI and there is no command that reads a secret back; that is the documented
# provisioning path, not a leak, so the Node log is not asserted against its own
# credential.
check_secrets_absent() {
	local file
	for file in "$SERVER_LOG" "$NODE_LOG"; do
		[ -f "$file" ] || continue
		if grep -qF "$E2E_TUNNEL_TOKEN" "$file"; then
			fail "$file contains the tunnel token"
		fi
	done

	local node_secret="${E2E_NODE_CREDENTIAL#*.}"
	if grep -qF "$node_secret" "$SERVER_LOG"; then
		fail "$SERVER_LOG contains the node credential secret"
	fi

	local client_secret="${E2E_CLIENT_CREDENTIAL#*.}"
	if grep -qF "$client_secret" "$SERVER_LOG"; then
		fail "$SERVER_LOG contains the client credential secret"
	fi
	if grep -qF "$client_secret" "$NODE_LOG"; then
		fail "$NODE_LOG contains the client credential secret"
	fi

	echo "run: no secret reached a log" >&2
}

check_read
check_list
check_stat
check_refusals
check_exec
check_secrets_absent

echo "run: all end-to-end checks passed" >&2
