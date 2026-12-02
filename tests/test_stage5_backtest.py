from datetime import date, datetime, timedelta
import json
from zoneinfo import ZoneInfo

import pytest

from niftybot_stage3.models import MarketSnapshot, OptionQuote
from niftybot_stage5.backtest import (
    BacktestFrame,
    JsonlSnapshotRecorder,
    load_jsonl,
    run_backtest,
    run_out_of_sample,
    write_jsonl,
)


IST = ZoneInfo("Asia/Kolkata")
BASE_DAY = date(2026, 11, 30)


def frame(stamp, *, bid=9.95, ask=10.00, connected=True):
    day = stamp.date()
    quote = OptionQuote(
        instrument_token=123,
        symbol="NIFTY26DEC25300CE",
        strike=25300.0,
        option_type="CE",
        expiry=day + timedelta(days=7),
        last_price=(bid + ask) / 2,
        bid=bid,
        ask=ask,
        volume=6500,
        oi=52000,
        oi_change=None,
        estimated_iv=None,
        lot_size=65,
        tick_size=0.05,
        age_seconds=0.5,
    )
    snapshot = MarketSnapshot(
        as_of=stamp,
        session_date=day,
        spot_price=25320.0,
        spot_age_seconds=0.5,
        future_price=25345.0,
        future_age_seconds=0.5,
        future_vwap=25330.0,
        ema9=25310.0,
        ema21=25295.0,
        rsi14=58.0,
        atr14=38.0,
        opening_range_high=25305.0,
        opening_range_low=25260.0,
        local_pcr=1.1,
        option_quotes=(quote,),
        news_risk="unknown",
    )
    return BacktestFrame(snapshot, connected)


def stop_loss_session(day=BASE_DAY):
    return [
        frame(datetime.combine(day, datetime.min.time(), tzinfo=IST).replace(hour=10, minute=15)),
        frame(datetime.combine(day, datetime.min.time(), tzinfo=IST).replace(hour=10, minute=16), bid=7.45, ask=7.50),
    ]


def test_backtest_reuses_paper_engine_slippage_charges_and_stop_logic():
    result = run_backtest(stop_loss_session())
    assert result.snapshots_processed == 2
    assert result.closed_trades == 1
    assert result.losing_trades == 1
    assert result.winning_trades == 0
    assert result.trades[0]["exit_reason"] == "STOP_LOSS"
    assert result.trades[0]["entry_price"] == pytest.approx(10.05)
    assert result.trades[0]["exit_price"] == pytest.approx(7.40)
    assert result.trades[0]["slippage_cost"] == pytest.approx(6.5)
    assert result.trades[0]["total_costs"] > 0
    assert result.trades[0]["net_pnl"] < result.trades[0]["gross_pnl"] < 0
    assert result.realised_pnl == pytest.approx(result.trades[0]["net_pnl"])
    assert result.ending_cash == pytest.approx(10_000 + result.realised_pnl)
    assert result.max_drawdown == pytest.approx(abs(result.realised_pnl))
    assert result.unresolved_open_position is None
    assert result.execution_config["entry_reference"] == "option ask"
    assert result.execution_config["slippage_ticks_each_side"] == 1
    assert result.strategy_config["max_risk_per_trade"] == 250
    json.dumps(result.to_dict(), allow_nan=False)
    assert result.status_counts == {
        "PAPER_ENTRY_OPENED": 1,
        "POSITION_CLOSED_STOP": 1,
    }


def test_backtest_reports_win_rate_profit_factor_and_realised_drawdown():
    frames = [
        stop_loss_session()[0],
        frame(datetime(2026, 11, 30, 10, 16, tzinfo=IST), bid=7.45, ask=7.50),
        frame(datetime(2026, 11, 30, 10, 17, tzinfo=IST)),
        frame(datetime(2026, 11, 30, 15, 20, tzinfo=IST), bid=20.00, ask=20.05),
    ]
    result = run_backtest(frames)
    assert result.closed_trades == 2
    assert result.winning_trades == result.losing_trades == 1
    assert result.win_rate == pytest.approx(0.5)
    expected_factor = result.trades[1]["net_pnl"] / abs(result.trades[0]["net_pnl"])
    assert result.profit_factor == pytest.approx(expected_factor)
    assert result.max_drawdown == pytest.approx(abs(result.trades[0]["net_pnl"]))


def test_existing_capital_check_blocks_unaffordable_historical_contract():
    stamp = datetime(2026, 11, 30, 10, 15, tzinfo=IST)
    result = run_backtest([frame(stamp, bid=199.0, ask=200.0)])
    assert result.closed_trades == 0
    assert result.status_counts == {"BLOCKED": 1}
    assert result.unresolved_open_position is None


def test_disconnected_historical_frame_does_not_create_an_exit():
    frames = [
        stop_loss_session()[0],
        frame(datetime(2026, 11, 30, 10, 16, tzinfo=IST), bid=7.45, ask=7.50, connected=False),
        frame(datetime(2026, 11, 30, 10, 17, tzinfo=IST), bid=7.45, ask=7.50),
    ]
    result = run_backtest(frames)
    assert result.status_counts["POSITION_UNMONITORED_FEED_DISCONNECTED"] == 1
    assert result.closed_trades == 1
    assert result.unresolved_open_position is None


def test_out_of_sample_split_is_strictly_by_session_and_resets_paper_account():
    frames = stop_loss_session(BASE_DAY) + stop_loss_session(BASE_DAY + timedelta(days=1))
    split = BASE_DAY + timedelta(days=1)
    result = run_out_of_sample(frames, split)
    assert result.in_sample.session_days == (BASE_DAY,)
    assert result.out_of_sample.session_days == (split,)
    assert result.in_sample.closed_trades == result.out_of_sample.closed_trades == 1
    assert result.in_sample.initial_capital == result.out_of_sample.initial_capital == 10_000


def test_backtest_rejects_empty_duplicate_or_out_of_order_input():
    with pytest.raises(ValueError, match="At least one"):
        run_backtest([])
    first, second = stop_loss_session()
    with pytest.raises(ValueError, match="strictly chronological"):
        run_backtest([first, first])
    with pytest.raises(ValueError, match="strictly chronological"):
        run_backtest([second, first])


def test_out_of_sample_split_requires_both_partitions():
    with pytest.raises(ValueError, match="No in-sample"):
        run_out_of_sample(stop_loss_session(), BASE_DAY)
    with pytest.raises(ValueError, match="No out-of-sample"):
        run_out_of_sample(stop_loss_session(), BASE_DAY + timedelta(days=1))


def test_jsonl_round_trip_preserves_missing_fields_and_unknown_news(tmp_path):
    frames = stop_loss_session()
    path = tmp_path / "historical.jsonl"
    write_jsonl(frames, path)
    loaded = list(load_jsonl(path))
    assert loaded == frames
    assert loaded[0].snapshot.news_risk == "unknown"
    assert loaded[0].snapshot.option_quotes[0].oi_change is None


def test_snapshot_recorder_writes_incrementally_and_refuses_overwrite(tmp_path):
    path = tmp_path / "session.jsonl"
    recorder = JsonlSnapshotRecorder(path)
    first = frame(datetime(2026, 11, 30, 10, 0, tzinfo=IST))
    second = frame(datetime(2026, 11, 30, 10, 0, 1, tzinfo=IST), connected=False)
    recorder.record(first.snapshot, first.feed_connected)
    recorder.record(second.snapshot, second.feed_connected)
    recorder.close()

    restored = list(load_jsonl(path))
    assert len(restored) == 2
    assert restored[0].feed_connected is True
    assert restored[1].feed_connected is False
    assert restored[0].snapshot.option_quotes[0].bid == first.snapshot.option_quotes[0].bid
    with pytest.raises(FileExistsError):
        JsonlSnapshotRecorder(path)


def test_snapshot_recorder_rejects_non_chronological_rows(tmp_path):
    recorder = JsonlSnapshotRecorder(tmp_path / "session.jsonl")
    recorder.record(frame(datetime(2026, 11, 30, 10, 1, tzinfo=IST)).snapshot, True)
    with pytest.raises(ValueError, match="strictly chronological"):
        recorder.record(frame(datetime(2026, 11, 30, 10, 0, tzinfo=IST)).snapshot, True)
    recorder.close()


def test_jsonl_rejects_invalid_schema_and_non_boolean_feed(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"schema_version":99}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="row 1"):
        list(load_jsonl(path))

    path.write_text('{"schema_version":1,"feed_connected":1,"snapshot":{}}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="feed_connected must be a boolean"):
        list(load_jsonl(path))

    record = {
        "schema_version": 1,
        "feed_connected": True,
        "snapshot": {"as_of": "2026-11-30T10:15:00+05:30"},
    }
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing fields"):
        list(load_jsonl(path))


def test_unresolved_position_is_reported_without_synthetic_end_of_data_exit():
    result = run_backtest([stop_loss_session()[0]])
    assert result.closed_trades == 0
    assert result.unresolved_open_position["status"] == "OPEN"
    assert result.realised_pnl == 0
