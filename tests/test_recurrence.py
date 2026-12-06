import sqlite3
from contextlib import closing
from datetime import date, timedelta

import pyotp
import pytest
from fastapi.testclient import TestClient

from loam import db, goals, recurrence
from loam.app import create_app
from loam.errors import Invalid, NotFound
from loam.agents import OWNER_ID as ME

from conftest import BASE, PASSWORD, setup_token

TODAY = date(2026, 10, 20)  # a Tuesday


@pytest.fixture
def conn(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        yield c


def series(conn, title="Standup", horizon="day", d=TODAY, freq="weekly", until=None, **extra):
    return goals.create(conn, {"title": title, "horizon": horizon, "date": d, "recur": {"freq": freq, "until": until}, **extra}, ME)[0]


def listing(conn, horizon, start, end, **kw):
    rows = goals.list_window(conn, [horizon], start, end, **kw)
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)), "an occurrence id appears twice"
    return rows


def dates_of(rows):
    return [r["period_start"] for r in rows]


# --- rules -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "horizon,allowed",
    [("day", {"daily", "weekdays", "weekly", "monthly", "yearly"}), ("week", {"weekly", "monthly", "yearly"}),
     ("month", {"monthly", "yearly"}), ("quarter", {"yearly"}), ("year", {"yearly"}), ("life", set()), (None, set())],
)
def test_frequency_by_horizon_matrix(horizon, allowed):
    for freq in recurrence.FREQS:
        if freq in allowed:
            recurrence.check(horizon, freq)
        else:
            with pytest.raises(Invalid):
                recurrence.check(horizon, freq)


@pytest.mark.parametrize(
    "horizon,start,freq,expected",
    [
        ("day", "2026-10-20", "daily", ["2026-10-20", "2026-10-21", "2026-10-22"]),
        ("day", "2026-10-22", "weekdays", ["2026-10-22", "2026-10-23", "2026-10-26", "2026-10-27"]),  # Thu, Fri, Mon, Tue
        ("day", "2026-10-20", "weekly", ["2026-10-20", "2026-10-27", "2026-11-03"]),
        ("day", "2026-10-20", "monthly", ["2026-10-20", "2026-11-20", "2026-12-20"]),
        ("day", "2026-10-20", "yearly", ["2026-10-20", "2027-10-20", "2028-10-20"]),
        ("week", "2026-10-21", "weekly", ["2026-10-19", "2026-10-26", "2026-11-02"]),
        ("week", "2026-10-21", "monthly", ["2026-10-19", "2026-11-16", "2026-12-14"]),  # the week holding the 19th
        ("month", "2026-10-09", "monthly", ["2026-10-01", "2026-11-01", "2026-12-01"]),
        ("quarter", "2026-11-11", "yearly", ["2026-10-01", "2027-10-01", "2028-10-01"]),
        ("year", "2026-03-03", "yearly", ["2026-01-01", "2027-01-01", "2028-01-01"]),
    ],
)
def test_expansion_per_frequency(conn, horizon, start, freq, expected):
    series(conn, horizon=horizon, d=date.fromisoformat(start), freq=freq)
    rows = listing(conn, horizon, date(2026, 1, 1), date.fromisoformat(expected[-1]) + timedelta(days=1))
    assert dates_of(rows) == expected


def test_monthly_on_the_31st_clamps_to_the_last_day(conn):
    series(conn, d=date(2027, 1, 31), freq="monthly")
    rows = listing(conn, "day", date(2027, 1, 1), date(2027, 6, 1))
    assert dates_of(rows) == ["2027-01-31", "2027-02-28", "2027-03-31", "2027-04-30", "2027-05-31"]


def test_yearly_on_feb_29_clamps_to_feb_28(conn):
    series(conn, d=date(2028, 2, 29), freq="yearly")
    rows = listing(conn, "day", date(2028, 1, 1), date(2033, 1, 1))
    assert dates_of(rows) == ["2028-02-29", "2029-02-28", "2030-02-28", "2031-02-28", "2032-02-29"]


def test_until_is_inclusive(conn):
    series(conn, until=date(2026, 11, 3))
    assert dates_of(listing(conn, "day", TODAY, date(2027, 1, 1))) == ["2026-10-20", "2026-10-27", "2026-11-03"]
    series(conn, title="Other", d=date(2026, 10, 21), until=date(2026, 11, 3))
    assert [r["period_start"] for r in listing(conn, "day", TODAY, date(2027, 1, 1)) if r["title"] == "Other"] == ["2026-10-21", "2026-10-28"]


def test_occurrences_look_like_goals_with_stable_ids(conn):
    first = series(conn)
    assert first["id"] == f"recurrence:{first['_series']}:2026-10-20"
    occ = goals.to_json(conn, listing(conn, "day", date(2026, 10, 27), date(2026, 10, 28))[0])
    assert (occ["id"], occ["recurring"], occ["series_id"], occ["occurrence_date"]) == (
        f"recurrence:{first['_series']}:2026-10-27", True, first["_series"], "2026-10-27")
    assert occ["recur"] == {"freq": "weekly", "until": None, "anchor": "2026-10-20", "days": None}
    assert goals.to_json(conn, goals.find(conn, occ["id"]))["title"] == "Standup"
    with pytest.raises(NotFound):
        goals.find(conn, f"recurrence:{first['_series']}:2026-10-21")  # not a date the rule generates
    with pytest.raises(NotFound):
        goals.find(conn, first["_series"])  # the series row itself is internal


def test_restrictions(conn):
    with pytest.raises(Invalid, match="life"):
        goals.create(conn, {"title": "x", "horizon": "life", "recur": {"freq": "yearly"}}, ME)
    week = series(conn, horizon="week")
    with pytest.raises(Invalid, match="subgoals"):
        goals.create(conn, {"title": "child", "parent_id": week["id"]}, ME)
    with pytest.raises(Invalid, match="subgoals"):
        goals.create(conn, {"title": "child", "parent_id": week["_series"]}, ME)
    parent = goals.create(conn, {"title": "p", "horizon": "day", "date": TODAY}, ME)[0]
    goals.create(conn, {"title": "c", "parent_id": parent["id"]}, ME)
    with pytest.raises(Invalid, match="subgoals can't repeat"):
        goals.update(conn, parent["id"], {"recur": {"freq": "daily"}}, ME)
    with pytest.raises(Invalid, match="checklist"):
        goals.create(conn, {"title": "c2", "parent_id": parent["id"], "recur": {"freq": "daily"}}, ME)


# --- exceptions ------------------------------------------------------------------------------


def test_done_skip_and_move_are_per_occurrence(conn):
    s = series(conn)
    root = s["_series"]
    oct27, nov3, nov10 = (recurrence.occurrence_id(root, d) for d in ("2026-10-27", "2026-11-03", "2026-11-10"))
    goals.update(conn, oct27, {"done_date": date(2026, 10, 27)}, ME, apply="following")  # done never splits
    goals.delete(conn, nov3, ME)
    goals.move(conn, nov10, "day", date(2026, 11, 12), principal=ME)

    rows = {r["id"]: r for r in listing(conn, "day", TODAY, date(2026, 11, 20))}
    assert rows[oct27]["done_date"] == "2026-10-27"
    assert [r["done_date"] for i, r in rows.items() if i != oct27] == [None] * (len(rows) - 1)
    assert nov3 not in rows
    assert rows[nov10]["period_start"] == "2026-11-12"  # moved, same id
    assert goals.find(conn, nov3)["_skipped"] is True
    assert nov3 in {r["id"] for r in listing(conn, "day", TODAY, date(2026, 11, 20), skipped=True)}
    assert nov10 not in {r["id"] for r in listing(conn, "day", date(2026, 11, 10), date(2026, 11, 11))}
    assert [r["id"] for r in listing(conn, "day", date(2026, 11, 12), date(2026, 11, 13))] == [nov10]
    assert conn.execute("SELECT COUNT(*) FROM goal").fetchone()[0] == 1  # still one series row

    goals.restore(conn, nov3, ME)
    assert nov3 in {r["id"] for r in listing(conn, "day", TODAY, date(2026, 11, 20))}


def test_this_one_overrides_title_notes_and_time(conn):
    s = series(conn, start_time="09:00", end_time="09:15")
    oct27 = recurrence.occurrence_id(s["_series"], "2026-10-27")
    goals.update(conn, oct27, {"title": "Standup (remote)", "notes_md": "Zoom", "start_time": "10:00", "end_time": "10:30"}, ME)
    rows = {r["id"]: r for r in listing(conn, "day", TODAY, date(2026, 11, 4))}
    assert (rows[oct27]["title"], rows[oct27]["notes_md"], rows[oct27]["start_time"], rows[oct27]["end_time"]) == ("Standup (remote)", "Zoom", "10:00", "10:30")
    assert [r["title"] for i, r in rows.items() if i != oct27] == ["Standup", "Standup"]
    goals.update(conn, oct27, {"start_time": None}, ME)  # no time for this one only
    assert goals.find(conn, oct27)["start_time"] is None
    assert goals.find(conn, s["id"])["start_time"] == "09:00"


def test_moving_an_occurrence_to_another_horizon_detaches_it(conn):
    s = series(conn, title="Review #work")
    oct27 = recurrence.occurrence_id(s["_series"], "2026-10-27")
    new_id = goals.new_ulid()
    standalone = goals.move(conn, oct27, "week", date(2026, 10, 27), new_id=new_id, principal=ME)
    assert (standalone["id"], standalone["horizon"], standalone["title"], standalone["recur_freq"]) == (new_id, "week", "Review #work", None)
    assert goals.to_json(conn, standalone)["tags"] == ["work"]
    assert goals.find(conn, oct27)["_skipped"] is True
    assert goals.move(conn, oct27, "week", date(2026, 10, 27), new_id=new_id, principal=ME)["id"] == new_id  # a retry
    with pytest.raises(Invalid, match="stays in its horizon"):
        goals.move(conn, recurrence.occurrence_id(s["_series"], "2026-11-03"), "week", TODAY, apply="following", principal=ME)


def test_reordering_mixes_occurrences_and_goals(conn):
    s = series(conn)
    plain = goals.create(conn, {"title": "Plain", "horizon": "day", "date": TODAY}, ME)[0]
    occ = s["id"]
    goals.move(conn, plain["id"], "day", TODAY, before_id=occ, principal=ME)
    assert [r["title"] for r in listing(conn, "day", TODAY, TODAY + timedelta(days=1))] == ["Plain", "Standup"]
    goals.move(conn, occ, "day", TODAY, before_id=plain["id"], principal=ME)
    assert [r["title"] for r in listing(conn, "day", TODAY, TODAY + timedelta(days=1))] == ["Standup", "Plain"]


# --- this and following ----------------------------------------------------------------------


def test_every_existing_id_survives_one_and_two_splits(conn):
    s = series(conn, d=date(2026, 9, 1))
    root = s["_series"]
    window = (date(2026, 9, 1), date(2026, 11, 10))
    before = [r["id"] for r in listing(conn, "day", *window)]
    assert len(before) == 10
    goals.update(conn, before[3], {"title": "Standup v2"}, ME, apply="following")
    goals.update(conn, before[6], {"notes_md": "now with notes", "start_time": "08:30"}, ME, apply="following")
    after = listing(conn, "day", *window)
    assert [r["id"] for r in after] == before
    assert [r["title"] for r in after] == ["Standup"] * 3 + ["Standup v2"] * 7
    assert [r["notes_md"] for r in after] == [""] * 6 + ["now with notes"] * 4
    for goal_id in before:
        assert goals.to_json(conn, goals.find(conn, goal_id))["id"] == goal_id
    assert conn.execute("SELECT COUNT(*) FROM goal WHERE series_root_id = ? AND deleted_at IS NULL", (root,)).fetchone()[0] == 2


def test_a_split_after_a_clamped_month_keeps_the_31st(conn):
    s = series(conn, d=date(2027, 1, 31), freq="monthly")
    feb = recurrence.occurrence_id(s["_series"], "2027-02-28")
    before = [r["id"] for r in listing(conn, "day", date(2027, 1, 1), date(2027, 6, 1))]
    goals.update(conn, feb, {"title": "Pay rent"}, ME, apply="following")
    after = listing(conn, "day", date(2027, 1, 1), date(2027, 6, 1))
    assert [r["id"] for r in after] == before
    assert dates_of(after) == ["2027-01-31", "2027-02-28", "2027-03-31", "2027-04-30", "2027-05-31"]


def test_following_on_the_first_occurrence_edits_in_place(conn):
    s = series(conn)
    goals.update(conn, s["id"], {"title": "Daily sync"}, ME, apply="following")
    assert conn.execute("SELECT COUNT(*) FROM goal").fetchone()[0] == 1
    assert {r["title"] for r in listing(conn, "day", TODAY, date(2026, 12, 1))} == {"Daily sync"}


def test_following_clears_later_overrides_of_that_field(conn):
    s = series(conn, d=date(2026, 9, 1))
    ids = [r["id"] for r in listing(conn, "day", date(2026, 9, 1), date(2026, 10, 1))]
    goals.update(conn, ids[3], {"title": "custom"}, ME)
    goals.update(conn, ids[1], {"title": "renamed"}, ME, apply="following")
    assert goals.find(conn, ids[3])["title"] == "renamed"


def test_a_later_split_is_superseded_by_an_earlier_following_edit(conn):
    s = series(conn, d=date(2026, 9, 1))
    ids = [r["id"] for r in listing(conn, "day", date(2026, 9, 1), date(2026, 11, 1))]
    goals.update(conn, ids[5], {"title": "late"}, ME, apply="following")
    goals.update(conn, ids[2], {"title": "early"}, ME, apply="following")
    after = listing(conn, "day", date(2026, 9, 1), date(2026, 11, 1))
    assert [r["id"] for r in after] == ids
    assert [r["title"] for r in after] == ["Standup"] * 2 + ["early"] * (len(ids) - 2)


def test_undoing_a_following_edit_with_the_old_values_keeps_ids(conn):
    s = series(conn, d=date(2026, 9, 1))
    ids = [r["id"] for r in listing(conn, "day", date(2026, 9, 1), date(2026, 11, 1))]
    goals.update(conn, ids[4], {"title": "changed"}, ME, apply="following")
    goals.update(conn, ids[4], {"title": "Standup"}, ME, apply="following")
    after = listing(conn, "day", date(2026, 9, 1), date(2026, 11, 1))
    assert ([r["id"] for r in after], {r["title"] for r in after}) == (ids, {"Standup"})


def test_a_rule_change_keeps_earlier_ids_and_replaces_later_dates(conn):
    s = series(conn, d=date(2026, 9, 1))  # Tuesdays
    root = s["_series"]
    old = [r["id"] for r in listing(conn, "day", date(2026, 9, 1), date(2026, 12, 1))]
    goals.update(conn, recurrence.occurrence_id(root, "2026-10-06"), {"recur": {"freq": "monthly"}}, ME)
    after = listing(conn, "day", date(2026, 9, 1), date(2026, 12, 1))
    assert dates_of(after) == ["2026-09-01", "2026-09-08", "2026-09-15", "2026-09-22", "2026-09-29", "2026-10-06", "2026-11-06"]
    assert [r["id"] for r in after][:6] == old[:6]
    with pytest.raises(NotFound):
        goals.find(conn, recurrence.occurrence_id(root, "2026-10-13"))  # a date of the old rule after D
    assert goals.to_json(conn, after[-1])["recur"] == {"freq": "monthly", "until": None, "anchor": "2026-10-06", "days": None}


def test_a_new_end_date_does_not_split(conn):
    s = series(conn, d=date(2026, 9, 1))
    later = recurrence.occurrence_id(s["_series"], "2026-10-06")
    goals.update(conn, later, {"recur": {"freq": "weekly", "until": date(2026, 10, 13)}}, ME)
    assert conn.execute("SELECT COUNT(*) FROM goal").fetchone()[0] == 1
    assert dates_of(listing(conn, "day", date(2026, 9, 1), date(2027, 1, 1)))[-1] == "2026-10-13"
    with pytest.raises(Invalid, match="end before this occurrence"):
        goals.update(conn, later, {"recur": {"freq": "weekly", "until": date(2026, 10, 1)}}, ME)
    goals.update(conn, later, {"recur": None}, ME)  # stop repeating: this is the last one
    assert dates_of(listing(conn, "day", date(2026, 9, 1), date(2027, 1, 1)))[-1] == "2026-10-06"


def test_a_following_move_reanchors_from_there(conn):
    s = series(conn, d=date(2026, 9, 1))  # Tuesdays
    root = s["_series"]
    moved = goals.move(conn, recurrence.occurrence_id(root, "2026-10-06"), "day", date(2026, 10, 7), apply="following", principal=ME)
    assert moved["id"] == recurrence.occurrence_id(root, "2026-10-07")
    after = dates_of(listing(conn, "day", date(2026, 9, 1), date(2026, 10, 25)))
    assert after == ["2026-09-01", "2026-09-08", "2026-09-15", "2026-09-22", "2026-09-29", "2026-10-07", "2026-10-14", "2026-10-21"]


def test_a_backward_following_move_regenerates_earlier_dates_with_their_exceptions(conn):
    s = series(conn, d=date(2026, 10, 10), freq="daily")
    root = s["_series"]
    goals.update(conn, recurrence.occurrence_id(root, "2026-10-18"), {"done_date": date(2026, 10, 18)}, ME)
    goals.update(conn, recurrence.occurrence_id(root, "2026-10-16"), {"title": "split here"}, ME, apply="following")
    goals.move(conn, recurrence.occurrence_id(root, "2026-10-20"), "day", date(2026, 10, 17), apply="following", principal=ME)
    rows = listing(conn, "day", date(2026, 10, 10), date(2026, 10, 25))
    assert dates_of(rows) == [f"2026-10-{d}" for d in range(10, 25)]  # each date once
    assert next(r for r in rows if r["period_start"] == "2026-10-18")["done_date"] == "2026-10-18"


def test_end_series_here_and_undo(conn):
    s = series(conn, d=date(2026, 9, 1))
    root = s["_series"]
    ids = [r["id"] for r in listing(conn, "day", date(2026, 9, 1), date(2026, 11, 1))]
    goals.update(conn, ids[6], {"title": "later"}, ME, apply="following")
    goals.delete(conn, ids[4], ME, apply="following")
    assert [r["id"] for r in listing(conn, "day", date(2026, 9, 1), date(2027, 1, 1))] == ids[:4]
    goals.delete(conn, ids[4], ME, apply="following")  # a retry succeeds
    goals.restore(conn, ids[4], ME)
    after = listing(conn, "day", date(2026, 9, 1), date(2026, 11, 1))
    assert ([r["id"] for r in after], after[-1]["title"]) == (ids, "later")
    goals.delete(conn, ids[0], ME, apply="following")  # at the first occurrence: the whole series
    assert listing(conn, "day", date(2026, 9, 1), date(2027, 1, 1)) == []
    goals.restore(conn, ids[0], ME)
    assert len(listing(conn, "day", date(2026, 9, 1), date(2026, 11, 1))) == len(ids)


def test_color_and_tags_apply_to_the_whole_series(conn):
    s = series(conn, d=date(2026, 9, 1))
    ids = [r["id"] for r in listing(conn, "day", date(2026, 9, 1), date(2026, 11, 1))]
    goals.update(conn, ids[5], {"title": "late"}, ME, apply="following")
    goals.update(conn, ids[1], {"color": "#278dea", "tags": ["work"]}, ME)
    rows = goals.serialize(conn, listing(conn, "day", date(2026, 9, 1), date(2026, 11, 1)))
    assert {(r["color"], tuple(r["tags"])) for r in rows} == {("#278dea", ("work",))}


def test_making_a_goal_recurring_keeps_its_id_as_the_root(conn):
    g = goals.create(conn, {"title": "Water plants", "horizon": "week", "date": TODAY, "done_date": TODAY}, ME)[0]
    first = goals.update(conn, g["id"], {"recur": {"freq": "weekly"}}, ME)
    assert (first["id"], first["done_date"]) == (recurrence.occurrence_id(g["id"], "2026-10-19"), "2026-10-20")
    assert dates_of(listing(conn, "week", TODAY, date(2026, 11, 3))) == ["2026-10-19", "2026-10-26", "2026-11-02"]


# --- weekdays -------------------------------------------------------------------------


def every_weekday(lo: date, hi: date) -> list[str]:
    """Monday to Friday in [lo, hi), the slow way."""
    days = (lo + timedelta(days=i) for i in range((hi - lo).days))
    return [d.isoformat() for d in days if d.weekday() < 5]


@pytest.mark.parametrize("lo,hi", [
    (date(2026, 11, 1), date(2026, 12, 1)),    # a month
    (date(2026, 12, 21), date(2027, 1, 12)),   # the year's end
    (date(2026, 3, 23), date(2026, 4, 6)),     # summer time starts (Sunday 29 March)
    (date(2026, 10, 19), date(2026, 11, 2)),   # and ends (Sunday 25 October)
])
def test_weekdays_are_monday_to_friday_across_a_month_a_year_end_and_both_clock_changes(conn, lo, hi):
    """Occurrences are dates, so a clock change moves none; an agent's time across one is in test_timed_tasks."""
    series(conn, d=date(2026, 3, 2), freq="weekdays")
    assert dates_of(listing(conn, "day", lo, hi)) == every_weekday(lo, hi)


def test_weekdays_over_new_year_by_name(conn):
    series(conn, d=date(2026, 3, 2), freq="weekdays")
    assert dates_of(listing(conn, "day", date(2026, 12, 30), date(2027, 1, 6))) == [
        "2026-12-30", "2026-12-31", "2027-01-01", "2027-01-04", "2027-01-05"]  # Wed, Thu, Fri, Mon, Tue


def test_the_weekdays_fast_forward_lands_where_walking_every_day_does():
    for anchor in (date(2026, 10, 19) + timedelta(days=i) for i in range(7)):  # anchored on each day, Monday to Sunday
        for lo in (anchor + timedelta(days=i) for i in range(0, 800, 3)):
            got = recurrence.dates("day", "weekdays", anchor, anchor, None, lo, lo + timedelta(days=10))
            assert [d.isoformat() for d in got] == every_weekday(lo, lo + timedelta(days=10)), (anchor, lo)


def test_a_weekdays_series_from_a_weekend_starts_on_monday(conn):
    s = series(conn, d=date(2026, 10, 24), freq="weekdays")  # a Saturday
    root = s["_series"]
    assert (s["id"], s["recur_anchor"]) == (recurrence.occurrence_id(root, "2026-10-26"), "2026-10-26")
    assert dates_of(listing(conn, "day", date(2026, 10, 24), date(2026, 11, 2))) == every_weekday(date(2026, 10, 26), date(2026, 11, 2))
    with pytest.raises(NotFound):
        goals.find(conn, recurrence.occurrence_id(root, "2026-10-24"))
    sunday = goals.create(conn, {"title": "Inbox zero", "horizon": "day", "date": date(2026, 10, 25)}, ME)[0]
    first = goals.update(conn, sunday["id"], {"recur": {"freq": "weekdays"}}, ME)  # made to repeat: the root keeps its id
    assert (first["id"], first["done_date"]) == (recurrence.occurrence_id(sunday["id"], "2026-10-26"), None)
    with pytest.raises(Invalid, match="end before it starts"):
        series(conn, d=date(2026, 10, 24), freq="weekdays", until=date(2026, 10, 25))  # no weekday in it


def test_a_weekend_goal_done_or_linked_to_an_event_cant_start_repeating_on_weekdays(conn):
    """It would move to Monday: a done one would mark Monday done (and its agent never get Monday's task), a linked one
    would leave its event behind. Refused, as the staff engineer's review asked; daily keeps its day."""
    done = goals.create(conn, {"title": "Inbox zero", "horizon": "day", "date": date(2026, 10, 25), "done_date": date(2026, 10, 25)}, ME)[0]
    with pytest.raises(Invalid, match="done on a weekend day"):
        goals.update(conn, done["id"], {"recur": {"freq": "weekdays"}}, ME)
    assert goals.find(conn, done["id"])["recur_freq"] is None
    with pytest.raises(Invalid, match="done on a weekend day"):  # created so, too
        goals.create(conn, {"title": "Inbox zero", "horizon": "day", "date": date(2026, 10, 25), "done_date": date(2026, 10, 25),
                            "recur": {"freq": "weekdays"}}, ME)
    linked = goals.create(conn, {"title": "Brunch", "horizon": "day", "date": date(2026, 10, 24)}, ME)[0]
    conn.execute("PRAGMA foreign_keys=OFF")  # the link alone matters here, not the calendar it came from
    conn.execute("INSERT INTO item_goal_link (source_id, remote_key, goal_id, created_at) VALUES (1, 'e1', ?, 'x')", (linked["id"],))
    with pytest.raises(Invalid, match="linked to a calendar event"):
        goals.update(conn, linked["id"], {"recur": {"freq": "weekdays"}}, ME)
    assert goals.update(conn, linked["id"], {"recur": {"freq": "daily"}}, ME)["period_start"] == "2026-10-24"


def test_weekdays_until_a_sunday_ends_on_its_friday(conn):
    series(conn, d=date(2026, 10, 19), freq="weekdays", until=date(2026, 11, 1))
    assert dates_of(listing(conn, "day", date(2026, 10, 1), date(2026, 12, 1))) == every_weekday(date(2026, 10, 19), date(2026, 10, 31))


def test_a_weekdays_occurrence_moved_to_saturday_stays_and_a_skipped_one_goes(conn):
    s = series(conn, d=date(2026, 10, 19), freq="weekdays")
    root = s["_series"]
    occ = {d: recurrence.occurrence_id(root, f"2026-10-{d}") for d in (19, 20, 21, 22, 23, 26, 27)}
    goals.move(conn, occ[23], "day", date(2026, 10, 24), principal=ME)
    goals.delete(conn, occ[21], ME)
    goals.update(conn, occ[22], {"done_date": date(2026, 10, 22)}, ME)
    goals.update(conn, occ[20], {"title": "Standup v2"}, ME, apply="following")
    rows = sorted(listing(conn, "day", date(2026, 10, 19), date(2026, 10, 28)), key=lambda r: r["period_start"])
    assert [(r["id"], r["period_start"]) for r in rows] == [
        (occ[19], "2026-10-19"), (occ[20], "2026-10-20"), (occ[22], "2026-10-22"), (occ[23], "2026-10-24"),
        (occ[26], "2026-10-26"), (occ[27], "2026-10-27")]
    assert [r["title"] for r in rows] == ["Standup"] + ["Standup v2"] * 5 and rows[2]["done_date"] == "2026-10-22"
    # "this and following" moved onto a Saturday: the series goes on from the Monday after
    moved = goals.move(conn, occ[27], "day", date(2026, 10, 31), apply="following", principal=ME)
    assert moved["id"] == recurrence.occurrence_id(root, "2026-11-02")
    assert dates_of(listing(conn, "day", date(2026, 10, 26), date(2026, 11, 4))) == ["2026-10-26", "2026-11-02", "2026-11-03"]


def test_switching_daily_to_weekdays_from_a_date_keeps_the_days_before(conn):
    s = series(conn, d=date(2026, 10, 19), freq="daily")
    root = s["_series"]
    before = [r["id"] for r in listing(conn, "day", date(2026, 10, 19), date(2026, 10, 22))]
    occ = goals.update(conn, recurrence.occurrence_id(root, "2026-10-22"), {"recur": {"freq": "weekdays"}}, ME)
    rows = listing(conn, "day", date(2026, 10, 19), date(2026, 11, 3))
    assert occ["id"] == recurrence.occurrence_id(root, "2026-10-22") and [r["id"] for r in rows][:3] == before
    assert dates_of(rows) == every_weekday(date(2026, 10, 19), date(2026, 11, 3))
    assert goals.to_json(conn, rows[-1])["recur"] == {"freq": "weekdays", "until": None, "anchor": "2026-10-22", "days": None}
    # From a Saturday: that one goes with the rest of the weekend, and Monday's is the occurrence you're on.
    walk = series(conn, title="Walk", d=date(2026, 10, 19), freq="daily")
    nxt = goals.update(conn, recurrence.occurrence_id(walk["_series"], "2026-10-24"), {"recur": {"freq": "weekdays"}}, ME)
    assert nxt["id"] == recurrence.occurrence_id(walk["_series"], "2026-10-26")
    assert [r["period_start"] for r in listing(conn, "day", date(2026, 10, 19), date(2026, 10, 28)) if r["title"] == "Walk"] == \
        every_weekday(date(2026, 10, 19), date(2026, 10, 28))


def test_migration_56_keeps_every_goal_its_indexes_and_its_search(tmp_path):
    """SQLite can't widen a CHECK, so goal is rebuilt for `weekdays`: every row as it was, the same columns, and every
    index, view and trigger on it as before. Search finds what it found, and follows writes after."""

    def shape(c):
        return ([tuple(r) for r in c.execute("PRAGMA table_info(goal)")], [tuple(r) for r in c.execute("PRAGMA foreign_key_list(goal)")],
                sorted(tuple(r) for r in c.execute("SELECT type, name, sql FROM sqlite_master WHERE tbl_name IN ('goal', 'search_goal') AND type != 'table'")))

    def rows(c, table):
        return sorted(tuple(r) for r in c.execute(f"SELECT * FROM {table}"))

    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=55) == 55
        # Today's goals code writes recur_days (migration 93): the column it adds, here at 55 so the goals below can be
        # made as today's code makes them. 56 rebuilds the table without it and 93 adds it again, last, as it is here.
        c.execute("ALTER TABLE goal ADD COLUMN recur_days TEXT")
        # and 132's, after it, as it adds them
        c.execute("ALTER TABLE goal ADD COLUMN private INTEGER NOT NULL DEFAULT 0 CHECK (private IN (0, 1))")
        c.execute("ALTER TABLE goal ADD COLUMN ceiling INTEGER CHECK (ceiling BETWEEN 0 AND 2)")
        c.execute("INSERT INTO agent (id, name, can_read, can_write, created_at, modified_at) VALUES (1, 'assistant', 1, 1, 'x', 'x')")
        c.commit()
        plain = goals.create(c, {"title": "Plain #work", "notes_md": "notes", "horizon": "day", "date": TODAY, "assignee_id": 1}, ME)[0]
        goals.create(c, {"title": "Step", "parent_id": plain["id"]}, ME)
        s = series(c, freq="daily", until=date(2026, 12, 31), start_time="09:00")
        goals.update(c, recurrence.occurrence_id(s["_series"], "2026-10-25"), {"title": "Later"}, ME, apply="following")
        goals.delete(c, goals.create(c, {"title": "Gone", "horizon": "life"}, ME)[0]["id"], ME)
        before = rows(c, "goal"), rows(c, "search_doc"), shape(c)
        assert len(before[0]) == 5 and before[2][2]  # with its indexes, view and triggers
        assert db.migrate(c) >= 56
        assert (rows(c, "goal"), rows(c, "search_doc"), shape(c)) == before
        made = series(c, title="Inbox zero", freq="weekdays")
        goals.update(c, plain["id"], {"title": "Renamed"}, ME)
        assert {r["title"] for r in c.execute("SELECT title FROM search_doc WHERE kind = 'goal'")} == {"Renamed", "Step", "Standup", "Later", "Inbox zero"}
        assert made["recur_freq"] == "weekdays"
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE goal SET recur_freq = 'fortnightly' WHERE id = ?", (made["_series"],))


# --- weekly on chosen days --------------------------------------------------------------


def on_days(lo: date, hi: date, days: tuple[str, ...]) -> list[str]:
    """The dates in [lo, hi) on these days of the week, the slow way."""
    return [d.isoformat() for d in (lo + timedelta(days=i) for i in range((hi - lo).days)) if recurrence.DAYS[d.weekday()] in days]


@pytest.mark.parametrize("days", [("mon", "wed", "fri"), ("sat", "sun"), ("sun",), ("tue", "thu", "sat"), recurrence.DAYS,
                                  ("mon", "tue", "wed", "thu", "fri")])
def test_the_chosen_days_fast_forward_lands_where_walking_every_day_does(days):
    for anchor in (date(2026, 10, 19) + timedelta(days=i) for i in range(7)):  # anchored on each day, Monday to Sunday
        first = recurrence.step(anchor, "weekly", 0, days)
        assert first >= anchor and first - anchor < timedelta(days=7) and recurrence.DAYS[first.weekday()] in days
        for lo in (anchor + timedelta(days=i) for i in range(0, 400, 3)):
            got = recurrence.dates("day", "weekly", first, first, None, lo, lo + timedelta(days=15), days)
            assert [d.isoformat() for d in got] == on_days(max(lo, first), lo + timedelta(days=15), days), (days, anchor, lo)


def test_weekly_on_chosen_days_from_another_day_starts_on_the_next_and_says_its_days(conn):
    """From a Tuesday on Monday and Saturday: Saturday's is the first, as weekdays from a weekend starts on Monday."""
    s = goals.create(conn, {"title": "Swim", "horizon": "day", "date": TODAY, "recur": {"freq": "weekly", "days": ["sat", "mon", "sat"]}}, ME)[0]
    root = s["_series"]
    assert (s["id"], s["recur_anchor"], s["recur_days"]) == (recurrence.occurrence_id(root, "2026-10-24"), "2026-10-24", "mon,sat")
    assert goals.to_json(conn, s)["recur"] == {"freq": "weekly", "until": None, "anchor": "2026-10-24", "days": ["mon", "sat"]}
    assert dates_of(listing(conn, "day", TODAY, date(2026, 11, 3))) == ["2026-10-24", "2026-10-26", "2026-10-31", "2026-11-02"]
    with pytest.raises(Invalid, match="done on a day it wouldn't repeat on"):  # as weekdays from a weekend
        goals.create(conn, {"title": "Swim", "horizon": "day", "date": TODAY, "done_date": TODAY, "recur": {"freq": "weekly", "days": ["sat"]}}, ME)
    for horizon, freq, days in (("day", "daily", ["mon"]), ("day", "weekdays", ["mon"]), ("week", "weekly", ["mon"]), ("day", "weekly", [])):
        with pytest.raises(Invalid, match="^days: "):
            goals.create(conn, {"title": "x", "horizon": horizon, "date": TODAY, "recur": {"freq": freq, "days": days}}, ME)


def test_new_days_from_an_occurrence_keep_the_dates_before_and_a_new_end_keeps_the_days(conn):
    s = series(conn, d=date(2026, 10, 19), freq="daily")
    root = s["_series"]
    before = [r["id"] for r in listing(conn, "day", date(2026, 10, 19), date(2026, 10, 22))]
    occ = goals.update(conn, recurrence.occurrence_id(root, "2026-10-22"), {"recur": {"freq": "weekly", "days": ["sat", "sun"]}}, ME)
    assert occ["id"] == recurrence.occurrence_id(root, "2026-10-24")  # from a Thursday: Saturday's is the one you're on
    rows = listing(conn, "day", date(2026, 10, 19), date(2026, 11, 2))
    assert [r["id"] for r in rows][:3] == before
    assert dates_of(rows) == ["2026-10-19", "2026-10-20", "2026-10-21", "2026-10-24", "2026-10-25", "2026-10-31", "2026-11-01"]
    segs = recurrence.segments(conn, [root])[root]
    goals.update(conn, occ["id"], {"recur": {"freq": "weekly", "days": ["sun", "sat"], "until": date(2026, 10, 31)}}, ME)
    assert recurrence.segments(conn, [root])[root][-1]["id"] == segs[-1]["id"]  # the same days: only the end, no new segment
    assert dates_of(listing(conn, "day", date(2026, 10, 24), date(2026, 11, 9))) == ["2026-10-24", "2026-10-25", "2026-10-31"]
    goals.update(conn, recurrence.occurrence_id(root, "2026-10-25"), {"recur": {"freq": "weekly"}}, ME)  # no days: weekly on its own day
    assert dates_of(listing(conn, "day", date(2026, 10, 24), date(2026, 11, 9))) == ["2026-10-24", "2026-10-25", "2026-11-01", "2026-11-08"]
    # moved "this and following" onto a day the rule skips: the series goes on from the next of its days
    s = goals.create(conn, {"title": "Swim", "horizon": "day", "date": TODAY, "recur": {"freq": "weekly", "days": ["mon", "sat"]}}, ME)[0]
    moved = goals.move(conn, recurrence.occurrence_id(s["_series"], "2026-10-26"), "day", date(2026, 10, 28), apply="following", principal=ME)
    assert moved["id"] == recurrence.occurrence_id(s["_series"], "2026-10-31")


def test_rule_from_starts_a_new_rule_on_a_day_the_old_one_skips_and_never_after_the_occurrence(conn):
    """goals.rule_from: weekends to weekdays from a Wednesday, set on the Saturday after it: the dates before keep
    theirs and their ids; a start after the occurrence it's set on is refused, and nothing changes."""
    s = goals.create(conn, {"title": "Swim", "horizon": "day", "date": date(2026, 10, 17), "start_time": "09:00",
                            "recur": {"freq": "weekly", "days": ["sat", "sun"]}}, ME)[0]
    root, sat = s["_series"], recurrence.occurrence_id(s["_series"], "2026-10-24")
    with pytest.raises(Invalid, match="after the occurrence"):
        goals.rule_from(conn, sat, date(2026, 10, 25), {"freq": "weekdays"}, ME)
    first = goals.rule_from(conn, sat, date(2026, 10, 21), {"freq": "weekdays"}, ME, start_time="07:00")
    assert first["id"] == recurrence.occurrence_id(root, "2026-10-21") and first["start_time"] == "07:00"
    assert [(r["id"], r["start_time"]) for r in listing(conn, "day", date(2026, 10, 17), date(2026, 10, 24))] == [
        (recurrence.occurrence_id(root, "2026-10-17"), "09:00"), (recurrence.occurrence_id(root, "2026-10-18"), "09:00"),
        (recurrence.occurrence_id(root, "2026-10-21"), "07:00"), (recurrence.occurrence_id(root, "2026-10-22"), "07:00"),
        (recurrence.occurrence_id(root, "2026-10-23"), "07:00")]


def test_a_series_made_before_migration_93_keeps_its_ids(tmp_path):
    """recur_days comes NULL to a weekly and a weekdays series made before it: the same dates, so the same ids."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=92) == 92
        weekly, weekdays = goals.new_ulid(), goals.new_ulid()
        for gid, title, freq, start in ((weekly, "Plan", "weekly", "2026-10-24"), (weekdays, "Standup", "weekdays", "2026-10-26")):
            c.execute("INSERT INTO goal (id, title, horizon, period_start, recur_freq, recur_anchor, sort_period, created_at, modified_at,"
                      " created_by_id, modified_by_id) VALUES (?, ?, 'day', ?, ?, ?, 1024, 'x', 'x', 0, 0)", (gid, title, start, freq, start))
        c.commit()  # as that release's code made them: today's would write recur_days
        db.migrate(c)
        got = [(r["id"], r["recur"]["days"]) for r in (goals.to_json(c, g) for g in listing(c, "day", date(2026, 10, 24), date(2026, 11, 3)))]
    assert sorted(got) == sorted([(recurrence.occurrence_id(weekly, d), None) for d in ("2026-10-24", "2026-10-31")]
                                 + [(recurrence.occurrence_id(weekdays, d), None) for d in every_weekday(date(2026, 10, 26), date(2026, 11, 3))])


def test_days_over_the_api(owner):
    made = owner.post("/ui/api/goals", json={"title": "Swim", "horizon": "day", "date": "2026-10-20", "recur": {"freq": "weekly", "days": ["thu", "tue"]}})
    assert made.status_code == 201 and made.json()["recur"]["days"] == ["tue", "thu"]
    for wrong in ({"freq": "weekly", "days": ["someday"]}, {"freq": "weekly", "days": []}, {"freq": "daily", "days": ["mon"]}):
        bad = owner.post("/ui/api/goals", json={"title": "x", "horizon": "day", "date": "2026-10-20", "recur": wrong})
        assert bad.status_code == 422, wrong


# --- progress --------------------------------------------------------------------------------


def test_parent_progress_counts_occurrences_inside_its_period(conn):
    month = goals.create(conn, {"title": "October", "horizon": "month", "date": TODAY}, ME)[0]
    s = series(conn, title="Write a blogpost", horizon="week", d=date(2026, 9, 28), parent_id=month["id"])
    root = s["_series"]
    for d in ("2026-10-05", "2026-10-12"):
        goals.update(conn, recurrence.occurrence_id(root, d), {"done_date": TODAY}, ME)
    goals.update(conn, recurrence.occurrence_id(root, "2026-09-28"), {"done_date": TODAY}, ME)  # outside October
    goals.create(conn, {"title": "Plain child", "parent_id": month["id"]}, ME)
    assert goals.to_json(conn, goals.find(conn, month["id"]), TODAY)["progress"] == {"done": 2, "total": 5}  # 2/4 + 0/1
    kids = goals.children(conn, month["id"], TODAY)
    rep = next(k for k in kids if k.get("_series"))
    assert rep["id"] == recurrence.occurrence_id(root, "2026-10-19")  # the current one in October
    assert goals.to_json(conn, rep, TODAY)["in_parent"] == {"done": 2, "total": 4}


def test_a_life_parent_counts_the_current_occurrence_only(conn):
    life = goals.create(conn, {"title": "Be healthy", "horizon": "life"}, ME)[0]
    s = series(conn, title="Run", horizon="week", d=date(2026, 1, 5), parent_id=life["id"])
    goals.update(conn, recurrence.occurrence_id(s["_series"], "2026-10-19"), {"done_date": TODAY}, ME)
    assert goals.to_json(conn, goals.find(conn, life["id"]), TODAY)["progress"] == {"done": 1, "total": 1}
    assert goals.to_json(conn, goals.find(conn, life["id"]), date(2026, 10, 27))["progress"] == {"done": 0, "total": 1}


# --- HTTP ------------------------------------------------------------------------------------


def test_occurrence_ids_are_identical_across_restarts(settings):
    window = {"horizon": "day", "from": "2026-10-20", "to": "2026-11-20"}
    with TestClient(create_app(settings), base_url=BASE, headers={"Origin": BASE}) as c:
        _set_up_owner(c)
        made = c.post("/ui/api/goals", json={"title": "Daily", "horizon": "day", "date": "2026-10-20", "recur": {"freq": "daily"}}).json()
        first = [g["id"] for g in c.get("/ui/api/goals", params=window).json()["goals"]]
        session = (dict(c.cookies), dict(c.headers))
    with TestClient(create_app(settings), base_url=BASE, cookies=session[0], headers=session[1]) as c:  # a restarted server
        again = [g["id"] for g in c.get("/ui/api/goals", params=window).json()["goals"]]
    assert first == again and len(first) == 31 and made["id"] == first[0]


def _set_up_owner(c):
    token = setup_token(c.app)
    start = c.post("/ui/api/auth/setup/start", json={"token": token, "username": "owner", "password": PASSWORD})
    secret = pyotp.parse_uri(start.json()["totp_uri"]).secret
    finish = c.post("/ui/api/auth/setup/finish", json={"token": token, "code": pyotp.TOTP(secret).now()})
    c.headers["X-CSRF-Token"] = finish.json()["csrf_token"]


def test_recurrence_over_the_api(owner):
    made = owner.post("/ui/api/goals", json={"title": "Plan the week", "horizon": "week", "date": "2026-10-20", "recur": {"freq": "weekly"}})
    assert made.status_code == 201
    occ = made.json()
    assert (occ["recurring"], occ["occurrence_date"], occ["recur"]) == (True, "2026-10-19", {"freq": "weekly", "until": None, "anchor": "2026-10-19", "days": None})
    nxt = f"recurrence:{occ['series_id']}:2026-10-26"
    assert owner.patch(f"/ui/api/goals/{nxt}", json={"title": "Plan (short)"}).json()["title"] == "Plan (short)"
    assert owner.get(f"/ui/api/goals/{occ['id']}").json()["title"] == "Plan the week"
    assert owner.patch(f"/ui/api/goals/{nxt}", json={"title": "Plan v2", "apply": "following"}).json()["title"] == "Plan v2"
    assert owner.delete(f"/ui/api/goals/{nxt}").status_code == 204
    assert owner.get(f"/ui/api/goals/{nxt}").json()["skipped"] is True
    window = {"horizon": "week", "from": "2026-10-19", "to": "2026-11-09"}
    assert [g["occurrence_date"] for g in owner.get("/ui/api/goals", params=window).json()["goals"]] == ["2026-10-19", "2026-11-02"]
    assert len(owner.get("/ui/api/goals", params={**window, "skipped": "true"}).json()["goals"]) == 3
    assert owner.post(f"/ui/api/goals/{nxt}/restore").json()["skipped"] is False
    assert owner.delete(f"/ui/api/goals/{nxt}", params={"apply": "following"}).status_code == 204
    assert [g["occurrence_date"] for g in owner.get("/ui/api/goals", params=window).json()["goals"]] == ["2026-10-19"]
    bad = owner.post("/ui/api/goals", json={"title": "x", "horizon": "month", "date": "2026-10-20", "recur": {"freq": "weekly"}})
    assert bad.status_code == 422 and "can't repeat weekly" in bad.json()["error"]["message"]
    bad = owner.post("/ui/api/goals", json={"title": "x", "horizon": "week", "date": "2026-10-20", "recur": {"freq": "weekdays"}})
    assert bad.status_code == 422 and "can't repeat weekdays" in bad.json()["error"]["message"]


def test_a_huge_window_is_refused_rather_than_expanded(owner):
    owner.post("/ui/api/goals", json={"title": "Daily", "horizon": "day", "date": "2026-10-20", "recur": {"freq": "daily"}})
    r = owner.get("/ui/api/goals", params={"horizon": "day", "from": "2000-01-01", "to": "2100-01-01"})
    assert r.status_code == 422
