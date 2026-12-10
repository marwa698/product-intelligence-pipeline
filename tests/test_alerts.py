"""Alerts: price-move threshold, env var names, Telegram skipped when not configured."""
import etl.alerts as alerts


def test_price_alert_sent_above_threshold(seeded_engine, monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, "send_alert", lambda m: sent.append(m) or True)
    assert alerts.check_price_alerts(seeded_engine, threshold=5) == 1     # Book A moved -10%
    assert "Book A" in sent[0]


def test_no_alert_below_threshold(seeded_engine, monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, "send_alert", lambda m: sent.append(m) or True)
    assert alerts.check_price_alerts(seeded_engine, threshold=50) == 0
    assert sent == []


def test_threshold_env_names(monkeypatch):
    monkeypatch.delenv("PRICE_ALERT_THRESHOLD", raising=False)
    monkeypatch.setenv("PRICE_ALERT_THRESHOLD_PCT", "35")
    assert alerts._threshold() == 35.0
    monkeypatch.setenv("PRICE_ALERT_THRESHOLD", "12")
    assert alerts._threshold() == 12.0
    assert alerts._threshold(7) == 7.0


def test_send_alert_skipped_without_token(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert alerts.send_alert("hello") is False
