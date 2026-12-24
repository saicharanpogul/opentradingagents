"""The CLI may only make a hard limit stricter.

``opentradingagents limits --set`` is the path an agent driving the CLI uses. It accepts a
change only when every value is equal or stricter; loosening a limit, or setting the floor
for the first time, is refused and pointed at the dashboard, where the user is. The dashboard
endpoint is unchanged and can still loosen. See ``state.LIMIT_DIRECTION``.
"""
import json

import pytest

from dashboard import cli, dashboard, state


def _run(*argv):
    """Run the CLI and return (exit_code, parsed_json_output). exit_code is 0 on success."""
    import io
    import contextlib
    buf = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(buf):
        try:
            cli.main(list(argv))
        except SystemExit as e:
            code = e.code or 0
    return code, json.loads(buf.getvalue())


def _shipped_defaults():
    """Put config in exactly the state it ships in (floor unset), so limits_are_default holds.
    A fresh file, not ``init --force``: that keeps the limits it finds."""
    state.config_path().unlink()
    state.init_config()


# ----------------------------------------------------------------- the direction helper
def test_direction_table_covers_every_shipped_limit():
    # a forgotten key would silently accept any value; the table must name them all
    assert set(state.LIMIT_DIRECTION) == set(state.DEFAULT_CONFIG["limits"])


def test_helper_passes_equal_and_stricter_money_and_count():
    cur = {"max_risk_per_trade_usd": 100.0, "max_open_positions": 3}
    assert state.limits_loosening_reason({"max_risk_per_trade_usd": 100.0}, cur) is None  # equal
    assert state.limits_loosening_reason({"max_risk_per_trade_usd": 10.0}, cur) is None   # lower
    assert state.limits_loosening_reason({"max_open_positions": 1}, cur) is None          # fewer


def test_helper_names_the_loosening_change():
    cur = {"max_daily_loss_usd": 6.0}
    msg = state.limits_loosening_reason({"max_daily_loss_usd": 10.0}, cur)
    assert msg == ("raising max_daily_loss_usd from 6 to 10 loosens a limit; "
                   "change it in the dashboard (Connections, Limits)")


def test_helper_symbols_subset_is_stricter_superset_is_looser():
    # empty = any symbol (loosest): narrowing to a named list is always stricter
    assert state.limits_loosening_reason({"allowed_symbols": ["BTC/USDT"]},
                                         {"allowed_symbols": []}) is None
    # subset of a named list is stricter
    assert state.limits_loosening_reason({"allowed_symbols": ["BTC/USDT"]},
                                         {"allowed_symbols": ["BTC/USDT", "ETH/USDT"]}) is None
    # adding a symbol loosens
    assert "loosens a limit" in state.limits_loosening_reason(
        {"allowed_symbols": ["BTC/USDT", "SOL/USDT"]}, {"allowed_symbols": ["BTC/USDT"]})
    # clearing back to "any symbol" loosens
    assert "loosens a limit" in state.limits_loosening_reason(
        {"allowed_symbols": []}, {"allowed_symbols": ["BTC/USDT"]})


# ----------------------------------------------------------------- the CLI
def test_cli_tightening_succeeds():
    # default is 100.0; 10 is stricter
    code, out = _run("limits", "--set", "max_risk_per_trade_usd=10")
    assert code == 0
    assert out["limits"]["max_risk_per_trade_usd"] == 10
    assert state.load_config()["limits"]["max_risk_per_trade_usd"] == 10


def test_cli_loosening_is_refused_and_nothing_is_written():
    before = state.load_config()["limits"]["max_risk_per_trade_usd"]  # 100.0
    code, out = _run("limits", "--set", "max_risk_per_trade_usd=200")
    assert code == 2
    assert "loosens a limit" in out["error"]
    assert "dashboard" in out["error"]
    assert state.load_config()["limits"]["max_risk_per_trade_usd"] == before


def test_cli_mixed_set_is_refused_whole():
    # one tightening (risk 100 -> 10) and one loosening (daily 300 -> 500): refuse both
    code, out = _run("limits",
                     "--set", "max_risk_per_trade_usd=10",
                     "--set", "max_daily_loss_usd=500")
    assert code == 2 and "loosens a limit" in out["error"]
    lim = state.load_config()["limits"]
    assert lim["max_risk_per_trade_usd"] == 100.0  # the valid change was NOT applied either
    assert lim["max_daily_loss_usd"] == 300.0


def test_cli_setting_the_unset_floor_is_refused():
    state.set_limit("max_total_loss_usd", None)  # unset, as it ships
    code, out = _run("limits", "--set", "max_total_loss_usd=50")
    assert code == 2
    assert "dashboard" in out["error"] and "floor" in out["error"]
    assert state.load_config()["limits"]["max_total_loss_usd"] is None


def test_cli_lowering_the_floor_works():
    # conftest sets the floor to 1000.0; lowering it is stricter
    assert state.load_config()["limits"]["max_total_loss_usd"] == 1000.0
    code, out = _run("limits", "--set", "max_total_loss_usd=500")
    assert code == 0
    assert state.load_config()["limits"]["max_total_loss_usd"] == 500


def test_cli_raising_the_floor_is_refused():
    assert state.load_config()["limits"]["max_total_loss_usd"] == 1000.0
    code, out = _run("limits", "--set", "max_total_loss_usd=2000")
    assert code == 2 and "loosens a limit" in out["error"]
    assert state.load_config()["limits"]["max_total_loss_usd"] == 1000.0


def test_defaults_case_first_choice_is_a_tightening_and_sticks():
    """While the limits are still the shipped defaults, the first choice in chat may go
    through the CLI. The shipped caps are large, so a first choice is a tightening and is
    accepted; it then counts as chosen."""
    _shipped_defaults()
    assert state.limits_are_default() is True
    code, out = _run("limits", "--set", "max_risk_per_trade_usd=10", "--set", "max_open_positions=1")
    assert code == 0
    assert out["chosen_by_you"] is True
    assert state.limits_are_default() is False


def test_defaults_case_a_loosening_first_choice_is_still_refused():
    _shipped_defaults()
    code, out = _run("limits", "--set", "max_notional_usd=9000")  # default 5000
    assert code == 2 and "loosens a limit" in out["error"]
    assert state.load_config()["limits"]["max_notional_usd"] == 5000.0


# ----------------------------------------------------------------- non-finite and negative
def test_cli_nan_is_refused_and_nothing_is_written():
    # json.loads("NaN") is nan; nan > now is False, so a bare > check would let it through
    before = state.load_config()["limits"]["max_risk_per_trade_usd"]
    code, out = _run("limits", "--set", "max_risk_per_trade_usd=NaN")
    assert code == 2 and "finite" in out["error"]
    assert state.load_config()["limits"]["max_risk_per_trade_usd"] == before


def test_cli_infinity_is_refused():
    before = state.load_config()["limits"]["max_daily_loss_usd"]
    code, out = _run("limits", "--set", "max_daily_loss_usd=Infinity")
    assert code == 2 and "finite" in out["error"]
    assert state.load_config()["limits"]["max_daily_loss_usd"] == before


def test_cli_negative_floor_is_refused():
    # abs(-100) == 100 > the 1000 floor? no -- but the consumer reads abs(-100)=100, which is
    # looser than a floor of 1000 lowered honestly; a negative floor is refused outright
    assert state.load_config()["limits"]["max_total_loss_usd"] == 1000.0
    code, out = _run("limits", "--set", "max_total_loss_usd=-100")
    assert code == 2 and "more than zero" in out["error"]
    assert state.load_config()["limits"]["max_total_loss_usd"] == 1000.0


def test_cli_negative_daily_loss_is_refused():
    # risk.check reads abs(max_daily_loss_usd); -500 would read as 500, looser than 300
    before = state.load_config()["limits"]["max_daily_loss_usd"]  # 300.0
    code, out = _run("limits", "--set", "max_daily_loss_usd=-500")
    assert code == 2 and "zero or more" in out["error"]
    assert state.load_config()["limits"]["max_daily_loss_usd"] == before


def test_helper_compares_a_stored_negative_against_its_magnitude():
    # a daily-loss cap stored as -6 reads as 6 at the consumer; raising to 10 still loosens
    msg = state.limits_loosening_reason({"max_daily_loss_usd": 10}, {"max_daily_loss_usd": -6})
    assert msg == ("raising max_daily_loss_usd from 6 to 10 loosens a limit; "
                   "change it in the dashboard (Connections, Limits)")


def test_set_limit_rejects_non_finite_and_negative():
    # the dashboard path also goes through set_limit, so neither can store nonsense
    with pytest.raises(ValueError):
        state.set_limit("max_risk_per_trade_usd", float("nan"))
    with pytest.raises(ValueError):
        state.set_limit("max_risk_per_trade_usd", float("inf"))
    with pytest.raises(ValueError):
        state.set_limit("max_daily_loss_usd", -5)
    # 0 and None are fine: 0 is the strictest value, None is the unset floor
    state.set_limit("max_open_positions", 0)
    state.set_limit("max_total_loss_usd", None)


def test_dashboard_endpoint_can_still_loosen(api):
    """The user is at the dashboard, so its endpoint is allowed to raise a cap. This is the
    one path that can loosen; the guard is on the CLI only."""
    code, j = api("/api/connections/limits", {"limits": {"max_risk_per_trade_usd": 500}})
    assert code == 200  # 500 is well above the shipped 100 and is accepted
    assert state.load_config()["limits"]["max_risk_per_trade_usd"] == 500


# ----------------------------------------------------------------- the live-only limits
DASH = "change it in the dashboard (Connections, Limits)"


@pytest.mark.parametrize("key", ["max_open_risk_usd", "max_same_side_positions"])
def test_helper_optional_cap_directions(key):
    r = state.limits_loosening_reason
    # off (null) to a number switches the cap on: stricter
    assert r({key: 2}, {key: None}) is None
    # same or smaller: stricter or equal
    assert r({key: 3}, {key: 3}) is None
    assert r({key: 2}, {key: 3}) is None
    # off stays off: no change
    assert r({key: None}, {key: None}) is None
    # a number back to null switches the cap off: looser
    assert r({key: None}, {key: 3}) == f"switching {key} off (it is 3 now) loosens a limit; {DASH}"
    # a larger number: looser
    assert r({key: 5}, {key: 3}) == f"raising {key} from 3 to 5 loosens a limit; {DASH}"


@pytest.mark.parametrize("key", ["max_open_risk_usd", "max_same_side_positions"])
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 0, -1, "lots", True])
def test_helper_optional_cap_refuses_non_numbers_and_non_positive(key, bad):
    # Infinity would be "no cap" in disguise; 0 and negatives are not valid caps
    assert state.limits_loosening_reason({key: bad}, {key: None}) is not None


@pytest.mark.parametrize("key", ["max_open_risk_usd", "max_same_side_positions"])
def test_helper_optional_cap_refuses_any_change_from_a_broken_stored_value(key):
    # the check refuses every entry while the stored value is not a number (fails closed);
    # the CLI must not swap that for something looser
    assert "not a number" in state.limits_loosening_reason({key: 1}, {key: "lots"})
    assert "not a number" in state.limits_loosening_reason({key: None}, {key: "lots"})


def test_helper_stop_overshoot_higher_is_stricter():
    r = state.limits_loosening_reason
    assert r({"stop_overshoot_pct": 20.0}, {"stop_overshoot_pct": 20.0}) is None   # equal
    assert r({"stop_overshoot_pct": 35.5}, {"stop_overshoot_pct": 20.0}) is None   # bigger allowance
    assert r({"stop_overshoot_pct": 10}, {"stop_overshoot_pct": 20.0}) == (
        f"lowering stop_overshoot_pct from 20 to 10 loosens a limit; {DASH}")
    assert "loosens a limit" in r({"stop_overshoot_pct": 0}, {"stop_overshoot_pct": 20.0})
    # missing means the shipped default (20) applies, so compare against that
    assert "loosens a limit" in r({"stop_overshoot_pct": 5}, {})
    assert r({"stop_overshoot_pct": 25}, {}) is None
    for bad in (float("nan"), float("inf"), -1, None, "lots", True):
        assert r({"stop_overshoot_pct": bad}, {"stop_overshoot_pct": 20.0}) is not None


def test_helper_fails_closed_on_a_key_with_no_direction(monkeypatch):
    # a limit nobody declared a direction for is refused, not silently accepted
    msg = state.limits_loosening_reason({"some_new_limit": 1}, {"some_new_limit": 5})
    assert msg == f"some_new_limit has no known safe direction, so the CLI cannot change it; {DASH}"
    # and a direction value this code does not know is refused too
    monkeypatch.setitem(state.LIMIT_DIRECTION, "max_notional_usd", "sideways")
    assert "no known safe direction" in state.limits_loosening_reason(
        {"max_notional_usd": 1.0}, {"max_notional_usd": 5000.0})


def test_cli_fails_closed_on_a_shipped_key_missing_from_the_table(monkeypatch):
    monkeypatch.delitem(state.LIMIT_DIRECTION, "max_orders_per_hour")
    before = state.config_path().read_text()
    code, out = _run("limits", "--set", "max_orders_per_hour=1")   # would be a tightening
    assert code == 2 and "no known safe direction" in out["error"]
    assert state.config_path().read_text() == before


def test_cli_switching_a_cap_on_and_down_works_off_and_up_is_refused():
    code, out = _run("limits", "--set", "max_open_risk_usd=30", "--set", "max_same_side_positions=3")
    assert code == 0
    code, out = _run("limits", "--set", "max_open_risk_usd=20", "--set", "max_same_side_positions=2")
    assert code == 0
    lim = state.load_config()["limits"]
    assert lim["max_open_risk_usd"] == 20.0 and lim["max_same_side_positions"] == 2
    for pair in ("max_open_risk_usd=null", "max_open_risk_usd=25",
                 "max_same_side_positions=null", "max_same_side_positions=4"):
        before = state.config_path().read_text()
        code, out = _run("limits", "--set", pair)
        assert code == 2 and "loosens a limit" in out["error"], pair
        assert state.config_path().read_text() == before


def test_cli_infinite_open_risk_cap_is_refused():
    before = state.config_path().read_text()
    code, out = _run("limits", "--set", "max_open_risk_usd=Infinity")
    assert code == 2
    assert state.config_path().read_text() == before


def test_cli_stop_overshoot_up_works_down_is_refused():
    code, out = _run("limits", "--set", "stop_overshoot_pct=30")
    assert code == 0 and state.load_config()["limits"]["stop_overshoot_pct"] == 30.0
    code, out = _run("limits", "--set", "stop_overshoot_pct=20")
    assert code == 2 and "loosens a limit" in out["error"]
    assert state.load_config()["limits"]["stop_overshoot_pct"] == 30.0


# ----------------------------------------------------------------- the switch-off defaults
SMALLER_IS_STRICTER = ["switch_off_max_drawdown_usd", "switch_off_max_losing_streak",
                       "switch_off_min_win_rate_after"]


@pytest.mark.parametrize("key", SMALLER_IS_STRICTER)
def test_helper_switch_off_caps_smaller_is_stricter(key):
    r = state.limits_loosening_reason
    assert r({key: 3}, {key: None}) is None     # a rule where there was none: stricter
    assert r({key: 3}, {key: 3}) is None        # equal
    assert r({key: 2}, {key: 3}) is None        # switches off sooner: stricter
    assert r({key: None}, {key: None}) is None  # off stays off
    assert r({key: None}, {key: 3}) == f"switching {key} off (it is 3 now) loosens a limit; {DASH}"
    assert r({key: 5}, {key: 3}) == f"raising {key} from 3 to 5 loosens a limit; {DASH}"


def test_helper_switch_off_min_win_rate_higher_is_stricter():
    r, key = state.limits_loosening_reason, "switch_off_min_win_rate_pct"
    assert r({key: 40}, {key: None}) is None
    assert r({key: 40}, {key: 40}) is None
    assert r({key: 45.5}, {key: 40}) is None    # a higher bar to stay on: stricter
    assert r({key: None}, {key: None}) is None
    assert r({key: None}, {key: 40}) == f"switching {key} off (it is 40 now) loosens a limit; {DASH}"
    assert r({key: 30}, {key: 40}) == f"lowering {key} from 40 to 30 loosens a limit; {DASH}"


@pytest.mark.parametrize("key", SMALLER_IS_STRICTER + ["switch_off_min_win_rate_pct"])
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 0, -1, "lots", True])
def test_helper_switch_off_refuses_non_numbers_and_non_positive(key, bad):
    assert state.limits_loosening_reason({key: bad}, {key: None}) is not None


@pytest.mark.parametrize("key", SMALLER_IS_STRICTER + ["switch_off_min_win_rate_pct"])
def test_helper_switch_off_refuses_any_change_from_a_broken_stored_value(key):
    assert "not a number" in state.limits_loosening_reason({key: 1}, {key: "lots"})
    assert "not a number" in state.limits_loosening_reason({key: None}, {key: "lots"})


def test_cli_switch_off_defaults_on_and_stricter_work_off_and_looser_are_refused():
    code, out = _run("limits", "--set", "switch_off_max_losing_streak=4",
                     "--set", "switch_off_min_win_rate_pct=40", "--set", "switch_off_min_win_rate_after=20")
    assert code == 0
    code, out = _run("limits", "--set", "switch_off_max_losing_streak=3",
                     "--set", "switch_off_min_win_rate_pct=45", "--set", "switch_off_min_win_rate_after=10")
    assert code == 0
    lim = state.load_config()["limits"]
    assert (lim["switch_off_max_losing_streak"], lim["switch_off_min_win_rate_pct"],
            lim["switch_off_min_win_rate_after"]) == (3, 45, 10)
    for pair in ("switch_off_max_losing_streak=null", "switch_off_max_losing_streak=5",
                 "switch_off_min_win_rate_pct=30", "switch_off_min_win_rate_after=30"):
        before = state.config_path().read_text()
        code, out = _run("limits", "--set", pair)
        assert code == 2 and "loosens a limit" in out["error"], pair
        assert state.config_path().read_text() == before


def test_dashboard_can_still_switch_a_switch_off_default_off():
    assert _run("limits", "--set", "switch_off_max_drawdown_usd=50")[0] == 0
    code, out = _run("limits", "--set", "switch_off_max_drawdown_usd=null")
    assert code == 2 and "loosens a limit" in out["error"]
    out = dashboard.apply_limits({"switch_off_max_drawdown_usd": None}, source="dashboard")
    assert out["limits"]["switch_off_max_drawdown_usd"] is None
