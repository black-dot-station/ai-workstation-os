"""The desktop icons: how they find the running helper, and AI Explorer's folder listing."""

import os

from aitext import explorer, opener


def test_the_helper_leaves_its_thread_for_the_icons(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert opener.read_state() is None
    opener.write_state(1234)
    assert opener.read_state() == {"pid": os.getpid(), "thread": 1234}
    opener.clear_state()
    assert not opener.state_path().exists()
    # A newer helper's file is left alone.
    opener.state_path().write_text('{"pid": 1, "thread": 5}', encoding="utf-8")
    opener.clear_state()
    assert opener.read_state() == {"pid": 1, "thread": 5}
    opener.state_path().write_text("not json", encoding="utf-8")
    assert opener.read_state() is None


def test_explorer_lists_folders_first_and_skips_hidden_files(tmp_path):
    (tmp_path / "b.txt").write_text("x", encoding="utf-8")
    (tmp_path / "A.txt").write_text("xyz", encoding="utf-8")
    (tmp_path / "zfolder").mkdir()
    (tmp_path / ".hidden").write_text("", encoding="utf-8")
    if os.name == "nt":   # on Windows a file is hidden by its attribute, not by a leading dot
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(str(tmp_path / ".hidden"), 2)   # FILE_ATTRIBUTE_HIDDEN
    (tmp_path / "~$draft.docx").write_text("", encoding="utf-8")
    items = explorer.list_folder(tmp_path)
    assert [(p.name, is_dir) for p, is_dir, _m, _s in items] == [("zfolder", True), ("A.txt", False), ("b.txt", False)]
    assert items[1][3] == 3


def test_sizes_read_like_explorer():
    assert explorer.human_size(512) == "512 B"
    assert explorer.human_size(11_571) == "11.3 KB"
    assert explorer.human_size(5 * 1024 ** 3) == "5.0 GB"


def test_a_long_file_is_cut_for_the_model(tmp_path):
    path = tmp_path / "long.txt"
    path.write_text("あ" * (explorer.MAX_CHARS + 10), encoding="utf-8")
    text, cut = explorer.file_text(path)
    assert len(text) == explorer.MAX_CHARS and cut
    (tmp_path / "short.txt").write_text("見積もり 120,000円", encoding="utf-8")
    assert explorer.file_text(tmp_path / "short.txt") == ("見積もり 120,000円", False)
