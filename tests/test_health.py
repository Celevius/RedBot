import json
import time
from unittest.mock import AsyncMock, MagicMock

import discord

from redbot import health as health_mod
from redbot.board import BoardManager
from redbot.health import Health, check, default_health_file, evaluate


class FakeClient:
    def __init__(self, ready=True, latency=0.05):
        self._ready, self.latency, self.http_session = ready, latency, None

    def is_ready(self):
        return self._ready

    def is_closed(self):
        return False

    def get_guild(self, gid):
        g = MagicMock()
        g.name = "Redemption"
        return g


def make_health(tmp_path, client=None, **kw):
    return Health(client or FakeClient(), version="9.9.9", refresh_seconds=60,
                  health_file=str(tmp_path / "redbot-health.json"), **kw)


def test_default_health_file_sits_next_to_database(tmp_path):
    assert default_health_file(str(tmp_path / "redbot.sqlite3")) == str(tmp_path / "redbot-health.json")
    assert default_health_file(":memory:") is None


async def test_tick_writes_heartbeat_and_check_passes(tmp_path):
    h = make_health(tmp_path)
    await h.tick(None)
    data = json.loads((tmp_path / "redbot-health.json").read_text())
    assert data["version"] == "9.9.9" and data["connected"] is True
    assert check(str(tmp_path / "redbot-health.json")) == (True, "ok, version 9.9.9")


def test_check_fails_without_file_stale_or_disconnected(tmp_path):
    assert check(str(tmp_path / "missing.json"))[0] is False
    now = time.time()
    assert evaluate({"updated_at": now - 1000, "max_age": 300, "last_connected_at": now})[0] is False
    healthy, reason = evaluate({"updated_at": now, "max_age": 300, "last_connected_at": now - 600})
    assert not healthy and "not connected" in reason
    assert evaluate({"updated_at": now, "max_age": 300, "last_connected_at": None})[0] is False


async def test_never_connected_is_unhealthy(tmp_path):
    h = make_health(tmp_path, FakeClient(ready=False))
    await h.tick(None)
    assert check(str(tmp_path / "redbot-health.json"))[0] is False


async def test_repeated_errors_alert_once_and_recovery_is_reported(tmp_path):
    h = make_health(tmp_path, alert_webhook_url="https://discord.com/api/webhooks/1/x", alert_mention="<@42>")
    h.alert = AsyncMock()
    for _ in range(health_mod.FAILURES_BEFORE_ALERT - 1):
        h.board_problem(1, "refreshing the board fails: boom")
        await h.tick(None)
    h.alert.assert_not_awaited()
    h.board_problem(1, "refreshing the board fails: boom")
    await h.tick(None)
    await h.tick(None)
    h.alert.assert_awaited_once()
    assert "boom" in h.alert.await_args.args[0] and h.alert.await_args.kwargs == {"mention": True}
    # Repeated errors also make the bot unhealthy for Docker.
    healthy, reason = check(str(tmp_path / "redbot-health.json"))
    assert not healthy and "boom" in reason

    await h.resolved(1, h.board_ok(1))
    assert "refreshing again" in h.alert.await_args.args[0]
    assert h.problems == {}


async def test_missing_board_channel_alerts_right_away_but_stays_healthy(tmp_path):
    h = make_health(tmp_path)
    h.alert = AsyncMock()
    h.board_problem(1, "no board channel", immediate=True)
    await h.tick(None)
    h.alert.assert_awaited_once()
    assert check(str(tmp_path / "redbot-health.json"))[0] is True


async def test_alert_mentions_and_posts_to_webhook(tmp_path, monkeypatch):
    client = FakeClient()
    client.http_session = object()
    h = make_health(tmp_path, client, alert_webhook_url="https://discord.com/api/webhooks/1/x",
                    alert_mention="<@42>")
    webhook = MagicMock(send=AsyncMock())
    monkeypatch.setattr(discord.Webhook, "from_url", MagicMock(return_value=webhook))
    await h.alert("board broken", mention=True)
    text = webhook.send.await_args.args[0]
    assert text.startswith("[RedBot 9.9.9] <@42> board broken")


async def test_board_loop_retries_failed_servers_and_reports(tmp_path):
    db = MagicMock(expire_sessions=AsyncMock(return_value=[]), board_guilds=AsyncMock(return_value=[]))
    h = make_health(tmp_path)
    h.alert = AsyncMock()
    board = BoardManager(FakeClient(), db, 60, h)
    board._sync = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=500, reason="x"), "down"))
    board.mark_dirty(1)
    for _ in range(health_mod.FAILURES_BEFORE_ALERT):
        await board.run_once()
        assert board._dirty == {1}  # tried again next round
    h.alert.assert_awaited_once()

    board._sync = AsyncMock(return_value="ok")
    await board.run_once()
    assert board._dirty == set() and h.problems == {}
    assert "refreshing again" in h.alert.await_args.args[0]


async def test_heartbeat_url_called_only_when_healthy(tmp_path):
    h = make_health(tmp_path, heartbeat_url="https://hc-ping.com/abc")
    resp = MagicMock(raise_for_status=MagicMock())
    ctx = MagicMock(__aenter__=AsyncMock(return_value=resp), __aexit__=AsyncMock(return_value=False))
    http = MagicMock(get=MagicMock(return_value=ctx))
    await h.tick(http)
    http.get.assert_called_once()
    await h.tick(http)  # not again within a minute
    http.get.assert_called_once()

    sick = make_health(tmp_path, FakeClient(ready=False), heartbeat_url="https://hc-ping.com/abc")
    http.get.reset_mock()
    await sick.tick(http)
    http.get.assert_not_called()


def test_heartbeat_of_another_version_is_not_healthy(tmp_path):
    """Dominik's deploy of 0.22.0 said "healthy (ok, version 0.20.4)" within seconds: the check read the heartbeat
    the previous container had left in the data volume."""
    import json as _json

    from redbot.health import check

    now = time.time()
    path = tmp_path / "redbot-health.json"
    path.write_text(_json.dumps({"version": "0.20.4", "updated_at": now, "max_age": 300, "last_connected_at": now}))
    healthy, reason = check(str(path), now, expected_version="0.22.1")
    assert not healthy and "still from version 0.20.4" in reason
    assert check(str(path), now, expected_version="0.20.4")[0]


def test_bot_start_removes_the_old_heartbeat(tmp_path):
    from unittest.mock import MagicMock

    from redbot.health import Health

    path = tmp_path / "redbot-health.json"
    path.write_text("{}")
    Health(MagicMock(), version="1", refresh_seconds=60, health_file=str(path))
    assert not path.exists()
