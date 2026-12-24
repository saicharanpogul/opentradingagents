"""The id of a strategy's exact version: what changes it and what does not."""
import pytest

from dashboard import fingerprint, spec

HEAD = """---
name: sample-trend
description: {desc}
version: {ver}
markets: [{markets}]
timeframe: {tf}
lookback: {lookback}
params:
{params}
---
{prose}
"""
CODE = 'def generate(candles, params, position):\n    return {"action": "hold"}\n'
USUAL = dict(desc="a sample", ver="0.1.0", markets="BTCUSDT", tf="4h", lookback=50,
             params="  fast: 5\n  slow: 20", prose="# Sample")


@pytest.fixture
def make(tmp_path):
    def go(code=CODE, **over):
        d = tmp_path / "sample-trend"
        d.mkdir(exist_ok=True)
        (d / "strategy.md").write_text(HEAD.format(**{**USUAL, **over}))
        if code is not None:
            (d / "signal.py").write_bytes(code.encode())
        return spec.load_strategy(d)
    return go


def test_the_same_rules_keep_the_same_id(make):
    base = fingerprint.of(make())
    assert len(base) == fingerprint.LENGTH and base == fingerprint.of(make())
    for same in (dict(desc="other words"), dict(ver="9.9.9"), dict(markets="BTCUSDT, ETHUSDT"),
                 dict(prose="# Another text"), dict(params="  slow: 20\n  fast: 5"),
                 dict(params="  fast: 5.0\n  slow: 20"), dict(code=CODE.replace("\n", "\r\n"))):
        assert fingerprint.of(make(**same)) == base, same


def test_any_change_to_the_rules_changes_the_id(make):
    seen = {fingerprint.of(make())}
    for other in (dict(params="  fast: 6\n  slow: 20"), dict(tf="1h"), dict(lookback=51),
                  dict(code=CODE.replace("hold", "long")), dict(code=CODE + "# a note\n")):
        fp = fingerprint.of(make(**other))
        assert fp not in seen, other
        seen.add(fp)


def test_run_overrides_count_as_settings(make):
    s = make()
    assert fingerprint.of(s, {"fast": 6}) == fingerprint.of(make(params="  fast: 6\n  slow: 20"))
    assert fingerprint.of(make(), {"fast": 5}) == fingerprint.of(make())


def test_a_helper_file_counts_and_an_idea_has_no_id(make):
    s = make()
    base = fingerprint.of(s)
    (s.path / "helper.py").write_text("X = 1\n")
    assert fingerprint.of(s) != base
    (s.path / "helper.py").unlink()
    (s.path / "signal.py").unlink()
    assert fingerprint.of(s) is None
