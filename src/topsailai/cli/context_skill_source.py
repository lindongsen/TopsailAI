"""Resolve `skill://` context sources for topsailai_launch_agent.

A context source may name a document inside a skill instead of a file path:

    skill://<skill-name>/<relative-path-inside-the-skill-folder>

The skill name is the skill folder basename (the name the skill registry uses)
or the `name` declared in the skill's SKILL.md front-matter. The relative path
is resolved inside the matched skill folder and must not escape it.

Every failure (unknown skill, ambiguous skill name, missing document, path
traversal) raises ValueError so the caller can report it instead of silently
skipping the source.
"""

import os
import sys

SKILL_SCHEME = "skill://"


def is_skill_source(value: str) -> bool:
    """Return True when the context source string uses the skill:// scheme."""
    return isinstance(value, str) and value.startswith(SKILL_SCHEME)


def parse_skill_source(value: str) -> tuple[str, str]:
    """Split a skill:// source into (skill_name, relative_path).

    Raises ValueError when the skill name or the relative path is missing, or
    when the relative path is absolute or escapes the skill folder.
    """
    remainder = value[len(SKILL_SCHEME):].strip()
    if not remainder:
        raise ValueError(f"skill source {value!r} is missing the skill name")
    skill_name, separator, relative_path = remainder.partition("/")
    skill_name = skill_name.strip()
    if not skill_name:
        raise ValueError(f"skill source {value!r} is missing the skill name")
    if not separator:
        raise ValueError(
            f"skill source {value!r} is missing the document path; "
            f"expected {SKILL_SCHEME}<skill-name>/<relative-path>"
        )
    relative_path = relative_path.strip()
    if not relative_path:
        raise ValueError(f"skill source {value!r} is missing the document path")
    if os.path.isabs(relative_path):
        raise ValueError(
            f"skill source {value!r} uses an absolute document path; "
            "the path must be relative to the skill folder"
        )
    if ".." in relative_path.replace("\\", "/").split("/"):
        raise ValueError(
            f"skill source {value!r} escapes the skill folder via '..'"
        )
    return skill_name, relative_path


def _import_skill_tool():
    """Import topsailai.skill_hub.skill_tool with the repository on sys.path."""
    if __package__:
        from topsailai.skill_hub import skill_tool

        return skill_tool
    cli_dir = os.path.dirname(os.path.abspath(__file__))
    src_dir = os.path.dirname(cli_dir)
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from topsailai.skill_hub import skill_tool

    return skill_tool


def resolve_skill_folder(skill_name: str) -> str:
    """Return the folder of the skill whose basename or front-matter name matches.

    Raises ValueError when no skill matches or when several skills match.
    """
    skill_tool = _import_skill_tool()
    matches: list[str] = []
    for root in skill_tool.get_skill_search_roots():
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            depth = os.path.relpath(dirpath, root).count(os.sep) + 1
            if depth > skill_tool.get_skill_search_max_depth():
                dirnames[:] = []
                continue
            if "SKILL.md" not in filenames and "skill.md" not in filenames:
                continue
            info = skill_tool.parse_skill_folder(dirpath, raise_on_error=False)
            if not info or not info.name:
                continue
            if os.path.basename(dirpath) == skill_name or info.name == skill_name:
                matches.append(dirpath)
    if not matches:
        raise ValueError(f"skill {skill_name!r} was not found in the skill roots")
    unique = sorted(set(matches))
    if len(unique) > 1:
        raise ValueError(
            f"skill name {skill_name!r} matches multiple skills: {', '.join(unique)}"
        )
    return unique[0]


def read_skill_context(value: str) -> str:
    """Read the document named by a skill:// context source.

    Raises ValueError when the skill or the document cannot be resolved.
    """
    skill_tool = _import_skill_tool()
    skill_name, relative_path = parse_skill_source(value)
    folder = resolve_skill_folder(skill_name)
    return skill_tool.get_skill_file_content(folder, relative_path)