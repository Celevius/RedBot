import pytest

from redbot.config import Config, MissingTokenError, find_env_file, parse_env, read_env_text


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_env_file_any_encoding(tmp_path, encoding):
    path = tmp_path / ".env"
    path.write_bytes("# comment\r\nDISCORD_TOKEN=abc.def\r\nDEV_GUILD_ID=\r\n".encode(encoding))
    values = parse_env(read_env_text(path))
    assert values["DISCORD_TOKEN"] == "abc.def"
    assert values["DEV_GUILD_ID"] == ""


def test_parse_env_strips_quotes_and_export():
    values = parse_env('export DISCORD_TOKEN="abc"\nOTHER = \'x y\'\nbroken line\n')
    assert values == {"DISCORD_TOKEN": "abc", "OTHER": "x y"}


def test_finds_notepad_env_txt(tmp_path):
    (tmp_path / ".env.txt").write_text("DISCORD_TOKEN=x")
    assert find_env_file(tmp_path).name == ".env.txt"


def test_missing_token_has_clear_message(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DISCORD_TOKEN", "")  # empty counts as unset; restored after the test
    (tmp_path / ".env").write_text("DISCORD_TOKEN=\n")
    with pytest.raises(MissingTokenError) as err:
        Config.from_env()
    assert "recreate" in str(err.value.code) and ".env" in str(err.value.code)


def test_token_from_utf16_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DISCORD_TOKEN", "")  # empty counts as unset; restored after the test
    (tmp_path / ".env").write_bytes("DISCORD_TOKEN=tok\n".encode("utf-16"))
    assert Config.from_env().token == "tok"
