import os
import sys


def _resolve_module_dir() -> str:
    """Return this module's own directory without trusting the working directory.

    A compiled module embeds a *relative* ``__file__``, which resolves against
    the current working directory and yields a wrong source root whenever the
    launcher starts the program from another directory.  An absolute
    ``__file__`` is authoritative for a source run; otherwise the path the
    launcher execs (``sys.argv[0]``) and finally ``/proc/self/exe`` are the
    trustworthy anchors.
    """
    module_file = globals().get("__file__", "")
    for candidate in (
        module_file if os.path.isabs(module_file) else "",
        sys.argv[0] if sys.argv else "",
        "/proc/self/exe",
    ):
        if candidate and os.path.isfile(candidate):
            return os.path.dirname(os.path.realpath(candidate))
    return os.path.dirname(os.path.abspath(module_file))


# Add the project source tree to sys.path so scripts in this directory can
# import the ``topsailai`` package.  This script lives at
# <repo-root>/src/topsailai/cli/_import_topsailai.py, so the source root is
# three levels up from here.
PROJECT_FOLDER_BASE = os.path.dirname(os.path.dirname(_resolve_module_dir()))
sys.path.insert(0, PROJECT_FOLDER_BASE)

# fallback/backstop
if not os.path.exists(sys.path[0]):
    PROJECT_FOLDER = os.path.abspath(os.path.join(_resolve_module_dir(), ".."))
    sys.path.insert(0, os.path.join(PROJECT_FOLDER, ".."))
