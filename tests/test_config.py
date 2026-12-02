import pytest
from niftybot.config import BotConfig


def test_defaults_are_paper_only(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    cfg = BotConfig.from_env(env_file=tmp_path / "missing.env")
    assert cfg.trading_mode == "paper"
    assert cfg.paper_capital == 10000
    assert cfg.max_risk_per_trade == 250
    assert cfg.max_daily_loss == 500
    assert cfg.max_trades_per_day == 2
    assert cfg.allow_expiry_day is False
    assert cfg.allow_overnight is False


def test_live_mode_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("TRADING_MODE", "live")
    with pytest.raises(ValueError, match="PAPER ONLY"):
        BotConfig.from_env(env_file=tmp_path / "missing.env")
