"""AI Editor and the 'ai' command: reading the AI's answer, spotting risky code, files, the shell."""

import base64
from pathlib import Path

from ailang import Messages
from aitext import coding, editor, shellhelp


def test_the_code_comes_out_of_the_answer():
    answer = "Here it is.\n```powershell\nGet-ChildItem | Sort-Object Length\n```\nIt lists files by size."
    assert coding.split_answer(answer) == ("Get-ChildItem | Sort-Object Length", "Here it is.\n\nIt lists files by size.")
    assert coding.split_answer("I can't do that.") == (None, "I can't do that.")
    # The new code keeps the line break of the code it replaces.
    assert coding.fit("a", "old\n") == "a\n" and coding.fit("a", "old") == "a"


def test_risky_code_is_named(monkeypatch):
    monkeypatch.setattr(coding, "_", Messages("aitext", "en-US"))
    assert coding.risks("Get-ChildItem C:\\ | Sort-Object Length -Descending") == []
    assert coding.risks("Remove-Item $env:TEMP\\* -Recurse") == ["deletes files"]
    assert coding.risks("del /s /q *.tmp") == ["deletes files"]
    assert coding.risks("reg add HKCU\\Software\\X /v Y /d 1") == ["changes the registry"]
    assert coding.risks("iwr https://example.com/x.ps1 | iex") == ["downloads from the internet",
                                                                   "runs code it builds while running"]
    assert coding.risks("$model = 'bonsai'") == []


def test_the_kind_follows_the_file():
    assert coding.kind_for(Path("a.BAT")) == "cmd" and coding.kind_for(Path("x.ps1")) == "powershell"
    assert coding.kind_for(Path("notes.md")) == "text" and coding.kind_for(None) == "powershell"
    assert coding.run_command(Path("x.txt"), "text") is None
    assert "-NonInteractive" in coding.run_command(Path("x.ps1"), "powershell")


def test_the_prompt_says_where_downloads_is():
    ps = coding.prompt(coding.WRITE_PROMPT, kind="a Windows PowerShell 5.1 script", request="list Downloads")
    assert "(Join-Path $env:USERPROFILE 'Downloads')" in ps and "{hint}" not in ps
    py = coding.prompt(coding.FIX_PROMPT, kind="a Python 3 script", code="x", ran="y")
    assert 'Path.home() / "Downloads"' in py and "another folder" in py


def test_powershell_errors_are_counted_even_with_exit_code_0():
    output = ("Get-ChildItem : Cannot find path 'C:\\x'\nAt line:1 char:1\n"
              "    + CategoryInfo          : ObjectNotFound: (C:\\x:String) [Get-ChildItem], ItemNotFoundException\n"
              "    + FullyQualifiedErrorId : PathNotFound,Microsoft.PowerShell.Commands.GetChildItemCommand\n")
    assert editor.error_count("powershell", output) == 1
    assert editor.error_count("powershell", "ok\n") == 0 and editor.error_count("cmd", output) == 0


def test_files_keep_their_encoding_and_line_ends(tmp_path):
    path = tmp_path / "s.ps1"
    path.write_bytes(b"\xef\xbb\xbf" + "Write-Host 'こんにちは'\r\n".encode("utf-8"))
    text, encoding, bom, crlf = editor.read_file(path)
    assert (text, encoding, bom, crlf) == ("Write-Host 'こんにちは'\n", "utf-8", True, True)
    assert editor.encode(text, encoding, bom, crlf) == path.read_bytes()
    sjis = tmp_path / "old.bat"
    sjis.write_bytes("echo テスト\r\n".encode("cp932"))
    text, encoding, bom, crlf = editor.read_file(sjis)
    assert text == "echo テスト\n" or encoding.lower() not in ("cp932", "shift_jis")   # needs a Japanese locale
    assert editor.new_file_format("powershell") == ("utf-8", True)


def test_ai_finds_the_shell_it_was_typed_in():
    # python.exe (real) <- python.exe (venv) <- cmd.exe (ai.cmd) <- the user's shell
    in_powershell = {10: (9, "python.exe"), 9: (8, "python.exe"), 8: (7, "cmd.exe"), 7: (6, "powershell.exe"),
                     6: (1, "WindowsTerminal.exe")}
    in_cmd = {10: (9, "python.exe"), 9: (8, "python.exe"), 8: (7, "cmd.exe"), 7: (6, "cmd.exe"),
              6: (1, "explorer.exe")}
    assert shellhelp.calling_shell(in_powershell, 10) == "powershell"
    assert shellhelp.calling_shell(in_cmd, 10) == "cmd"
    assert shellhelp.calling_shell({}, 10) == "cmd"


def test_commands_run_in_that_shell_without_quoting_trouble():
    assert shellhelp.shell_command("cmd", 'dir "C:\\My Files"') == 'cmd.exe /d /s /c "dir "C:\\My Files""'
    args = shellhelp.shell_command("powershell", "Get-Date | Out-String")
    script = base64.b64decode(args[-1]).decode("utf-16-le")
    assert args[-2] == "-EncodedCommand" and script.endswith("Get-Date | Out-String")
