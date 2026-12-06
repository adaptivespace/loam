import json
from datetime import date, datetime
from pathlib import Path

import pytest

from loam.periods import period_end, period_start, shift, today

VECTORS = json.loads((Path(__file__).parent / "periods_vectors.json").read_text())


@pytest.mark.parametrize("v", VECTORS["snap"], ids=lambda v: f"{v['horizon']}-{v['date']}")
def test_snap(v):
    start = period_start(v["horizon"], date.fromisoformat(v["date"]))
    assert (start and start.isoformat()) == v["start"]
    if start:
        assert period_end(v["horizon"], start).isoformat() == v["end"]


@pytest.mark.parametrize("v", VECTORS["shift"], ids=lambda v: f"{v['horizon']}-{v['start']}{v['n']:+}")
def test_shift(v):
    assert shift(v["horizon"], date.fromisoformat(v["start"]), v["n"]).isoformat() == v["result"]


@pytest.mark.parametrize("v", VECTORS["today"], ids=lambda v: f"{v['tz']}-{v['utc']}")
def test_today(v):
    now = datetime.fromisoformat(v["utc"].replace("Z", "+00:00"))
    assert today(v["tz"], now).isoformat() == v["date"]


def test_unknown_horizon():
    with pytest.raises(ValueError):
        period_start("fortnight", date(2026, 1, 1))
