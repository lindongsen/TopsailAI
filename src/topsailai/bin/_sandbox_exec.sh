#!/bin/bash
# Author: DawsonLin
# Email: lin_dongsen@126.com
# Created: 2026-12-05
# Purpose:
#  Shared pnut sandbox launcher for the bin/ entry points.
#
#  Every wrapper in bin/ ends its dispatch with `exec <command>`. Replacing that
#  `exec` with `sandbox_exec <command>` confines the agent process without
#  changing any other behaviour: when no configuration resolves, sandbox_exec
#  execs the command unchanged.
#
#  Resolution order, first match wins:
#    1. TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT  literal TOML text
#    2. TOPSAILAI_SANDBOX_PNUT_TOML_FILE     path to a TOML file
#    3. {workspace}/.topsailai/pnut.toml     project configuration template
#    4. nothing                              run unconfined
#
#  {workspace} resolves through TOPSAILAI_PROJECT_WORKSPACE, then
#  TOPSAILAI_PROJECT_FOLDER, then TOPSAILAI_PWD. It must not use PWD, because
#  every wrapper cd's into the project root before dispatch, so PWD no longer
#  means the directory the operator invoked from.
#
#  Env:
#    @TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT: string, literal TOML text;
#    @TOPSAILAI_SANDBOX_PNUT_TOML_FILE: string, path to a TOML file;
#    @TOPSAILAI_SANDBOX_MOUNTS: string, extra bind mounts for the rendered
#      template, entries separated by ';' and options separated by ',', for
#      example '/data/plugins,mode=ro;/data/team,mode=rw'. A missing mode means
#      read-only. At most ten entries. Ignored by the CONTENT and FILE sources,
#      which are finished configurations and are never rendered;
#    @TOPSAILAI_SANDBOX_ACTIVE: internal latch, set inside the sandbox;

# The directory holding this helper, which is also the directory holding the
# wrappers that source it. Resolved from the sourced file rather than from the
# caller's $0, because a wrapper may be reached through a symlink and because the
# helper is sourced, not executed.
_SANDBOX_BIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"

# Resolve the workspace the operator is working in.
_sandbox_workspace() {
  local ws="${TOPSAILAI_PROJECT_WORKSPACE:-}"
  [ -n "${ws}" ] || ws="${TOPSAILAI_PROJECT_FOLDER:-}"
  [ -n "${ws}" ] || ws="${TOPSAILAI_PWD:-}"
  printf '%s' "${ws}"
}

# Report whether this process is already inside a sandbox.
#
# The kernel fact is authoritative and is consulted first. A user namespace that
# maps a bounded range reports that range in the third field of uid_map, while an
# unmapped host process reports the full 32-bit range. The environment latch is
# only a fallback for platforms where uid_map cannot be read: a caller can unset
# it, a configuration supplied through TOPSAILAI_SANDBOX_PNUT_TOML_FILE may not
# set it at all, and a stale value inherited from a parent shell would otherwise
# claim confinement that does not exist. Nesting pnut inside pnut fails, so this
# check must not depend on the caller's cooperation.
_sandbox_inside() {
  local map="/proc/self/uid_map"
  if [ -r "${map}" ]; then
    local first second count
    if read -r first second count _ < "${map}" 2>/dev/null && [ -n "${count}" ]; then
      [ "${count}" != "4294967295" ]
      return $?
    fi
  fi
  [ "${TOPSAILAI_SANDBOX_ACTIVE:-}" = "1" ]
}

# Report whether confinement is switched on.
#
# Confinement is off unless the operator asks for it. A committed project
# template must not confine every agent on every host the moment it is checked
# out, because confinement changes where the process may write and a surprise
# change of that kind is indistinguishable from a broken build. The switch is
# therefore the only thing that turns confinement on, and it is read before any
# configuration is resolved so that an off switch never even looks at a file.
#
# Accepted on values are 1, true, yes and on, case-insensitive. Everything else,
# including an empty value, an unset variable and an unrecognised word, means
# off: a typo must not silently enable a security boundary, and it must not
# silently disable one either, which is why the accepted set is explicit rather
# than a truthiness test.
_sandbox_enabled() {
  local value="${TOPSAILAI_SANDBOX_ENABLED:-}"
  case "${value}" in
    1|[Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|[Oo][Nn]) return 0 ;;
  esac
  return 1
}

# Print the interpreter store a virtualenv symlinks into, or nothing.
#
# The store lives outside the repository, so a mount of the virtualenv alone
# leaves the interpreter symlink dangling and the wrapper silently falls back to
# the system interpreter. The store is read from the virtualenv itself rather than
# assumed, because a virtualenv created by `python -m venv` points at a different
# store than one created by uv, and a Cython package has no virtualenv at all.
#
# Two callers share this rule: the workspace virtualenv and the install root's own
# virtualenv. Keeping one definition is what stops the two from drifting when a
# new virtualenv layout appears.
_sandbox_uv_python_dir() {
  local venv="$1"
  [ -n "${venv}" ] || return 0
  [ -e "${venv}/bin/python" ] || return 0
  local real
  real="$(readlink -f "${venv}/bin/python" 2>/dev/null)"
  [ -n "${real}" ] || return 0
  # The interpreter is <store>/bin/python3.13, so the store is two levels up.
  dirname "$(dirname "${real}")"
}

# Print the paths the sandbox must mount, one per line.
#
# Nine values are printed so the caller can read them positionally:
#   repo, git_dir, git_common, venv, uv_python, install_root,
#   install_project_root, install_venv, install_uv_python
#
# Two install shapes must both work, because the same wrappers ship in a source
# checkout and in a Cython package:
#
#   source checkout  bin/ and cli/ hold shell scripts and .py sources, the
#                    interpreter comes from a virtualenv, and git lives above
#                    the package directory.
#   Cython package   cli/ holds ELF executables that link libpython directly, so
#                    no virtualenv exists, and the package directory may sit
#                    outside any git repository.
#
# A linked worktree adds a third variation: it has no virtualenv of its own, its
# git directory lives under the shared git directory rather than inside the tree,
# and git needs both the worktree directory and the common directory.
#
# Every value may legitimately be empty. An empty value means the feature it
# backs is absent here, and the renderer drops the corresponding mount instead of
# substituting a default, because a bind to a path that does not exist fails the
# whole launch.
_sandbox_layout() {
  local ws="$1"
  local repo=""
  local git_dir=""
  local git_common=""
  local venv=""
  local uv_python=""

  # Git is resolved from the workspace, never from the install directory. A
  # package unpacked inside a developer checkout would otherwise report that
  # checkout as its repository and mount the wrong tree.
  if [ -n "${ws}" ] && [ -d "${ws}" ]; then
    repo="$(cd "${ws}" 2>/dev/null && git rev-parse --show-toplevel 2>/dev/null)"
    git_dir="$(cd "${ws}" 2>/dev/null && git rev-parse --absolute-git-dir 2>/dev/null)"
    git_common="$(cd "${ws}" 2>/dev/null && git rev-parse --git-common-dir 2>/dev/null)"
  fi
  [ -n "${repo}" ] || repo="${ws}"

  # An empty workspace yields no repository at all. Synthesizing "${repo}/.git"
  # from an empty repo would produce "/.git", a path that does not exist and that
  # pnut would then be asked to mount. Every value is printed, including the empty
  # ones, because the caller reads them positionally and a short output would shift
  # the install-root values onto the wrong names.
  if [ -z "${repo}" ]; then
    printf '%s\n%s\n%s\n%s\n%s\n%s\n%s\n%s\n%s\n' \
      "" "" "" "" "" "" "" "" ""
    return 0
  fi

  if [ -n "${git_common}" ]; then
    case "${git_common}" in
      /*) ;;
      *) git_common="${repo}/${git_common}" ;;
    esac
    git_common="$(cd "${git_common}" 2>/dev/null && pwd)"
  fi
  [ -n "${git_common}" ] || git_common="${repo}/.git"
  [ -n "${git_dir}" ] || git_dir="${git_common}"

  # The virtualenv is gitignored, so a linked worktree does not have one. The
  # main checkout is the parent of the common git directory. A Cython package has
  # no virtualenv at all, and both candidates are then absent, which leaves the
  # value empty on purpose.
  venv="$(dirname "${git_common}")/.venv"
  [ -d "${venv}" ] || venv="${repo}/.venv"
  [ -d "${venv}" ] || venv=""

  # The virtualenv interpreter is a symlink into the uv interpreter store, which
  # lives outside the repository. Without that store the symlink dangles and the
  # wrapper silently falls back to the system interpreter, which is too old to
  # parse the sources.
  uv_python="$(_sandbox_uv_python_dir "${venv}")"

  # A Cython package has no virtualenv, but its ELF executables still need the
  # Python shared library. On this host libpython is a symlink in /lib pointing
  # into the interpreter store, so mounting /lib alone leaves that symlink
  # dangling and the executable fails to start with "cannot open shared object
  # file". The dependency is read from the executable itself, which is the same
  # store the virtualenv case mounts.
  if [ -z "${uv_python}" ]; then
    local elf="" candidate
    for candidate in "${_SANDBOX_BIN_DIR}/../cli"/*; do
      [ -f "${candidate}" ] || continue
      if head -c 4 "${candidate}" 2>/dev/null | grep -q "ELF"; then
        elf="${candidate}"
        break
      fi
    done
    if [ -n "${elf}" ]; then
      local lib="" _line _arrow _addr
      while IFS= read -r _line; do
        case "${_line}" in
          *libpython*)
            # ldd prints "\tlibpython3.13.so.1.0 => /path/to/lib (0x0000)".
            # The path is the third whitespace-separated field, so it is read
            # into its own variable instead of taking the last token, which is
            # the load address.
            read -r _ _arrow lib _addr <<< "${_line}"
            [ -n "${lib}" ] && [ "${lib}" != "not" ] && break
            lib=""
            ;;
        esac
      done <<< "$(ldd "${elf}" 2>/dev/null)"
      if [ -n "${lib}" ]; then
        lib="$(readlink -f "${lib}" 2>/dev/null)"
        if [ -n "${lib}" ]; then
          uv_python="$(dirname "$(dirname "${lib}")")"
        fi
      fi
    fi
  fi

  # The install root holds bin/ and cli/. It must be mounted in both shapes: in a
  # source checkout it is where the .py sources live, and in a Cython package it
  # is where the ELF executables and their extension modules live. Without it the
  # confined process cannot reach the program it was asked to run.
  #
  # It is reported as empty when it is already covered by a writable mount. The
  # usual case is running the agent from the project directory, where the install
  # root and the workspace are the same path; the template mounts the install root
  # read-only and pnut applies entries in order, so keeping the entry would place a
  # read-only bind on top of the writable workspace bind and silently make the
  # project unwritable. An empty value drops the entry, and the workspace mount
  # already provides the path.
  #
  # The unfiltered path is kept separately, because the virtualenv below is derived
  # from it even when the mount entry itself is dropped.
  local install_dir=""
  if [ -n "${_SANDBOX_BIN_DIR}" ]; then
    install_dir="$(cd "${_SANDBOX_BIN_DIR}/.." 2>/dev/null && pwd)"
  fi
  local install_root="${install_dir}"
  if [ "${install_root}" = "${ws}" ] || [ "${install_root}" = "${repo}" ]; then
    install_root=""
  fi

  # The install root's own project, virtualenv and interpreter store. The rules
  # above cannot find them: they all resolve from the workspace git directory, so
  # when the program is installed in one project and the agent runs in another,
  # the workspace virtualenv is mounted while the one the program actually needs is
  # not. The confined process then cannot import its own dependencies and dies with
  # a ModuleNotFoundError that reads as a missing package rather than a confinement
  # mistake, and `uv run` reports "No project found" because the project root that
  # holds pyproject.toml is outside every mount.
  #
  # The project root is found by walking up from the install root to the nearest
  # directory holding pyproject.toml, so nothing here is a hardcoded path and the
  # rule survives a move, a linked worktree and a different checkout layout. A
  # Cython package has no project root and no virtualenv, and all three values then
  # stay empty on purpose.
  local install_project_root="" install_venv="" install_uv_python=""
  if [ -n "${install_dir}" ]; then
    local probe="${install_dir}"
    while [ "${probe}" != "/" ] && [ "${probe}" != "." ]; do
      if [ -f "${probe}/pyproject.toml" ]; then
        install_project_root="${probe}"
        [ -d "${probe}/.venv" ] && install_venv="${probe}/.venv"
        break
      fi
      probe="$(dirname "${probe}")"
    done

    # Each value is dropped when the workspace already provides the same path.
    # Reporting a path twice renders the same mount twice, which is harmless for a
    # read-only bind but would place a read-only bind on top of the writable
    # workspace bind and silently make the project unwritable.
    [ "${install_project_root}" = "${repo}" ] && install_project_root=""
    [ "${install_project_root}" = "${ws}" ] && install_project_root=""
    [ "${install_venv}" = "${venv}" ] && install_venv=""
    [ -n "${install_venv}" ] && install_uv_python="$(_sandbox_uv_python_dir "${install_venv}")"
  fi

  printf '%s\n%s\n%s\n%s\n%s\n%s\n%s\n%s\n%s\n' \
    "${repo}" "${git_dir}" "${git_common}" "${venv}" "${uv_python}" "${install_root}" \
    "${install_project_root}" "${install_venv}" "${install_uv_python}"
}

# Append the install root's own project, virtualenv and interpreter store.
#
# These three paths belong to the program, not to the project the agent works
# in, so they cannot be expressed as template tokens: a token only substitutes
# into a template that already names it, and a project template written before
# this requirement existed names nothing. Requiring every project to add three
# mount blocks would make a program-side defect a per-project migration, and any
# project that skipped the migration would keep failing with a ModuleNotFoundError
# that reads as a missing package.
#
# The mounts are therefore appended here, after every template mount, which is
# the same position the operator-declared mounts use and for the same reason: an
# appended read-only bind cannot land on top of the writable workspace bind and
# silently make the project unwritable.
#
# Each path is skipped when the workspace already provides it, because a second
# bind on the same path would replace the narrower permission with the wider one
# or vice versa depending on order. Pruning later drops any path that does not
# exist, so a packaged install with no project root and no virtualenv contributes
# nothing here.
_sandbox_append_install_mounts() {
  local output="$1"
  local project_root="$2" install_venv="$3" install_uv_python="$4"
  local repo="$5" ws="$6" venv="$7"
  local path

  for path in "${project_root}" "${install_venv}" "${install_uv_python}"; do
    [ -n "${path}" ] || continue
    case "${path}" in
      *'"'*) continue ;;
    esac
    if [ "${path}" = "${repo}" ] || [ "${path}" = "${ws}" ] \
      || [ "${path}" = "${venv}" ]; then
      continue
    fi
    printf '\n[[mount]]\ntype = "bind"\nsrc = "%s"\ndst = "%s"\nread_only = true\n' \
      "${path}" "${path}" >> "${output}" || return 1
  done
}

# Append operator-declared bind mounts to a rendered configuration.
#
# The template can only name paths that are the same on every host. A plugin
# directory or a team workspace is machine-specific, so it cannot be committed,
# and it cannot be derived from a functional variable either: TOPSAILAI_PLUGIN_TOOLS
# is a semicolon-separated list of importable packages, so using it as a mount
# source would both break on the separator and let a functional setting decide
# what the sandbox can see. The mount list therefore has its own variable.
#
# Entries are appended after every template mount, so an operator-declared
# read-only bind can never land on top of the writable workspace bind and make
# the project silently unwritable.
#
# A missing mode means read-only, because a forgotten option must fail towards
# less access rather than more. A relative path is rejected: pnut resolves it
# against the sandbox working directory, which is not the host directory the
# operator meant.
_sandbox_append_mounts() {
  local output="$1"
  local spec="${TOPSAILAI_SANDBOX_MOUNTS:-}"
  [ -n "${spec}" ] || return 0

  local rest_spec="${spec}" entry path extra mode ro count=0
  while [ -n "${rest_spec}" ]; do
    entry="${rest_spec%%;*}"
    if [ "${entry}" = "${rest_spec}" ]; then
      rest_spec=""
    else
      rest_spec="${rest_spec#*;}"
    fi
    [ -n "${entry}" ] || continue

    count=$((count + 1))
    if [ "${count}" -gt 10 ]; then
      echo "ERROR: TOPSAILAI_SANDBOX_MOUNTS declares more than 10 entries" >&2
      return 1
    fi

    path="${entry%%,*}"
    if [ "${path}" = "${entry}" ]; then
      extra=""
    else
      extra="${entry#*,}"
    fi

    case "${path}" in
      /*) ;;
      *)
        echo "ERROR: sandbox mount path must be absolute: ${path}" >&2
        return 1
        ;;
    esac
    case "${path}" in
      *'"'*)
        echo "ERROR: sandbox mount path contains a double quote: ${path}" >&2
        return 1
        ;;
    esac

    mode="ro"
    if [ -n "${extra}" ]; then
      case ",${extra}," in
        *,mode=rw,*) mode="rw" ;;
        *,mode=ro,*) mode="ro" ;;
        *)
          echo "ERROR: unknown sandbox mount option in: ${entry}" >&2
          return 1
          ;;
      esac
    fi

    ro="true"
    if [ "${mode}" = "rw" ]; then
      ro="false"
    fi
    printf '\n[[mount]]\ntype = "bind"\nsrc = "%s"\ndst = "%s"\nread_only = %s\n' \
      "${path}" "${path}" "${ro}" >> "${output}" || return 1
  done
}
# Discover the TOPSAILAI_* names to pass through to the confined agent.
#
# The pnut configuration clears the environment and keeps an explicit allowlist,
# so a variable the launcher set is dropped unless the template names it. The
# agent then starts with no task and blocks at its input prompt, which reads as
# "the launch failed" rather than as a confinement mistake.
#
# The names are discovered from the environment instead of a hand-written list,
# because a list is a second copy of a contract the launcher already owns: every
# variable the launcher adds has to be remembered here too, and a forgotten one
# fails silently — the agent runs, it just lacks the variable. Scanning the
# environment means a variable the launcher set is passed through with no
# second list to maintain.
#
# The TOPSAILAI_SANDBOX_ namespace is excluded. Those names are the confinement
# control plane: TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT carries the whole rendered
# configuration text, and forwarding it would hand the confined process the very
# policy that confines it. TOPSAILAI_SANDBOX_ACTIVE is a nesting latch the
# confined process must not see either.
#
# A name that is not a plain identifier is skipped, because it would break the
# TOML string when it is appended to the keep array.
_sandbox_discover_keep_names() {
  local name
  while IFS='=' read -r name _rest; do
    [ -n "${name}" ] || continue
    case "${name}" in
      TOPSAILAI_SANDBOX_*) continue ;;
      TOPSAILAI_*) ;;
      *) continue ;;
    esac
    case "${name}" in
      *[!A-Za-z0-9_]*) continue ;;
    esac
    printf '%s\n' "${name}"
  done < <(env)
}

# Append the launcher-provided names to the [env] keep allowlist.
#
# The allowlist lives in the project template, and a template is per project: a
# name declared here would have to be added to every project's own file, which
# turns a program-side defect into a per-project migration. The names are
# therefore appended here, after rendering, so a project that never heard of
# them still works.
#
# Only the [env] section is touched. A configuration also carries a
# [capabilities] keep array, and matching on the word "keep" alone would append
# capability names to it and make pnut reject the whole file.
#
# A name already present is skipped, because a duplicate entry is harmless to
# read but would grow the array on every render. A name that is not a plain
# identifier is skipped as well, because it would break the TOML string.
#
# A configuration with no [env] keep array is left byte-identical: there is no
# allowlist to extend, and inventing one would change what the sandbox keeps.
_sandbox_append_keep() {
  local config="$1"
  shift
  local -a names=("$@")
  [ ${#names[@]} -gt 0 ] || return 0

  local filtered="" name
  for name in "${names[@]}"; do
    case "${name}" in
      *[!A-Za-z0-9_]*) continue ;;
    esac
    # The separator is added between names, not before every name. A leading
    # comma would split into an empty first element and emit an empty quoted
    # string into the TOML array.
    if [ -z "${filtered}" ]; then
      filtered="${name}"
    else
      filtered="${filtered},${name}"
    fi
  done
  [ -n "${filtered}" ] || return 0

  local tmp="${config}.keep.tmp"
  # The names are appended as one new line before the line that closes the
  # array, rather than being spliced into the closing line. Splicing would
  # require the whole array to be accumulated into a single awk variable and
  # re-emitted, which collapses the template's one-name-per-line formatting into
  # one long line. Appending a line leaves every existing line byte-identical.
  #
  # The array is accumulated only to decide whether the previous line ends with
  # a comma, because a TOML array whose last element has no trailing comma
  # needs one added before a new element can follow it.
  awk -v want="${filtered}" '
    BEGIN { n = split(want, names, ",") }
    /^[[:space:]]*\[/ {
      in_env = ($0 ~ /^[[:space:]]*\[env\][[:space:]]*$/)
      in_keep = 0
      print
      next
    }
    in_env && /^[[:space:]]*keep[[:space:]]*=[[:space:]]*\[/ {
      in_keep = 1
      # The array is buffered rather than printed line by line, because the
      # new names have to be inserted before the closing line and the line
      # before it may need a comma added. Buffering keeps every existing line
      # byte-identical while still allowing that one edit.
      #
      # seen accumulates the whole array so a name that is already listed is
      # not appended a second time.
      seen = $0
      buf = ""
      if ($0 ~ /\][[:space:]]*$/) {
        # A one-element array closes on the opening line.
        emit_one_line()
        in_keep = 0
      } else {
        buf = $0
      }
      next
    }
    in_keep {
      if ($0 ~ /\][[:space:]]*$/) {
        emit_block()
        in_keep = 0
      } else {
        buf = buf "\n" $0
        seen = seen $0
      }
      next
    }
    { print }

    # Print the buffered array with the new names appended after its last
    # element, then the closing line.
    #
    # The closing line can carry the last element before the bracket, as in
    #   "LANG"]
    # In that case the element is split off so it can receive a comma and the
    # new names can follow it, and the bracket is emitted alone on its own line.
    # When the bracket is alone, the last element is the final non-empty line of
    # the buffer, unless that line is the opening bracket.
    #
    # A comma is added to the last element only when it does not already end
    # with one, and never after the opening bracket, because a missing comma
    # would make the file invalid TOML and a comma after "[" would too.
    #
    # The loop counters are locals, so they cannot clobber the global n that
    # holds the number of names.
    function emit_block(   out, j, lines, count, last, i, elem) {
      # Split a trailing element off the closing line, if there is one.
      elem = $0
      sub(/\][[:space:]]*$/, "", elem)
      sub(/[[:space:]]+$/, "", elem)

      if (elem != "") {
        seen = seen elem
        if (elem !~ /,[[:space:]]*$/) {
          elem = elem ","
        }
        print buf
        print elem
        out = "        "
        for (j = 1; j <= n; j++) {
          if (index(seen, "\"" names[j] "\"") == 0) {
            out = out "\"" names[j] "\","
          }
        }
        if (out != "        ") {
          print out
        }
        print "]"
        return
      }

      # The bracket is alone on its line. The last element is the final
      # non-empty line of the buffer, unless that line is the opening bracket.
      count = split(buf, lines, "\n")
      last = 0
      for (i = 1; i <= count; i++) {
        if (lines[i] != "") {
          last = i
        }
      }
      if (last > 0 && lines[last] !~ /\[[[:space:]]*$/ && lines[last] !~ /,[[:space:]]*$/) {
        lines[last] = lines[last] ","
      }
      for (i = 1; i <= count; i++) {
        print lines[i]
      }
      out = "        "
      for (j = 1; j <= n; j++) {
        if (index(seen, "\"" names[j] "\"") == 0) {
          out = out "\"" names[j] "\","
        }
      }
      if (out != "        ") {
        print out
      }
      print $0
    }

    # A single-line array is rewritten in place, which is the only case where
    # the existing line is not left byte-identical.
    function emit_one_line(   out, j) {
      out = $0
      sub(/,?[[:space:]]*\][[:space:]]*$/, "", out)
      for (j = 1; j <= n; j++) {
        if (index($0, "\"" names[j] "\"") == 0) {
          out = out ",\"" names[j] "\""
        }
      }
      print out "]"
    }
  ' "$config" > "${tmp}" || {
    rm -f "${tmp}"
    return 1
  }
  mv "${tmp}" "${config}" || {
    rm -f "${tmp}"
    return 1
  }
}

# Render @PLACEHOLDER@ tokens from the current environment.
#
# The project configuration is a template rather than a finished file because
# every path in it is a runtime value: the agent home, the workspace, the git
# directory and the virtualenv all differ per host and per checkout. A committed
# file with absolute paths would be wrong everywhere except the machine that
# wrote it.
#
# Substitution uses shell parameter expansion rather than sed. A path is
# operator-controlled and may contain the sed delimiter, an ampersand, or a
# backslash, all of which sed would interpret and silently corrupt. Comment lines
# are copied verbatim so the template can document its own tokens.
_sandbox_render() {
  local template="$1"
  local output="$2"
  local home
  home="$(_sandbox_home)"
  local ws
  ws="$(_sandbox_workspace)"

  local repo="" git_dir="" git_common="" venv="" uv_python="" install_root=""
  local install_project_root="" install_venv="" install_uv_python=""
  {
    IFS= read -r repo
    IFS= read -r git_dir
    IFS= read -r git_common
    IFS= read -r venv
    IFS= read -r uv_python
    IFS= read -r install_root
    IFS= read -r install_project_root
    IFS= read -r install_venv
    IFS= read -r install_uv_python
  } <<< "$(_sandbox_layout "${ws}")"

  local line
  : > "${output}" || return 1
  while IFS= read -r line || [ -n "${line}" ]; do
    case "${line}" in
      \#*)
        printf '%s\n' "${line}" >> "${output}" || return 1
        continue
        ;;
    esac
    line="${line//@TOPSAILAI_HOME@/${home}}"
    line="${line//@PROJECT_WORKSPACE@/${ws}}"
    line="${line//@REPO_ROOT@/${repo}}"
    line="${line//@GIT_DIR@/${git_dir}}"
    line="${line//@GIT_COMMON_DIR@/${git_common}}"
    line="${line//@VENV_DIR@/${venv}}"
    line="${line//@UV_PYTHON_DIR@/${uv_python}}"
    line="${line//@INSTALL_ROOT@/${install_root}}"
    line="${line//@INSTALL_PROJECT_ROOT@/${install_project_root}}"
    line="${line//@INSTALL_VENV_DIR@/${install_venv}}"
    line="${line//@INSTALL_UV_PYTHON_DIR@/${install_uv_python}}"
    printf '%s\n' "${line}" >> "${output}" || return 1
  done < "${template}"

  # The install root's own paths are appended before the operator mounts, so an
  # operator entry can still override a program-supplied one by naming the same
  # path with a different mode.
  _sandbox_append_install_mounts "${output}" \
    "${install_project_root}" "${install_venv}" "${install_uv_python}" \
    "${repo}" "${ws}" "${venv}" || return 1

  # Appended after the template so an operator mount can never shadow a
  # template mount, and before pruning so an entry naming an absent path is
  # dropped by the same rule that drops an absent template path.
  _sandbox_append_mounts "${output}" || return 1
  # The keep allowlist is extended after the template so a project that never
  # named a launcher-provided variable still passes it to the confined agent.
  # The names are discovered from the environment, so a variable the launcher
  # adds is passed through without a second list to maintain. This runs before
  # pruning, which only rewrites bind entries and leaves the [env] section
  # untouched.
  local -a keep_names
  mapfile -t keep_names < <(_sandbox_discover_keep_names)
  _sandbox_append_keep "${output}" "${keep_names[@]}" || return 1
}

# Drop bind entries whose source path does not exist.
#
# A rendered template names paths that may be absent on a given host, and pnut
# fails the whole launch when a bind source is missing. Removing the entry is
# correct rather than substituting a default: an absent path means the feature it
# backs is not used here, so the sandbox does not need it.
#
# Only bind entries carry a src. tmpfs, proc, mqueue and file entries are kept
# unconditionally, so the scan buffers one entry at a time and decides per block
# instead of per line.
_sandbox_prune_missing() {
  local config="$1"
  local pruned="${config}.pruned"
  local entry=""
  local keep=1
  local line

  : > "${pruned}" || return 1
  while IFS= read -r line || [ -n "${line}" ]; do
    if [ "${line}" = "[[mount]]" ]; then
      if [ -n "${entry}" ] && [ "${keep}" -eq 1 ]; then
        printf '%s' "${entry}" >> "${pruned}" || return 1
      fi
      entry="${line}"$'\n'
      keep=1
      continue
    fi

    if [ -z "${entry}" ]; then
      printf '%s\n' "${line}" >> "${pruned}" || return 1
      continue
    fi

    entry="${entry}${line}"$'\n'
    case "${line}" in
      src\ =\ \"*\")
        local src="${line#src = \"}"
        src="${src%\"}"
        # An empty src means the template token resolved to nothing, which
        # happens in a packaged install where there is no git directory and no
        # virtualenv. Such an entry must be dropped for the same reason a
        # missing path is dropped: pnut fails the whole launch on a bind it
        # cannot resolve. Testing only for a missing path would keep the empty
        # entry, because -e "" is false but -n "" is also false.
        if [ -z "${src}" ] || [ ! -e "${src}" ]; then
          keep=0
        fi
        ;;
    esac
  done < "${config}"

  if [ -n "${entry}" ] && [ "${keep}" -eq 1 ]; then
    printf '%s' "${entry}" >> "${pruned}" || return 1
  fi
  mv "${pruned}" "${config}"
}

# Ensure the scratch directory exists and print it.
#
# The configuration must live under {workspace}/.tmp because the sandbox mounts a
# tmpfs over /tmp: a configuration written to the host /tmp is shadowed inside the
# sandbox, so pnut would report that it cannot read the file it was just given.
#
# The directory is created here rather than in each caller because both the
# staging file and the content-addressed file need it, and a caller that forgot
# the guard would fail with a bare "No such file or directory" from pnut instead
# of a message naming the workspace.
_sandbox_scratch_dir() {
  local ws
  ws="$(_sandbox_workspace)"
  if [ -z "${ws}" ] || [ ! -d "${ws}" ]; then
    echo "ERROR: cannot place the sandbox configuration: workspace not found" >&2
    echo "       set TOPSAILAI_PROJECT_WORKSPACE to the project directory" >&2
    return 1
  fi
  local dir="${ws}/.tmp"
  if [ ! -d "${dir}" ]; then
    mkdir -p "${dir}" 2>/dev/null || {
      echo "ERROR: cannot create ${dir} for the sandbox configuration" >&2
      return 1
    }
  fi
  printf '%s' "${dir}"
}

# Write configuration text to a content-addressed file and print its path.
#
# The name is derived from the content, so a repeated launch with the same
# environment reuses one file instead of creating a new one. A unique name per
# launch grows the workspace without bound: 27 files accumulated during a single
# afternoon of probing. Content addressing also keeps two agents in one workspace
# from overwriting each other, because different environments produce different
# content and therefore different names.
#
# The body is a parameter rather than a path because the caller may hold the text
# in a variable (TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT) or in a staging file it has
# just rendered. Naming the file before the content exists is impossible, so the
# content must arrive first.
_sandbox_scratch() {
  local body="$1"
  local dir
  dir="$(_sandbox_scratch_dir)" || return 1
  local sum _rest
  read -r sum _rest <<< "$(printf '%s' "${body}" | cksum)"
  local out="${dir}/pnut.${sum}.toml"
  # The body is written byte for byte. Appending a newline would make the file
  # differ from the content the operator supplied, and the checksum that names
  # the file is computed over the body, so a rewritten body would also make the
  # name disagree with the content it claims to describe.
  printf '%s' "${body}" > "${out}" || {
    echo "ERROR: cannot write ${out}" >&2
    return 1
  }
  printf '%s' "${out}"
}

# Content-address an existing file and print the resulting path.
#
# Used when the body already exists on disk, which is the case for a rendered
# template. Reading it into a shell variable first would strip trailing newlines
# through command substitution, so the stored file would no longer equal the
# rendered one and its checksum name would describe different bytes.
_sandbox_scratch_from_file() {
  local source="$1"
  local dir
  dir="$(_sandbox_scratch_dir)" || return 1
  local sum _rest
  read -r sum _rest <<< "$(cksum < "${source}")" || return 1
  local out="${dir}/pnut.${sum}.toml"
  if [ "${source}" != "${out}" ]; then
    mv -f "${source}" "${out}" || {
      echo "ERROR: cannot store ${out}" >&2
      return 1
    }
  fi
  printf '%s' "${out}"
}

# Keep only the newest scratch configurations.
#
# Content addressing bounds the file count to the number of distinct
# environments, but that number still grows as interpreters, worktrees and agent
# homes change over time. A fixed retention keeps the directory bounded without
# needing a timer: an older entry is regenerated on demand because its name is
# derived from content rather than allocated.
#
# Age is part of the contract, not an optimisation. A launch resolves a path and
# then hands it to the confinement binary, so between those two moments the file
# belongs to that launch. Pruning purely by recency deleted a configuration that
# another process had already resolved and was about to use, which made the
# binary fail on a missing file. Only entries older than the grace window can be
# abandoned, so a freshly resolved path is never reclaimed by a concurrent
# launch.
_sandbox_prune_scratch() {
  local dir
  dir="$(_sandbox_scratch_dir)" || return 0
  local keep=10
  local grace=60
  local now
  now="$(date +%s)" || return 0
  local count
  count="$(find "${dir}" -maxdepth 1 -name 'pnut.*.toml' -type f 2>/dev/null | wc -l)"
  [ "${count}" -gt "${keep}" ] || return 0
  find "${dir}" -maxdepth 1 -name 'pnut.*.toml' -type f -printf '%T@ %p\n' 2>/dev/null \
    | sort -n \
    | while IFS= read -r line; do
        local stamp="${line%% *}"
        local stale="${line#* }"
        [ -n "${stale}" ] || continue
        local age=$(( now - ${stamp%.*} ))
        [ "${age}" -ge "${grace}" ] || continue
        rm -f "${stale}" && echo "removed stale sandbox config ${stale}" >&2
      done
}

# Resolve the configuration to use, printing its path or nothing.
#
# The switch is checked before any path is examined, so an off switch cannot be
# affected by a malformed file, a missing file, or a workspace that does not
# exist. Confinement is opt-in, and the default is off.
#
# Every branch that produces configuration text hands that text to
# _sandbox_scratch, which names the file after its content. The template branch
# renders into a staging file first because pruning needs a file to rewrite in
# place, then reads the result back so the final name still reflects the content.
_sandbox_config() {
  local ws
  ws="$(_sandbox_workspace)"

  _sandbox_enabled || return 0

  if [ -n "${TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT:-}" ]; then
    local out
    out="$(_sandbox_scratch "${TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT}")" || return 1
    _sandbox_prune_scratch
    printf '%s' "${out}"
    return 0
  fi

  if [ -n "${TOPSAILAI_SANDBOX_PNUT_TOML_FILE:-}" ]; then
    if [ ! -f "${TOPSAILAI_SANDBOX_PNUT_TOML_FILE}" ]; then
      echo "ERROR: TOPSAILAI_SANDBOX_PNUT_TOML_FILE not found: ${TOPSAILAI_SANDBOX_PNUT_TOML_FILE}" >&2
      return 1
    fi
    printf '%s' "${TOPSAILAI_SANDBOX_PNUT_TOML_FILE}"
    return 0
  fi

  local template="${ws}/.topsailai/pnut.toml"
  if [ -f "${template}" ]; then
    local dir
    dir="$(_sandbox_scratch_dir)" || return 1
    # The staging name is unique per process and deliberately does not match the
    # pnut.*.toml retention glob: two agents launching in one workspace would
    # otherwise render into the same path and interleave their output, and a
    # crashed render would leave a file that retention could never reclaim.
    local staging="${dir}/pnut-render.$$.toml"
    _sandbox_render "${template}" "${staging}" || return 1
    _sandbox_prune_missing "${staging}" || return 1
    # The rendered file is renamed rather than read into a variable. Command
    # substitution strips every trailing newline, so reading it back would make
    # the stored configuration differ from the rendered one and would make the
    # checksum in the filename describe different bytes than the file holds.
    local out
    out="$(_sandbox_scratch_from_file "${staging}")" || {
      rm -f "${staging}"
      return 1
    }
    _sandbox_prune_scratch
    printf '%s' "${out}"
    return 0
  fi

  return 0
}

# Print the shared agent home, resolving the same default the renderer uses.
#
# The pnut configuration rewrites HOME to a private scratch directory, so a home
# resolved from HOME after confinement names a directory no other process can
# see. Callers resolve it here, before confinement, so the value comes from the
# operator's real environment and matches what the template was rendered with.
_sandbox_home() {
  printf '%s' "${TOPSAILAI_HOME:-${HOME}/.topsailai}"
}

# Print the pnut executable to use, or nothing when it is unavailable.
#
# The agent home carries its own bin directory so a host does not need a
# system-wide install: {TOPSAILAI_HOME}/bin/pnut is preferred over PATH, because
# the home is the one location the operator controls per deployment and it
# survives a package upgrade. PATH remains the fallback so a distribution
# package or a developer build keeps working unchanged.
_sandbox_pnut() {
  local home
  home="$(_sandbox_home)"
  local candidate="${home}/bin/pnut"
  if [ -x "${candidate}" ]; then
    printf '%s' "${candidate}"
    return 0
  fi
  command -v pnut 2>/dev/null
}

# Report that a resolved configuration cannot be enforced, and stop.
#
# Exiting rather than running unconfined is deliberate: the operator asked for
# confinement by supplying a configuration, so silently dropping it would turn a
# security decision into a no-op that no test can observe.
_sandbox_no_pnut() {
  local config="$1"
  echo "ERROR: a sandbox configuration resolved to ${config}" >&2
  echo "       but pnut was not found in {TOPSAILAI_HOME}/bin or on PATH" >&2
  echo "       install pnut at {TOPSAILAI_HOME}/bin/pnut to confine the agent" >&2
  exit 78
}

# Report that confinement cannot be entered because a user namespace already
# exists.
#
# pnut cannot nest inside another user namespace: writing the child uid_map is
# refused with EPERM, so the re-exec would fail outright. Returning unchanged is
# therefore the only workable outcome, but returning silently is not, because the
# operator asked for confinement and would otherwise be unable to tell an
# unconfined run from a confined one. The warning is emitted only when the switch
# is on and the existing namespace is not this helper's own, which is what keeps
# an ordinary re-exec inside the sandbox from warning about itself.
_sandbox_warn_foreign_namespace() {
  _sandbox_enabled || return 0
  _sandbox_inside || return 0
  [ "${TOPSAILAI_SANDBOX_ACTIVE:-}" = "1" ] && return 0

  echo "WARNING: TOPSAILAI_SANDBOX_ENABLED is on but this process already runs" >&2
  echo "         inside a user namespace, and pnut cannot nest inside one." >&2
  echo "         The command runs unconfined. Start it outside the namespace," >&2
  echo "         or drop the switch, to avoid this ambiguity." >&2
}

# Run a command inside the pnut sandbox, or unchanged when no config resolves.
sandbox_exec() {
  if _sandbox_inside; then
    _sandbox_warn_foreign_namespace
    exec "$@"
  fi

  local config
  config="$(_sandbox_config)" || exit 78

  if [ -z "${config}" ]; then
    exec "$@"
  fi

  local pnut
  pnut="$(_sandbox_pnut)"
  [ -n "${pnut}" ] || _sandbox_no_pnut "${config}"

  # Pin the shared agent home before entering the sandbox, for the same reason
  # sandbox_reexec does: the configuration rewrites HOME, so an unset or empty
  # TOPSAILAI_HOME would otherwise resolve to the sandbox's private scratch home.
  export TOPSAILAI_HOME="$(_sandbox_home)"

  exec "${pnut}" --config "${config}" -- "$@"
}

# Re-execute the calling script inside the sandbox, or return when unconfined.
#
# A wrapper chooses its interpreter before any command runs, so the sandbox must
# be entered before that choice: re-executing the script puts the confined
# environment in place first, which is what makes the configuration's own
# variables visible to the dispatch logic. Returning rather than exec'ing when no
# configuration resolves is what keeps an unconfined host from looping, because
# the re-executed script would otherwise reach this point again with nothing set.
sandbox_reexec() {
  if _sandbox_inside; then
    _sandbox_warn_foreign_namespace
    return 0
  fi

  local config
  config="$(_sandbox_config)" || exit 78

  if [ -z "${config}" ]; then
    return 0
  fi

  local pnut
  pnut="$(_sandbox_pnut)"
  [ -n "${pnut}" ] || _sandbox_no_pnut "${config}"

  # The sandbox rewrites HOME to a private scratch directory, so an unset or
  # empty TOPSAILAI_HOME would resolve to that scratch home instead of the
  # shared one, and every session file would land in a tmpfs that no other
  # process can see. Pin the value the template was rendered with, so the
  # confined agent writes to the same home the host CLI reads.
  export TOPSAILAI_HOME="$(_sandbox_home)"

  exec "${pnut}" --config "${config}" -- "$@"
}
