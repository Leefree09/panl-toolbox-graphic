"""Library scanner tests - path mirroring, filtering, edge cases."""

import os

import pytest

from panl_toolbox_graphic import library


# ----------------------------------------------------------------------
# Basic shape
# ----------------------------------------------------------------------


def test_scan_returns_empty_for_missing_input(tmp_path):
    out = library.scan_library(str(tmp_path / "missing"), str(tmp_path / "out"))
    assert out.entries == []
    assert out.skipped_unsupported == []
    assert out.count == 0


def test_scan_finds_top_level_comic(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "Hawkeye.cbz").write_bytes(b"")
    out = tmp_path / "out"
    result = library.scan_library(str(src), str(out))
    assert result.count == 1
    e = result.entries[0]
    assert e.input_path == str((src / "Hawkeye.cbz").resolve())
    assert e.relative_path == "Hawkeye.cbz"
    assert e.output_path.endswith("Hawkeye.panl")


def test_scan_preserves_nested_relative_path(tmp_path):
    src = tmp_path / "Comics"
    nested = src / "DC" / "Batman" / "Hush"
    nested.mkdir(parents=True)
    (nested / "Batman.cbz").write_bytes(b"")
    out_root = tmp_path / "PANL Library"
    result = library.scan_library(str(src), str(out_root))
    assert result.count == 1
    e = result.entries[0]
    expected_rel = os.path.join("DC", "Batman", "Hush", "Batman.cbz")
    assert e.relative_path == expected_rel
    expected_out = os.path.join(
        str(out_root), "DC", "Batman", "Hush", "Batman.panl"
    )
    assert os.path.normpath(e.output_path) == os.path.normpath(expected_out)


def test_scan_lists_unsupported_files_in_skipped(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "Hawkeye.cbz").write_bytes(b"")
    (src / "junk.txt").write_bytes(b"")
    (src / "cover.jpg").write_bytes(b"")
    result = library.scan_library(str(src), str(tmp_path / "out"))
    assert result.count == 1
    skipped_basenames = {os.path.basename(p) for p in result.skipped_unsupported}
    assert skipped_basenames == {"junk.txt", "cover.jpg"}


def test_scan_skips_dot_dirs(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / ".git").mkdir()
    (src / ".git" / "shouldnotappear.cbz").write_bytes(b"")
    (src / "Real.cbz").write_bytes(b"")
    result = library.scan_library(str(src), str(tmp_path / "out"))
    rel_set = {e.relative_path for e in result.entries}
    assert "Real.cbz" in rel_set
    assert all(".git" not in r for r in rel_set)


def test_scan_skips_files_when_output_is_inside_input(tmp_path):
    """If output_root sits inside input_root, the scanner should
    not pick up files from the output side - those would be
    previously-converted .panl files (or already-being-written
    artefacts)."""
    src = tmp_path / "in"
    src.mkdir()
    (src / "Real.cbz").write_bytes(b"")
    out = src / "PANL"
    out.mkdir()
    # Drop a fake "input" inside the output tree; it must NOT be
    # picked up by the scanner.
    (out / "Already.cbz").write_bytes(b"")
    result = library.scan_library(str(src), str(out))
    rel_set = {e.relative_path for e in result.entries}
    assert "Real.cbz" in rel_set
    assert not any("PANL" in r for r in rel_set)


def test_scan_does_not_overprune_when_input_is_inside_output(tmp_path):
    """Regression: when output_root is the *parent* of input_root
    (or input_root itself sits inside output_root), every directory
    we walk is technically inside the output tree - but that does
    NOT mean we should skip it. The scanner must only suppress the
    output tree when the output is inside the input."""
    out_root = tmp_path / "Library"
    out_root.mkdir()
    in_root = out_root / "Sources" / "Marvel"
    in_root.mkdir(parents=True)
    (in_root / "Hawkeye.cbz").write_bytes(b"")
    (in_root / "Daredevil.cbz").write_bytes(b"")
    nested = in_root / "Hush"
    nested.mkdir()
    (nested / "Batman.cbz").write_bytes(b"")

    result = library.scan_library(str(in_root), str(out_root))

    rel_set = {e.relative_path for e in result.entries}
    expected = {
        "Hawkeye.cbz",
        "Daredevil.cbz",
        os.path.join("Hush", "Batman.cbz"),
    }
    assert rel_set == expected
    # And output paths still mirror correctly under out_root.
    for e in result.entries:
        assert e.output_path.startswith(os.path.abspath(str(out_root)))


def test_scan_handles_input_equals_output(tmp_path):
    """Edge case: user picks the same folder for input and output.
    Outputs should land alongside inputs with .panl extension; the
    scanner should still discover the source files."""
    folder = tmp_path / "Comics"
    folder.mkdir()
    (folder / "Hawkeye.cbz").write_bytes(b"")
    result = library.scan_library(str(folder), str(folder))
    assert result.count == 1
    e = result.entries[0]
    assert e.relative_path == "Hawkeye.cbz"
    assert e.output_path.endswith("Hawkeye.panl")


def test_scan_recognises_all_supported_extensions(tmp_path):
    """Every extension the converter accepts should be picked up."""
    from panl_toolbox_graphic import backend
    src = tmp_path / "in"
    src.mkdir()
    expected = []
    for i, ext in enumerate(backend.SUPPORTED_INPUT_EXTENSIONS):
        name = f"sample{i}{ext}"
        (src / name).write_bytes(b"")
        expected.append(name)
    result = library.scan_library(str(src), str(tmp_path / "out"))
    found = {os.path.basename(e.input_path) for e in result.entries}
    assert found == set(expected)


def test_scan_returns_total_input_bytes(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "a.cbz").write_bytes(b"x" * 100)
    (src / "b.cbz").write_bytes(b"x" * 200)
    result = library.scan_library(str(src), str(tmp_path / "out"))
    assert result.total_input_bytes == 300


def test_scan_non_recursive_only_walks_top_level(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "top.cbz").write_bytes(b"")
    (src / "sub").mkdir()
    (src / "sub" / "nested.cbz").write_bytes(b"")
    result = library.scan_library(str(src), str(tmp_path / "out"), recursive=False)
    rel = {e.relative_path for e in result.entries}
    assert rel == {"top.cbz"}


# ----------------------------------------------------------------------
# Path helpers
# ----------------------------------------------------------------------


def test_output_path_for_mirrors_relative(tmp_path):
    out = library.output_path_for(
        os.path.join(str(tmp_path), "in", "DC", "Batman", "Hush", "Batman.cbz"),
        os.path.join(str(tmp_path), "in"),
        os.path.join(str(tmp_path), "out"),
    )
    expected = os.path.join(str(tmp_path), "out", "DC", "Batman", "Hush", "Batman.panl")
    assert os.path.normpath(out) == os.path.normpath(expected)


def test_relative_label_uses_forward_slashes(tmp_path):
    e = library.LibraryEntry(
        input_path=str(tmp_path / "in" / "a" / "b.cbz"),
        relative_path=os.path.join("a", "b.cbz"),
        output_path=str(tmp_path / "out" / "a" / "b.panl"),
    )
    assert library.relative_label(e) == "a/b.cbz"


def test_parent_dirs_for_dedupes(tmp_path):
    e1 = library.LibraryEntry(
        input_path="x", relative_path="r",
        output_path=str(tmp_path / "out" / "DC" / "a.panl"),
    )
    e2 = library.LibraryEntry(
        input_path="x", relative_path="r",
        output_path=str(tmp_path / "out" / "DC" / "b.panl"),
    )
    e3 = library.LibraryEntry(
        input_path="x", relative_path="r",
        output_path=str(tmp_path / "out" / "Marvel" / "c.panl"),
    )
    parents = library.parent_dirs_for([e1, e2, e3])
    assert len(parents) == 2  # DC and Marvel only


def test_ensure_parent_dirs_creates(tmp_path):
    out = tmp_path / "out"
    e = library.LibraryEntry(
        input_path="x", relative_path="r",
        output_path=str(out / "DC" / "Batman" / "Hush" / "x.panl"),
    )
    library.ensure_parent_dirs([e])
    assert (out / "DC" / "Batman" / "Hush").is_dir()
