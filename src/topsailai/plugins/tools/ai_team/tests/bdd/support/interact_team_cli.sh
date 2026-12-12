#!/bin/sh
set -eu
run_dir=$1
mode=$2
command=$3
pipe=$(find "$run_dir/home/.topsailai/workspace/task" -type p -name '*.session.pipe' | head -1 || true)
if [ -z "$pipe" ]; then
  echo "session input pipe not found under $run_dir" >&2
  exit 1
fi
if [ "$mode" = multiline ]; then
  printf '%s\nEOF\n' "$command" > "$pipe"
else
  printf '%s\n' "$command" > "$pipe"
fi
