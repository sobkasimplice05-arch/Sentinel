from notifier import SentinelNotifier


def test_notifier_uses_daily_discord_secret(monkeypatch):
    monkeypatch.delenv("SENTINEL_DISCORD_WEBHOOK", raising=False)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/test/token")
    monkeypatch.delenv("WEBTOON", raising=False)

    captured = {}

    class Response:
        status_code = 204

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["payload"] = kwargs["json"]
        return Response()

    monkeypatch.setattr("notifier.requests.post", fake_post)
    notifier = SentinelNotifier()

    assert notifier.send_alert("test") is True
    assert captured["url"] == "https://discord.com/api/webhooks/test/token"
    assert "test" in captured["payload"]["content"]
