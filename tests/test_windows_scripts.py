"""The Windows host scripts must run on Windows PowerShell 5.1 (Windows Server 2019).

PowerShell 5.1 reads a script without a UTF-8 byte order mark as Windows-1252. An emoji such as 🔴 then contains
the byte 0x94, which it reads as ” (a closing quote), so the string ends early and the whole script fails to parse.
That is what kept watchdog.ps1 from running on the server. CI also parses every script (check-powershell.ps1).
"""

from pathlib import Path

SCRIPTS = sorted((Path(__file__).resolve().parents[1] / "scripts").rglob("*.ps1"))


def test_there_are_scripts():
    assert any(p.name == "rollback.ps1" for p in SCRIPTS) and any(p.name == "restore-backup.ps1" for p in SCRIPTS)


def test_scripts_with_non_ascii_text_have_a_byte_order_mark():
    for path in SCRIPTS:
        data = path.read_bytes()
        if any(b > 127 for b in data):
            assert data.startswith(b"\xef\xbb\xbf"), f"{path.name}: save it as 'UTF-8 with BOM'"


def test_scripts_read_as_windows_1252_have_no_curly_quotes_by_accident():
    """Even with a BOM: no character PowerShell treats as a quote may sneak in through mis-encoding."""
    for path in SCRIPTS:
        data = path.read_bytes()
        if not data.startswith(b"\xef\xbb\xbf"):
            text = data.decode("cp1252", errors="replace")
            assert not any(q in text for q in "\u201c\u201d\u2018\u2019"), path.name
