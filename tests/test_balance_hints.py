"""Balancing hints from what was learned: a ranking of the rooms' radiators and a careful hint each (plan Abgleich §4)."""

from __future__ import annotations

from custom_components.thriftherm.engines import balance_hints as bh


def _room(key, reserve=40.0, *, episodes=6, cool_episodes=6, cool_k=0.03, line_k=1.0, direct=False, full=None,
          rough=None, flow_known=True, heat_pump=False, lag_share=None, at_max=False):
    return bh.RoomFacts(
        key=key, episodes=episodes, reserve_k=None if reserve is None else (reserve, flow_known), rough=rough,
        cool_k=cool_k, cool_episodes=cool_episodes, line_k=line_k, direct=direct, valve_full_share=full,
        heat_pump=heat_pump, lag_share=lag_share, at_max=at_max,
    )


def _by_room(rooms):
    return {row["room"]: row for row in bh.hints(rooms)["rooms"]}


def test_the_rooms_are_ranked_by_their_reserve_weakest_first():
    rows = bh.hints([_room("a", 40.0), _room("b", 25.0), _room("c", 45.0)])["rooms"]
    assert [r["room"] for r in rows] == ["b", "a", "c"]
    assert [r["rank"] for r in rows] == [1, 2, 3]
    assert rows[0]["measure"] == "reserve_k" and rows[0]["value"] == 25.0


def test_a_weak_radiator_with_a_high_line_gets_the_hint_to_look_at_it():
    rows = _by_room([_room("a", 40.0), _room("b", 25.0, line_k=6.0), _room("c", 42.0, line_k=1.0)])
    assert rows["b"]["tip"] == "radiator_weak" and rows["b"]["line_above_k"] == 5.0
    assert rows["a"]["tip"] == "fits" and rows["c"]["tip"] == "fits"


def test_a_room_losing_much_heat_is_told_so_when_its_radiator_is_fine():
    rows = _by_room([_room("a"), _room("b", cool_k=0.06), _room("c")])
    assert rows["b"]["tip"] == "loses_heat"


def test_a_room_needing_far_less_may_be_throttled_and_thriftherm_does_so_at_its_own_valves():
    rows = _by_room([_room("a", 30.0), _room("b", 70.0), _room("c", 32.0), _room("d", 75.0, direct=True)])
    assert rows["b"]["tip"] == "needs_little"
    assert rows["d"]["tip"] == "needs_little_direct"


def test_too_few_episodes_say_how_many_are_there_and_no_ranking_below_three_rooms():
    rows = _by_room([_room("a"), _room("b", episodes=3), _room("c")])
    assert rows["b"] == {"room": "b", "tip": "too_few_data", "episodes": 3, "needed": bh.MIN_EPISODES}
    assert all(r.get("rank") is None for r in rows.values())  # two rated rooms are too few to compare


def test_without_a_cool_down_the_rough_quotient_ranks_and_is_marked_so():
    rooms = [_room(k, None, cool_episodes=0, cool_k=None, rough=r) for k, r in (("a", 0.05), ("b", 0.02), ("c", 0.06))]
    rows = bh.hints(rooms)["rooms"]
    assert rows[0]["room"] == "b" and rows[0]["measure"] == "rate_per_k_rough"


def test_a_reserve_without_known_flows_is_marked_and_rooms_with_a_heat_pump_say_so():
    rows = _by_room([_room("a", flow_known=False), _room("b", heat_pump=True), _room("c")])
    assert rows["a"]["measure"] == "reserve_k_flow_unknown"
    assert rows["b"]["heat_pump_too"] is True and "heat_pump_too" not in rows["c"]


def test_the_note_on_other_heat_sources_is_always_there():
    assert bh.hints([])["note"] == "other_heat_sources"
    assert bh.hints([_room("a")])["note"] == "other_heat_sources"


def test_one_room_with_a_reserve_shows_it_unranked_rather_than_nothing():
    rows = _by_room([_room("a"), _room("b", None, cool_k=None, cool_episodes=0, rough=None)])
    assert rows["a"]["measure"] == "reserve_k" and rows["a"]["tip"] == "fits" and "rank" not in rows["a"]


def test_a_room_behind_often_with_the_flow_at_its_maximum_has_a_radiator_too_small():
    rows = _by_room([_room("a"), _room("b", lag_share=0.5, at_max=True, episodes=2), _room("c")])
    assert rows["b"]["tip"] == "too_small_at_max" and rows["b"]["lag_share"] == 0.5  # told even before it is judged


def test_a_room_behind_often_with_a_line_hardly_raised_says_its_learning_is_held_back():
    rows = _by_room([_room("a", line_k=6.0), _room("b", line_k=0.0, lag_share=0.5), _room("c", line_k=5.0)])
    assert rows["b"]["tip"] == "lags_often"
    rows = _by_room([_room("a"), _room("b", lag_share=0.1), _room("c")])
    assert rows["b"]["tip"] == "fits"


def test_with_too_few_reserves_every_room_with_the_rough_quotient_is_ranked_by_it():
    """Review 27.11.: two rooms with a reserve and four without stood as "too few data" although they had the quotient."""
    rooms = [_room(k, 40.0, rough=0.05) for k in ("a", "b")]
    rooms += [_room(k, None, cool_k=None, cool_episodes=0, rough=r) for k, r in (("c", 0.02), ("d", 0.06), ("e", 0.05))]
    rows = _by_room(rooms)
    assert {r["measure"] for r in rows.values()} == {"rate_per_k_rough"} and rows["c"]["rank"] == 1


def test_a_room_judged_without_its_cool_downs_says_what_is_missing():
    rooms = [_room("a"), _room("b"), _room("c"), _room("d", cool_episodes=2)]
    assert _by_room(rooms)["d"] == {"room": "d", "tip": "too_few_data", "episodes": 6, "needed": 5, "missing": "cool_downs"}
