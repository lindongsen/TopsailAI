'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2025-10-18
  Purpose: Module introspection and dynamic import utilities
'''

import importlib.machinery
import os
import sys
import re
import pkgutil

from topsailai.logger import logger


DEFAULT_CONN_CHAR = "."


class ModuleDiscoveryError(Exception):
    """Raised when a configured module path cannot be used for discovery.

    The message always names the offending path and the reason, so a wrong
    plugin path is reported as a configuration problem instead of surfacing as
    an unrelated ``TypeError`` or ``AttributeError`` from inside the scanner.
    """


def _has_package_initializer(path: str) -> bool:
    """Return whether a directory has an importable package initializer."""
    return any(
        os.path.isfile(os.path.join(path, f"__init__{suffix}"))
        for suffix in importlib.machinery.all_suffixes()
    )


def get_mod(path):
    """Dynamically import a module by its path.

    Args:
        path: Module path as string, e.g. 'base.internal_handlers'

    Returns:
        module: Imported module object
    """
    try:
        return __import__(path, None, None, [path.split('.')[-1]])
    except ModuleNotFoundError:
        pass
    return None

def get_var(path:str, name, need_module_log=True):
    """Get a variable from a module by path and name.

    Args:
        path: Module path or full path including variable name
        name: Variable name (optional if included in path)

    Returns:
        object: The variable value, or None if not found

    Note:
        If name is not provided, it will be extracted from the path
    """
    if not name:
        path, name = path.rsplit('.', 1)
    sub_mod = get_mod(path)
    var = None
    try:
        var = getattr(sub_mod, name)
    except Exception as e:
        if need_module_log:
            logger.warning(f"{sub_mod}, {name}, {e}")
    return var

def _resolve_package(path):
    """Resolve a package path for submodule discovery.

    Args:
        path: Package path, e.g. 'base.internal_handlers'

    Returns:
        tuple: (module, reason). ``module`` is the imported package and
        ``reason`` is empty on success. On failure ``module`` is None and
        ``reason`` states why the path cannot be used for discovery, so a
        caller can report a configuration problem instead of an unrelated
        TypeError from the scanner.

    Note:
        The import is performed here instead of through ``get_mod`` because
        ``get_mod`` discards the exception, and the exception is exactly the
        diagnostic a wrong configured path needs. The module is imported once,
        so a failing package is never executed twice.
    """
    try:
        mod = importlib.import_module(path)
    except Exception as e:
        return None, "cannot import package [%s]: %s: %s" % (path, type(e).__name__, e)
    if not hasattr(mod, "__path__"):
        return None, "[%s] is a module, not a package; discovery needs a package" % path
    return mod, ""


def _import_failure_reason(path):
    """Return why a module path cannot be imported, for a diagnostic message.

    Args:
        path: Module path, e.g. 'my_plugin.broken_tool'

    Returns:
        str: The exception type and message, or a marker when the retry
        unexpectedly succeeded.
    """
    try:
        importlib.import_module(path)
    except Exception as e:
        return "%s: %s" % (type(e).__name__, e)
    return "imported successfully on retry"


def _iter_sub_mods(mod):
    """Yield non-package submodule names of an imported package, sorted.

    Args:
        mod: Imported package module.

    Returns:
        list: Sorted submodule names, excluding packages and dunder modules.
    """
    mod_name_set = []
    for _, modname, ispkg in pkgutil.iter_modules(mod.__path__):
        if not ispkg and not modname.startswith('__'):
            mod_name_set.append(modname)
    return sorted(mod_name_set)


def list_sub_mods_name(path):
    """List all non-package submodule names in a package.

    Args:
        path: Package path, e.g. 'base.internal_handlers'

    Returns:
        list: List of submodule names, or None if package not found

    Note:
        Only returns modules that are not packages and don't start with '__'.
        Names are sorted lexicographically so that downstream consumers
        (tool registries, hook registries, etc.) are deterministic across
        processes and filesystems.
        A path that cannot be used for discovery is logged at ERROR with the
        reason, because the usual cause is a wrong configured plugin path.
    """
    mod, reason = _resolve_package(path)
    if not mod:
        logger.error("cannot list submodules: %s", reason)
        return None
    return _iter_sub_mods(mod)

def get_function_map(
        path,
        key="TOOLS",
        prefix_name="",
        conn_char=DEFAULT_CONN_CHAR,
        hook_check=None,
        need_module_log=True,
        module_sources=None,
    ):
    """Create a mapping of function names to functions from modules.

    This function scans modules in a package and collects functions
    stored in a specific variable (typically used for tool registration).

    Args:
        path: Package path to search for modules
        key: Variable name to look for in each module (default: "TOOLS")
        prefix_name: Prefix for function names in the map
            - If None: uses 'path' as prefix
            - If "": uses module name as prefix
            - Otherwise: uses the specified prefix
        hook_check: func(module) -> bool.
        module_sources: Optional output mapping from module basename to registration path.

    Returns:
        dict: Mapping of function names (with prefixes) to function objects

    Example:
        {
            "cmd_tool.exec_cmd": exec_cmd_function
        }
    """
    if not conn_char:
        conn_char = DEFAULT_CONN_CHAR
    assert len(conn_char) == 1

    if prefix_name is None:
        prefix_name = path

    modules_map = {}
    sub_mod_names = list_sub_mods_name(path)
    if sub_mod_names is None:
        # list_sub_mods_name is the discovery seam and already logged the exact
        # reason. It is resolved once more only so the exception carries the same
        # text: a caller that sees only the traceback still learns which path is
        # wrong and why. The repeated import is confined to this fatal path, so a
        # module body that failed to import runs at most one extra time before the
        # process aborts.
        _, reason = _resolve_package(path)
        raise ModuleDiscoveryError(reason)

    for sub_modname in sub_mod_names:
        mod_path = "%s.%s" % (path, sub_modname)
        try:
            mod_obj = get_mod(mod_path)
        except Exception as e:
            # A submodule that raises while importing is reported instead of
            # aborting the whole registry: the remaining members are still
            # usable, and the message names the exact module and reason.
            logger.error(
                "cannot import module [%s] while discovering [%s]: %s: %s",
                mod_path, path, type(e).__name__, e,
            )
            continue
        if not mod_obj:
            # A submodule that cannot be imported is reported instead of being
            # skipped silently: the usual cause is a broken plugin module, and
            # a silent skip makes the missing tool look like a configuration
            # mistake somewhere else.
            logger.error(
                "cannot import module [%s] while discovering [%s]: %s",
                mod_path, path, _import_failure_reason(mod_path),
            )
            continue

        if hook_check and not hook_check(mod_obj):
            continue

        values = get_var(mod_path, key, need_module_log=need_module_log)
        if not values:
            continue

        iter_values = None
        if isinstance(values, dict):
            iter_values = values.items()
        elif isinstance(values, (list, set, tuple)):
            iter_values = enumerate(values)
        if iter_values is None:
            logger.error(
                "invalid [%s] in module [%s]: expected dict, list, set or tuple, got %s",
                key, mod_path, type(values).__name__,
            )
            continue

        for v_name, v_func in iter_values:
            if not isinstance(v_name, str):
                v_name = v_func.__name__
            m_key = f"{sub_modname}{conn_char}{v_name}"
            if prefix_name:
                m_key = f"{prefix_name}{conn_char}{m_key}"
            modules_map[m_key] = v_func
            if module_sources is not None:
                module_sources[sub_modname] = mod_path
    return modules_map

def is_valid_module_name(name):
    """Check if a string is a valid Python module name.

    Valid module names follow Python identifier rules: start with a letter or
    underscore, followed by letters, digits, or underscores.

    Args:
        name (str): The string to validate.

    Returns:
        bool: True if the string is a valid module name, False otherwise.
    """
    pattern = r'^[a-zA-Z_][a-zA-Z0-9_]*$'
    return bool(re.match(pattern, name))

def get_path_for_sys_and_package(path:str) -> tuple[str|None, str|None]:
    """Split a filesystem path into a sys.path entry and a Python package path.

    This function attempts to match the given path against entries in sys.path.
    If a match is found, returns the matched sys.path entry and the remainder
    as a dot-separated package path. If no match is found, it walks up the
    directory tree to find the outermost directory that is a Python package.

    Args:
        path (str): A filesystem path that may be inside a Python package.

    Returns:
        tuple[str|None, str|None]:
            - sys_path: The matched sys.path entry (or directory containing the
              outermost package). None if not applicable.
            - pkg_path: The dot-separated Python package path relative to
              sys_path. If sys_path is None, pkg_path is the original path.
    """
    sys_path = None
    pkg_path = path
    if '/' in path:
        for _curr_sys_path in sys.path:
            if not _curr_sys_path:
                continue
            if _curr_sys_path[0] == ".":
                continue
            if not path.startswith(_curr_sys_path):
                continue
            if _curr_sys_path[-1] == "/":
                _curr_sys_path = _curr_sys_path[:-1]

            if len(path) != len(_curr_sys_path):
                # path:           /tmp/m1/m2
                # _curr_sys_path: /tmp/m
                if path[len(_curr_sys_path)] != '/':
                    continue

            # matched
            sys_path = _curr_sys_path
            pkg_path = path.replace(sys_path, "").replace("/", ".")
            if pkg_path and pkg_path[0] == ".":
                pkg_path = pkg_path[1:]
            return (sys_path, pkg_path)

        # debug
        # print(">>> no match with sys.path")

        # path:     /libs/a/b/c
        # sys_path: /libs/a/b
        # pkg_path: c
        sys_path = os.path.dirname(path)
        pkg_path = os.path.basename(path)
        for _ in range(100):
            if not _has_package_initializer(sys_path):
                break
            _base_name = os.path.basename(sys_path)
            if not is_valid_module_name(_base_name):
                break
            pkg_path = _base_name + "." + pkg_path
            sys_path = os.path.dirname(sys_path)
        # end for
        return (sys_path, pkg_path)
    else:
        # from xxx.topsailai.tools import TOOLS
        pass
    return (sys_path, pkg_path)

def get_external_function_map(
        path:str,
        key:str="TOOLS",
        prefix_name:str="",
        conn_char=DEFAULT_CONN_CHAR,
        hook_check=None,
        need_module_log=True,
        module_sources=None,
    ):
    """Create a mapping of function names to functions from modules.

    This function scans modules in a package and collects functions
    stored in a specific variable (typically used for tool registration).

    Args:
        path: Package path to search for modules
        key: Variable name to look for in each module (default: "TOOLS")
        prefix_name: Prefix for function names in the map
            - If None: uses 'path' as prefix
            - If "": uses module name as prefix
            - Otherwise: uses the specified prefix

    Returns:
        dict: Mapping of function names (with prefixes) to function objects

    Example:
        {
            "cmd_tool.exec_cmd": exec_cmd_function
        }
    """
    path = path.strip()
    if not path:
        return

    sys_path, pkg_path = get_path_for_sys_and_package(path)
    logger.info(
        "loading external functions: path=[%s], pkg=[%s], key=[%s], prefix=[%s]",
        path, pkg_path, key, prefix_name,
    )

    if sys_path and sys_path not in sys.path:
        sys.path.append(sys_path)

    if not pkg_path:
        reason = "cannot resolve a package path from [%s]" % path
        logger.error(reason)
        raise ModuleDiscoveryError(reason)

    source_options = {} if module_sources is None else {"module_sources": module_sources}
    try:
        return get_function_map(
            pkg_path, key, prefix_name,
            conn_char=conn_char,
            hook_check=hook_check,
            need_module_log=need_module_log,
            **source_options,
        )
    except ModuleDiscoveryError as e:
        # Name the configured path as well as the resolved package, because the
        # operator configured the former and the two differ whenever the path
        # was resolved through sys.path or package traversal.
        reason = "cannot load [%s] (resolved package [%s]): %s" % (path, pkg_path, e)
        logger.error(reason)
        raise ModuleDiscoveryError(reason) from e
