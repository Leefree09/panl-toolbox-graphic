"""Library scanner + input/output path mirroring.

Given an input root and an output root, walks the input tree and
emits one ``LibraryEntry`` per discovered comic file. The relative
path under the input root is preserved exactly under the output
root, with the file's extension swapped to ``.panl``.

Example:
    input_root  = C:/Comics
    output_root = D:/PANL Library
    discovered  = C:/Comics/DC/Batman/Hush/Batman.cbz
    -> LibraryEntry(
           input_path    = C:/Comics/DC/Batman/Hush/Batman.cbz,
           relative_path = DC/Batman/Hush/Batman.cbz,
           output_path   = D:/PANL Library/DC/Batman/Hush/Batman.panl,
       )

The scanner is intentionally read-only and never returns paths
where output would land on top of input (defensive against weird
configurations like ``input_root == output_root``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional

from . import backend


# Folders whose contents are never comics. Skipped during walk so
# we don't waste time descending into them on libraries that mix
# comics with general clutter.
_SKIP_DIRS = {
    ".git", ".svn", ".hg",
    "__pycache__",
    ".thumbnails", ".cache",
    "$RECYCLE.BIN", "System Volume Information",
}


@dataclass
class LibraryEntry:
    """One comic file discovered in the input tree."""

    input_path: str       # absolute
    relative_path: str    # relative to input_root, OS-native separators
    output_path: str      # absolute, mirrored under output_root with .panl


@dataclass
class ScanResult:
    """Summary of a library scan."""

    entries: List[LibraryEntry]
    skipped_unsupported: List[str]  # absolute paths
    skipped_inside_output: List[str]  # absolute paths
    input_root: str
    output_root: str

    @property
    def count(self) -> int:
        return len(self.entries)

    @property
    def total_input_bytes(self) -> int:
        total = 0
        for e in self.entries:
            try:
                total += os.path.getsize(e.input_path)
            except OSError:
                pass
        return total


def scan_library(
    input_root: str,
    output_root: str,
    *,
    recursive: bool = True,
) -> ScanResult:
    """Discover comic files under ``input_root`` and produce
    mirrored output paths under ``output_root``.

    Files whose extension isn't recognised by the converter are
    listed in ``skipped_unsupported``. Files that would land inside
    the output root (because ``output_root`` is a child of
    ``input_root``) are listed in ``skipped_inside_output`` and
    refused, so a misconfigured run can't trample its own output.
    """
    in_abs = os.path.abspath(input_root)
    out_abs = os.path.abspath(output_root)

    entries: List[LibraryEntry] = []
    skipped_unsupported: List[str] = []
    skipped_inside_output: List[str] = []

    if not os.path.isdir(in_abs):
        return ScanResult(
            entries=[],
            skipped_unsupported=[],
            skipped_inside_output=[],
            input_root=in_abs,
            output_root=out_abs,
        )

    # Self-ingestion guard: only meaningful when the output tree
    # actually sits inside the input tree. The previous version of
    # this check pruned any directory whose path was inside the
    # output tree, which over-prunes when the input tree is
    # *inside* the output tree (e.g. input C:/Comics/Marvel,
    # output C:/Comics): every directory we walked was technically
    # inside the output, so the scanner returned zero files.
    output_inside_input = False
    if in_abs and out_abs and in_abs != out_abs:
        try:
            output_inside_input = (
                os.path.commonpath([in_abs, out_abs]) == in_abs
            )
        except ValueError:
            # Different drives on Windows - they can't share a
            # parent, so output is definitely not inside input.
            output_inside_input = False

    walker = (
        os.walk(in_abs)
        if recursive
        else [(in_abs, [], _list_files(in_abs))]
    )

    for dirpath, dirnames, filenames in walker:
        # Prune skip-dirs in place so os.walk doesn't descend.
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]

        abs_dir = os.path.abspath(dirpath)

        # Only prune output-tree directories when self-ingestion is
        # actually possible (output sits inside input). Without this
        # guard, scanning a folder whose parent the user picked as
        # their output would skip every file.
        if output_inside_input:
            try:
                if os.path.commonpath([abs_dir, out_abs]) == out_abs:
                    dirnames[:] = []
                    continue
            except ValueError:
                pass

        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            if not os.path.isfile(full):
                continue
            if not backend.supports_extension(fn):
                skipped_unsupported.append(os.path.abspath(full))
                continue
            rel = os.path.relpath(full, in_abs)
            base, _ = os.path.splitext(rel)
            out = os.path.join(out_abs, base + ".panl")

            if os.path.abspath(out) == os.path.abspath(full):
                # Same path - never overwrite source.
                skipped_inside_output.append(os.path.abspath(full))
                continue

            entries.append(LibraryEntry(
                input_path=os.path.abspath(full),
                relative_path=rel,
                output_path=os.path.abspath(out),
            ))

    return ScanResult(
        entries=entries,
        skipped_unsupported=skipped_unsupported,
        skipped_inside_output=skipped_inside_output,
        input_root=in_abs,
        output_root=out_abs,
    )


def _list_files(directory: str) -> List[str]:
    try:
        return [
            n for n in os.listdir(directory)
            if os.path.isfile(os.path.join(directory, n))
        ]
    except OSError:
        return []


def output_path_for(input_path: str, input_root: str, output_root: str) -> str:
    """Standalone helper: compute the mirrored output path for a
    single file. Useful when adding a single library entry to an
    already-running batch."""
    rel = os.path.relpath(os.path.abspath(input_path), os.path.abspath(input_root))
    base, _ = os.path.splitext(rel)
    return os.path.abspath(os.path.join(os.path.abspath(output_root), base + ".panl"))


def relative_label(entry: LibraryEntry) -> str:
    """Display string for the queue's File column."""
    return entry.relative_path.replace(os.sep, "/")


def output_already_exists(entry: LibraryEntry) -> bool:
    return os.path.exists(entry.output_path)


def parent_dirs_for(entries: List[LibraryEntry]) -> List[str]:
    """Output-side parent directories that need to exist before
    convert begins. Returned sorted, deduped, deepest first
    (so mkdir -p can run safely)."""
    dirs = sorted(
        {os.path.dirname(e.output_path) for e in entries},
        key=lambda p: -p.count(os.sep),
    )
    return dirs


def ensure_parent_dirs(entries: List[LibraryEntry]) -> None:
    """Create every output-side parent directory needed for the
    given entries. Idempotent."""
    for parent in parent_dirs_for(entries):
        if parent:
            os.makedirs(parent, exist_ok=True)


def supported_extensions_help() -> str:
    """Human-readable summary used by the batch dialog footer."""
    exts = ", ".join(sorted(set(backend.SUPPORTED_INPUT_EXTENSIONS)))
    return f"Recognised inputs: {exts}"
