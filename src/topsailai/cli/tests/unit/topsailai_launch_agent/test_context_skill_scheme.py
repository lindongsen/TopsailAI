#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for skill:// context sources in topsailai_launch_agent."""

import os
import sys
import tempfile
import unittest
from unittest import mock

# Ensure the CLI source is importable.
CLI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, CLI_DIR)

import context_skill_source
import topsailai_launch_agent as launcher


def _make_skill(root, folder_name, doc_relpath, content, skill_name=None):
    """Create a minimal skill folder with SKILL.md and one document."""
    folder = os.path.join(root, folder_name)
    os.makedirs(os.path.dirname(os.path.join(folder, doc_relpath)), exist_ok=True)
    name = skill_name or folder_name
    with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(f"---\nname: {name}\ndescription: test skill\n---\n# {name}\n")
    doc_path = os.path.join(folder, doc_relpath)
    with open(doc_path, "w", encoding="utf-8") as f:
        f.write(content)
    return folder


class TestParseSkillSource(unittest.TestCase):
    """Verify skill:// source parsing and rejection rules."""

    def test_parses_skill_name_and_path(self):
        name, path = context_skill_source.parse_skill_source(
            "skill://my-skill/references/doc.md"
        )
        self.assertEqual(name, "my-skill")
        self.assertEqual(path, "references/doc.md")

    def test_rejects_missing_skill_name(self):
        with self.assertRaises(ValueError):
            context_skill_source.parse_skill_source("skill://")

    def test_rejects_missing_document_path(self):
        with self.assertRaises(ValueError):
            context_skill_source.parse_skill_source("skill://my-skill")

    def test_rejects_absolute_document_path(self):
        with self.assertRaises(ValueError):
            context_skill_source.parse_skill_source(
                "skill://my-skill//etc/passwd"
            )

    def test_rejects_parent_traversal(self):
        with self.assertRaises(ValueError):
            context_skill_source.parse_skill_source(
                "skill://my-skill/../../etc/passwd"
            )


class TestNormalizeContextSource(unittest.TestCase):
    """Verify the launcher normalizes skill:// entries into skill sources."""

    def test_string_skill_source(self):
        source = launcher._normalize_context_source(
            "skill://my-skill/references/doc.md"
        )
        self.assertEqual(source.type, "skill")
        self.assertEqual(source.value, "skill://my-skill/references/doc.md")

    def test_dict_skill_source_with_scheme(self):
        source = launcher._normalize_context_source(
            {"type": "skill", "path": "skill://my-skill/references/doc.md"}
        )
        self.assertEqual(source.type, "skill")

    def test_dict_skill_source_without_scheme(self):
        source = launcher._normalize_context_source(
            {"type": "skill", "path": "my-skill/references/doc.md"}
        )
        self.assertEqual(source.type, "skill")
        self.assertEqual(source.value, "skill://my-skill/references/doc.md")

    def test_dict_skill_source_requires_path(self):
        with self.assertRaises(ValueError):
            launcher._normalize_context_source({"type": "skill"})

    def test_plain_string_stays_file(self):
        source = launcher._normalize_context_source("docs/readme.md")
        self.assertEqual(source.type, "file")


class TestReadSkillContext(unittest.TestCase):
    """Verify end-to-end reading of a skill:// context source."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self._original_roots = None

    def tearDown(self):
        self._tmp.cleanup()

    def _patch_roots(self):
        self._original_roots = mock.patch.object(
            context_skill_source,
            "_import_skill_tool",
            side_effect=lambda: _FakeSkillTool(self.root),
        )
        self._original_roots.start()
        self.addCleanup(self._original_roots.stop)

    def test_reads_document_from_skill(self):
        _make_skill(self.root, "demo-skill", "references/doc.md", "DOC-CONTENT")
        self._patch_roots()
        content = context_skill_source.read_skill_context(
            "skill://demo-skill/references/doc.md"
        )
        self.assertEqual(content, "DOC-CONTENT")

    def test_missing_skill_raises(self):
        self._patch_roots()
        with self.assertRaises(ValueError) as cm:
            context_skill_source.read_skill_context(
                "skill://no-such-skill/references/doc.md"
            )
        self.assertIn("not found", str(cm.exception))

    def test_missing_document_raises(self):
        _make_skill(self.root, "demo-skill", "references/doc.md", "X")
        self._patch_roots()
        with self.assertRaises(ValueError):
            context_skill_source.read_skill_context(
                "skill://demo-skill/references/missing.md"
            )

    def test_launcher_formats_skill_block(self):
        _make_skill(self.root, "demo-skill", "references/doc.md", "DOC-CONTENT")
        self._patch_roots()
        source = launcher._normalize_context_source(
            "skill://demo-skill/references/doc.md"
        )
        blocks = launcher._read_context_blocks([source], "/tmp")
        self.assertIn("> Skill: skill://demo-skill/references/doc.md > START", blocks)
        self.assertIn("DOC-CONTENT", blocks)

    def test_launcher_raises_on_bad_skill_source(self):
        self._patch_roots()
        source = launcher._normalize_context_source(
            "skill://no-such-skill/references/doc.md"
        )
        with self.assertRaises(ValueError):
            launcher._read_context_blocks([source], "/tmp")


class _FakeSkillTool:
    """Minimal stand-in for topsailai.skill_hub.skill_tool rooted at one dir."""

    def __init__(self, root):
        self._root = root

    def get_skill_search_roots(self):
        return [self._root]

    def get_skill_search_max_depth(self):
        return 5

    def parse_skill_folder(self, folder_path, raise_on_error=False):
        skill_md = os.path.join(folder_path, "SKILL.md")
        if not os.path.isfile(skill_md):
            return None
        name = ""
        with open(skill_md, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("name:"):
                    name = line.split(":", 1)[1].strip()
                    break
        return _FakeSkillInfo(name)

    def get_skill_file_content(self, folder_path, file_name):
        path = os.path.join(folder_path, file_name)
        if not os.path.isfile(path):
            raise ValueError(f"file not found: {file_name}")
        with open(path, "r", encoding="utf-8") as f:
            return f.read()


class _FakeSkillInfo:
    def __init__(self, name):
        self.name = name


if __name__ == "__main__":
    unittest.main()