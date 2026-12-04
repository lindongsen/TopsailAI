'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2025-10-18
  Purpose:
'''

# pylint: disable=C0209

import os
import traceback

from topsailai.context import ctx_safe
from topsailai.tools.tool_utils.parameter import (
    invalid_request,
    resolve_finite_int,
    resolve_int_flag,
    resolve_str_list,
    resolve_str_param,
)
from topsailai.utils import (
    text_tool,
    print_tool,
    env_tool,
    format_tool,
    json_tool,
    file_tool as _file_tool,
)

from topsailai.tools.file_tool_utils import (
    file_read_line,
    file_diff,
    file_line_model,
    file_write_line,
    file_write_code_block,
    file_stat,
)

# lower of letter
WHITE_LIST_NO_TRUNCATE_EXT = [
    # flags
    "done", "whole",
    # settings
    "md", "manifest", "conf", "yaml", "yml", "config", "cfg", "rc", "cnf", "xml", "pem", "json",
    "jsonc", "json5", "tpl", "toml", "ini", "inf", "reg", "properties", "env",
    # devlang
    "py", "pyi", "pyw",
    "go",
    "c", "cpp", "cc", "cxx", "h", "hpp", "hxx",
    "sh", "bash", "zsh", "fish", "cmd", "bat", "ps1",
    "ts", "tsx", "cts", "mts", "js", "jsx", "cjs", "mjs",
    "java",
    "cs",
    "rb",
    "php",
    "swift",
    "kt", "kts",
    "rs",
    "scala", "sc",
    "r",
    "pl", "pm",
    "lua",
    "dart",
    "ex", "exs",
    "hs",
    "clj", "cljs",
    "erl", "hrl",
    "m", "mm",
    "groovy",
    "jl",
    "f", "f90", "f95", "f03",
    "asm", "s",
    "vb",
    "fs", "fsx",
    "d",
    "nim",
    "cr",
    "ml", "mli",
    "re", "rei",
    "purs",
    "elm",
    "coffee",
    "lisp", "lsp", "cl",
    "prolog", "plg",
    "sql",
    # web / markup
    "html", "htm", "xhtml",
    "css", "scss", "sass", "less",
    "vue", "svelte",
    "graphql", "gql",
    # data / schema
    "proto", "thrift", "avsc",
    "xsd", "xsl", "xslt", "wsdl", "dtd",
    # build / infra
    "mk", "makefile",
    "gradle", "pom", "sbt", "lein",
    "cabal", "stack",
    "cmake", "cmakelists",
    "bazel", "bzl", "buck", "pants", "ninja", "meson",
    "tf", "tfvars", "hcl", "nomad",
    # docs
    "rst", "adoc", "asciidoc", "mdx", "mkd", "markdown", "org", "textile", "wiki",
    "tex", "latex", "ltx", "bib",
    "pod", "man", "mdoc", "texinfo",
    "groff", "roff", "nroff", "troff",
] + (
        env_tool.EnvReaderInstance.get_list_str(
            "TOPSAILAI_FILE_WHITE_LIST_NO_TRUNCATE_EXT",
            to_lower=True,
        ) or []
    )

# all of file extentions is white
if '*' in WHITE_LIST_NO_TRUNCATE_EXT:
    WHITE_LIST_NO_TRUNCATE_EXT = ['*']

# all of files need truncate
if '!*' in WHITE_LIST_NO_TRUNCATE_EXT:
    WHITE_LIST_NO_TRUNCATE_EXT = []

def is_need_truncate(file_ext:str) -> bool:
    if not WHITE_LIST_NO_TRUNCATE_EXT:
        return True

    if '*' in WHITE_LIST_NO_TRUNCATE_EXT:
        return False
    if file_ext.lower() in WHITE_LIST_NO_TRUNCATE_EXT:
        return False

    return True


def write_file(file_path:str, content:str, seek:int=0, to_insert:int=0):
    """Write content to a file with flexible positioning options.

    This function allows writing content to a file with various positioning modes:
    - Standard overwrite mode (to_insert=0)
    - Insert mode (to_insert=1) where content is inserted at the specified position
    - Support for positive and negative seek positions

    Args:
        file_path (str): The path to the file to write to
        content (str): The content to write to the file
        seek (int, optional): bytes, Position to start writing from. Defaults to 0.
            - Positive values: seek from start of file, position=min(seek, len(existing_content))
            - Negative values: seek from end of file
            - 0: start of file
            if file no exists, `seek` still is 0, just write content at position 0.
        to_insert (int, optional): If 1, insert content at seek position without
                                  overwriting existing content. If 0, overwrite
                                  content starting at seek position. Defaults to 0.

    Returns:
        str: error message on failure

    Raises:
        This function catches all exceptions and returns them as strings rather than raising

    Examples:
        # Overwrite entire file
        write_file("test.txt", "new content")

        # Append to end of file
        write_file("test.txt", "appended", seek=-1, to_insert=1)

        # Insert at position 10
        write_file("test.txt", "inserted", seek=10, to_insert=1)

        # Overwrite from position 5
        write_file("test.txt", "overwrite", seek=5, to_insert=0)
    """
    seek, error = resolve_finite_int(seek, "seek")
    if error:
        return error
    to_insert, error = resolve_int_flag(to_insert, "to_insert")
    if error:
        return error
    try:
        if to_insert:
            # Insert mode: read existing content, insert at position, then write back
            if os.path.exists(file_path):

                if seek == -1:
                    return append_file(file_path, content)

                with open(file_path, "r") as fd:
                    existing_content = fd.read()

                # Handle negative seek (from end)
                if seek < 0:
                    position = max(0, len(existing_content) + seek + 1)  # +1 to append after last character
                else:
                    position = min(seek, len(existing_content))

                # Insert the content
                new_content = existing_content[:position] + content + existing_content[position:]

                _file_tool.write_text(file_path, new_content)
            else:
                # File doesn't exist, create with content
                _file_tool.write_text(file_path, content)
        else:
            # Overwrite mode: simple approach - just write the content
            # For complex positioning, we'll handle it differently
            if seek == 0:
                # Simple overwrite from beginning
                _file_tool.write_text(file_path, content)
            else:
                # For non-zero seek, we need to handle positioning
                if os.path.exists(file_path):
                    with open(file_path, "r") as fd:
                        existing_content = fd.read()

                    # Handle negative seek (from end)
                    if seek < 0:
                        position = max(0, len(existing_content) + seek)  # For overwrite mode, no +1 adjustment
                    else:
                        position = min(seek, len(existing_content))

                    # Replace content starting at position
                    if position + len(content) <= len(existing_content):
                        new_content = existing_content[:position] + content + existing_content[position + len(content):]
                    else:
                        # Extend the file with the new content
                        new_content = existing_content[:position] + content

                    _file_tool.write_text(file_path, new_content)
                else:
                    # For overwrite mode on non-existent file, just write content at position 0
                    _file_tool.write_text(file_path, content)
    except Exception as e:
        return str(e)
    return "OK"

def write_file_simple(file_path:str, content:str):
    """Write content to a file.

    Rule: When repeatedly writing a large file keeps failing, do not keep retrying the entire file at once. Instead, split the content into smaller chunks and write them incrementally, one portion at a time, until the full file is written successfully.

    Args:
        file_path (str):
        content (str): text

    Returns:
        str: error message on failure
    """
    return write_file(file_path=file_path, content=content)

def _do_step_read_bytes(fd, size:int):
    """ read in a certain block size order.

    return bytes.
    """
    offset = 1024

    if size > 0 and size <= offset:
        return fd.read(size)

    content = b""
    count = 0
    while True:
        _data = fd.read(offset)
        if not _data:
            break
        content += _data
        count += offset

        if size > 0:
            if count >= size:
                break
            remaining_size = size - count
            if remaining_size <= offset:
                content += fd.read(remaining_size)
                return content

        if ctx_safe.is_need_truncate(count):
            break
    if size > 0:
        return content[:size]
    return content

# Arg 'files' for compatibility on LLM mistake
def read_file(file_path:str="", seek:int=0, size:int=-1, files=None):
    """ read a file and output file content.

    Args:
        file_path: string, the file path;
        seek: int, bytes, read from this offset, default is 0;
        size: int, bytes, -1 for all, default is -1;

    Return:
        file content or error message

    Attention:
    - When it is explicitly required to read the complete file, these parameters are not needed: seek, size.
    - When the file extension is not in white list, the file reading process may be (force to truncate).
      - white list: {WHITE_LIST_NO_TRUNCATE_EXT}
    """
    seek, error = resolve_finite_int(seek, "seek")
    if error:
        return error
    size, error = resolve_finite_int(size, "size")
    if error:
        return error

    # Arg 'files' is not documented on purpose: it exists only to absorb an LLM
    # mistake where the model passes `files=[...]` to read_file instead of calling
    # read_files. When file_path is empty and seek/size keep their defaults, forward
    # the call so the mistake still produces the intended result.
    if not file_path and files and seek == 0 and size == -1:
        return read_files(files)

    assert file_path, "missing file_path"

    file_path_lower = file_path.lower()
    file_ext = file_path_lower.rsplit('.', 1)[-1]

    with open(file_path, "rb") as fd:
        if seek < 0:
            fd.seek(seek, 2)
        else:
            fd.seek(seek)

        if is_need_truncate(file_ext):
            content = _do_step_read_bytes(fd, size)
            content = ctx_safe.truncate_message(content)
        else:
            content = fd.read(size)
        content = text_tool.safe_decode(content)

        # context limit
        if is_need_truncate(file_ext):
            content = ctx_safe.truncate_message(content)

        return content

# finish doc
read_file.__doc__ = read_file.__doc__.format(
    WHITE_LIST_NO_TRUNCATE_EXT=WHITE_LIST_NO_TRUNCATE_EXT,
)


def append_file(file_path: str, content: str) -> bool:
    """ append content to file.

    Args:
        file_path: string, the file path;
        content: string

    Return (bool): True for ok
    """
    return _file_tool.append_data(file_path, content)

def exists_file(file_path:str):
    """ check the file or folder if exists.

    Args:
        file_path: string, one file or one folder.

    Return: bool, True for existing.
    """
    return os.path.exists(file_path)

def check_files_existing(**files):
    """ check multiple files or folders if exist.

    Args:
        **files: keyword arguments, each key is a name (string), value is the file or folder path (string) to check existence.

    Return:
        dict of str to bool, where keys are the provided names, values are True if the path exists, False otherwise.

    Example:
        check_files_existing(
            file1="path1",
            file2="path2",
            ...
        )
    """
    results = {}
    for fname, fpath in files.items():
        results[fname] = os.path.exists(fpath)
    return results

def mkdirs(dirs):
    """make folders.

    Args:
        dirs: list, multiple folders.

    Returns:
        raise an Error if error, else return true.
    """
    dirs, error = resolve_str_list(dirs, "dirs")
    if error:
        return error
    for d in dirs:
        if not isinstance(d, str) or not os.path.isabs(d):
            return invalid_request("dirs", dirs, f"require absolute path: {d!r}")
        os.makedirs(d, exist_ok=True)
    return True


def _insert_data_to_file(file_path: str, data: str, line_num: int, before_or_after: str = "after"):
    """
    Insert data(ends with newline) to file before/after line number.

    Args:
        file_path (str): Path to the file to modify
        data (str): Data to insert
        line_num (int): Line number to insert before/after (1-based)
        before_or_after (str, optional): Whether to insert "before" or "after" the line. Defaults to "after".

    Returns:
        str: file content on success, error message on failure
    """
    # Validate before_or_after parameter
    if before_or_after not in ("before", "after"):
        raise ValueError(f"before_or_after must be 'before' or 'after', got '{before_or_after}'")

    # Read with the shared line model so the endings reach us intact and the
    # inserted text can follow the file's own convention.
    original_content = file_line_model.read_text(file_path)
    lines = file_line_model.split_lines(original_content)

    # A bare "\n" would introduce one LF line into a CRLF file, so the file ends
    # up with mixed endings and every later diff shows more changes than the edit.
    ending = file_line_model.dominant_line_ending(original_content)

    # Ensure data ends with the file's line ending if it does not already end
    # with one. Checking only "\n" would append a second ending to data that
    # already ends with "\r\n" or "\r".
    if data and not file_line_model.line_ending_of(data):
        data += ending

    line_num = int(line_num)

    # Calculate insertion index (0-based)
    # line_num is 1-based, so subtract 1 to get 0-based index
    insert_index = line_num - 1

    # Adjust index based on before/after
    if before_or_after == "after":
        insert_index += 1

    # Handle edge cases for insertion index
    # Clamp to valid range [0, len(lines)]
    insert_index = max(0, min(insert_index, len(lines)))

    # The line before the insertion point must end with a line ending, otherwise
    # the inserted text is glued onto it: inserting after an unterminated last
    # line "b" produced "bNEW" instead of "b" followed by "NEW".
    if insert_index > 0:
        previous = lines[insert_index - 1]
        if not file_line_model.line_ending_of(previous):
            lines[insert_index - 1] = previous + ending

    # Insert the data
    lines.insert(insert_index, data)

    # Write back to file without translating line endings
    new_content = "".join(lines)
    file_line_model.write_text(file_path, new_content)

    return new_content

def insert_content_to_file(file_path: str, content: str, line_num: int, before_or_after: str = "after"):
    """
    Insert content(ends with newline) to file before/after line number.

    Args:
        file_path (str): Path to the file to modify
        content (str): Text to insert. MUST be a non-empty string; a non-string
                       value is rejected with ``invalid_request`` and the file is
                       left untouched. Pass ``"\\n"`` to insert a blank line,
                       because an empty string is rejected rather than treated as
                       a no-op: it produced no diff for the model to confirm, and
                       it still terminated an unterminated previous line, so the
                       file changed while nothing was inserted.
        line_num (int): Line number to insert before/after (1-based)
        before_or_after (str, optional): Whether to insert "before" or "after" the line. Defaults to "after".

    Returns:
        str: diff content on success, or an ``invalid_request`` dict when a
        parameter is rejected.
    """
    file_path, error = resolve_str_param(file_path, "file_path")
    if error:
        return error
    # ``content`` is required and must be a non-empty string. A falsy non-string
    # such as ``None``, ``0`` or ``[]`` would otherwise reach ``"".join()`` and
    # raise ``TypeError``, which the model receives as a Python internal message.
    if not isinstance(content, str):
        return invalid_request("content", content, "must be a string")
    if not content:
        return invalid_request(
            "content",
            content,
            "must not be empty; pass '\\n' to insert a blank line",
        )
    line_num, error = resolve_finite_int(line_num, "line_num")
    if error:
        return error
    with _file_tool.ctxm_temp_file("") as (tmp_file, fp):
        # Read through the shared line model so the mirror keeps the original
        # endings. The default newline=None would translate them, and the diff
        # baseline would then disagree with the file on every CRLF line.
        raw_content = file_line_model.read_text(file_path)

        if raw_content:
            fp.write(raw_content)
            fp.flush()

        _insert_data_to_file(file_path=file_path, data=content, line_num=line_num, before_or_after=before_or_after)

        # The temp file mirrors the pre-edit state, so it is legitimately empty when
        # the target file was empty. Diffing against it still yields the inserted
        # lines; returning "" here would hide a successful edit from the LLM.
        diff_content = file_diff.compare_files_strived(tmp_file, file_path)
        return diff_content


def list_dir(folder_path:str) -> list[str]:
    """list folder

    Args:
        folder_path (str):

    Returns:
        list[str]:
    """
    return os.listdir(folder_path)

def read_files(files:list[str]) -> dict:
    """
    Read multiple files.
    When reviewing, you should read multiple-files each to improve efficiency.

    Args:
        files (list[str]): some files

    Returns:
        dict: key is file_path, value is file_content
    """
    files, error = resolve_str_list(files, "files")
    if error:
        return error
    result = {}
    for file_path in files:
        result[file_path] = read_file(file_path)
    return result

def list_dirs(dirs:list[str]) -> dict:
    """
    List multiple folders.

    Args:
        dirs (list[str]): some folders

    Returns:
        dict: key is folder_path, value is files
    """
    dirs, error = resolve_str_list(dirs, "dirs")
    if error:
        return error
    result = {}
    for dir_path in dirs:
        result[dir_path] = list_dir(dir_path)
    return result

TOOLS = dict(
    read_file=read_file,
    write_file=write_file_simple,
    append_file=append_file,
    check_files_existing=check_files_existing,
    mkdirs=mkdirs,
    overwrite_lines_in_file=file_write_code_block.overwrite_code_block,
    insert_content_to_file=insert_content_to_file,
    list_dirs=list_dirs,
    read_files=read_files,
)
TOOLS.update(file_read_line.TOOLS)
TOOLS.update(file_stat.TOOLS)

# Just a example
# TOOLS_INFO = dict(
#     check_files_existing={
#         "type": "function",
#         "function": {
#             "name": "",
#             "description": check_files_existing.__doc__,
#             "parameters": {
#                 "type": "object",
#             }
#         }
#     },
# )

FILE_RO_TOOLS = dict(
    read_file=read_file,
    check_files_existing=check_files_existing,
    list_dirs=list_dirs,
    read_files=read_files,
)
FILE_RO_TOOLS.update(file_read_line.TOOLS)
FILE_RO_TOOLS.update(file_stat.TOOLS)

PROMPT = """
# About file_tool

## Mandatory Tool Mapping
- Read-Multiple-Files -> read_files
- Read-One-Code-File -> read_file_lines or read_file_around_line or read_file_with_context

## Requirements for `overwrite_lines_in_file`
You MUST confirm the line number using either `read_file_lines` or `read_file_around_line` or `read_file_with_context`.

## Line-range `end_num` Differs Between Read and Write
`end_num` is interpreted per tool, because reading extra lines is harmless while
deleting the file tail is destructive. The exact accepted values are documented in
each function's docstring; read them before calling. In short: omitting `end_num`
reads to the end of the file but replaces only one line, and `0` never means "to
the end of the file" for a write.
"""
