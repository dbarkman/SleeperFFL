from __future__ import annotations

from sleeperffl.cache import Cache
from sleeperffl.weekly import (
    Game,
    WeeklyPlayer,
    best_lineup,
    lineup_changes,
    projection_rows,
    recent_drops,
    starting_slots,
    week_games,
    weekly_player,
)

SLOTS = ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "FLEX", "K", "DEF"]
DAY = 24 * 60 * 60


def game(status="pre_game", away="AAA", home="BBB"):
    return Game(week=12, date="2026-11-29", away=away, home=home, status=status)


def player(pid, position, proj, *, status="pre_game", bye=False, injury=None, points=0.0):
    return WeeklyPlayer(
        player_id=pid,
        name=pid,
        position=position,
        team=None if bye else "AAA",
        injury_status=injury,
        projection=proj,
        game=None if bye else game(status),
        points=points,
    )


def roster(*players):
    return {p.player_id: p for p in players}


def base_roster(**overrides):
    players = {
        "qb": player("qb", "QB", 20),
        "rb1": player("rb1", "RB", 14),
        "rb2": player("rb2", "RB", 12),
        "wr1": player("wr1", "WR", 22),
        "wr2": player("wr2", "WR", 13),
        "te": player("te", "TE", 15),
        "flex1": player("flex1", "WR", 17),
        "flex2": player("flex2", "RB", 11),
        "k": player("k", "K", 7),
        "def": player("def", "DEF", 8),
    }
    players.update(overrides)
    return players


CURRENT = ["qb", "rb1", "rb2", "wr1", "wr2", "te", "flex1", "flex2", "k", "def"]


# --- games --------------------------------------------------------------------


def test_week_games_maps_both_teams_and_leaves_byes_out():
    schedule = [
        {"week": 12, "date": "2026-11-26", "away": "PHI", "home": "DAL", "status": "pre_game"},
        {"week": 11, "date": "2026-11-22", "away": "SEA", "home": "SF", "status": "complete"},
    ]
    games = week_games(schedule, 12)
    assert games["PHI"] is games["DAL"]
    assert games["DAL"].matchup == "PHI@DAL"
    assert "SEA" not in games  # SEA's only listed game is another week: bye in week 12


def test_game_locks_once_it_is_no_longer_pre_game():
    assert not game("pre_game").locked
    assert game("in_game").locked
    assert game("complete").locked


# --- expected points ------------------------------------------------------------


def test_bye_and_ruled_out_players_expect_zero_even_with_a_projection():
    assert player("a", "TE", 17, bye=True).expected == 0
    assert player("b", "TE", 17, injury="Out").expected == 0
    assert player("c", "TE", 17, injury="Doubtful").expected == 0
    assert player("d", "TE", 17, injury="Questionable").expected == 17


def test_outlook_uses_final_points_only_for_finished_games():
    assert player("a", "WR", 15, status="complete", points=4.9).outlook == 4.9
    assert player("b", "WR", 15, status="in_game", points=4.9).outlook == 15


def test_weekly_player_prefers_fresh_injury_status_over_players_map():
    players_map = {"p1": {"full_name": "Brock Bowers", "position": "TE", "team": "LV",
                          "injury_status": "Questionable"}}
    games = {"LV": game(away="LV")}
    built = weekly_player("p1", players_map, {"p1": 17.0}, games, injuries={"p1": "Out"})
    assert built.injury_status == "Out"
    assert built.expected == 0
    # A player cleared since the map was cached: fresh None wins over stale status.
    cleared = weekly_player("p1", players_map, {"p1": 17.0}, games, injuries={"p1": None})
    assert cleared.injury_status is None


def test_projection_rows_split_points_and_injuries():
    rows = [
        {"player_id": "p1", "stats": {"x": 2}, "player": {"injury_status": "Out"}},
        {"player_id": "p2", "stats": {"x": 3}},
        {"stats": {"x": 9}},
    ]
    points, injuries = projection_rows(rows, lambda stats: float(stats["x"]))
    assert points == {"p1": 2.0, "p2": 3.0}
    assert injuries == {"p1": "Out"}


# --- best lineup ----------------------------------------------------------------


def test_best_lineup_keeps_an_already_optimal_lineup():
    players = base_roster(bench=player("bench", "RB", 5))
    best = best_lineup(SLOTS, CURRENT, players)
    assert set(best) == set(CURRENT)
    assert lineup_changes(SLOTS, CURRENT, best, players) == []


def test_bench_star_goes_into_flex_over_a_weaker_flex():
    # The Smith-Njigba case: a WR on the bench beats the FLEX WR.
    players = base_roster(star=player("star", "WR", 24))
    best = best_lineup(SLOTS, CURRENT, players)
    assert "star" in best
    assert "flex2" not in best
    changes = lineup_changes(SLOTS, CURRENT, best, players)
    assert [(c.start.player_id, c.bench.player_id) for c in changes] == [("star", "flex2")]


def test_ruled_out_starter_is_replaced_by_a_same_position_backup():
    players = base_roster(
        te=player("te", "TE", 17, injury="Out"),
        backup=player("backup", "TE", 7),
    )
    best = best_lineup(SLOTS, CURRENT, players)
    assert best[SLOTS.index("TE")] == "backup"
    changes = lineup_changes(SLOTS, CURRENT, best, players)
    assert len(changes) == 1
    assert changes[0].start.player_id == "backup"
    assert changes[0].bench.player_id == "te"


def test_bye_starter_is_benched_even_for_a_small_gain():
    players = base_roster(
        k=player("k", "K", 7, bye=True),
        k2=player("k2", "K", 0.2),
    )
    best = best_lineup(SLOTS, CURRENT, players)
    changes = lineup_changes(SLOTS, CURRENT, best, players)
    assert [(c.start.player_id, c.bench.player_id) for c in changes] == [("k2", "k")]


def test_tiny_gains_are_not_worth_a_move():
    players = base_roster(close=player("close", "RB", 11.3))  # beats flex2 (11) by 0.3
    best = best_lineup(SLOTS, CURRENT, players)
    assert lineup_changes(SLOTS, CURRENT, best, players, min_gain=0.5) == []


def test_locked_starter_stays_even_when_ruled_out():
    players = base_roster(
        qb=player("qb", "QB", 20, status="in_game", injury="Out"),
        qb2=player("qb2", "QB", 18),
    )
    best = best_lineup(SLOTS, CURRENT, players)
    assert best[0] == "qb"
    assert "qb2" not in best


def test_locked_bench_player_is_never_suggested():
    players = base_roster(played=player("played", "WR", 30, status="complete"))
    best = best_lineup(SLOTS, CURRENT, players)
    assert "played" not in best


def test_empty_slot_is_filled_from_the_bench():
    current = list(CURRENT)
    current[SLOTS.index("K")] = "0"
    players = base_roster(k=player("k", "K", 7))
    best = best_lineup(SLOTS, current, players)
    assert best[SLOTS.index("K")] == "k"
    changes = lineup_changes(SLOTS, current, best, players)
    assert [(c.start.player_id, c.bench) for c in changes] == [("k", None)]


def test_starting_slots_drop_bench_and_ir():
    assert starting_slots(SLOTS + ["BN", "BN", "IR"]) == SLOTS


# --- waivers ---------------------------------------------------------------------


def test_recent_drops_inside_the_window_are_on_waivers():
    now = 10 * DAY
    transactions = [
        {"status": "complete", "status_updated": (now - DAY) * 1000, "drops": {"fresh": 3}},
        {"status": "complete", "status_updated": (now - 3 * DAY) * 1000, "drops": {"old": 3}},
        {"status": "failed", "status_updated": now * 1000, "drops": {"failed": 3}},
        {"status": "complete", "status_updated": now * 1000, "drops": None},
    ]
    drops = recent_drops(transactions, now, clear_days=2)
    assert set(drops) == {"fresh"}


def test_recent_drops_with_no_waiver_period_is_empty():
    now = 10 * DAY
    transactions = [{"status": "complete", "status_updated": now * 1000, "drops": {"p": 1}}]
    assert recent_drops(transactions, now + 1, clear_days=0) == {}


# --- cache ------------------------------------------------------------------------


def test_cache_forget_drops_one_key(tmp_path):
    cache = Cache(tmp_path)
    cache.set("a", [1])
    cache.set("b", [2])
    cache.forget("a")
    cache.forget("missing")  # no error
    assert cache.get("a", ttl=60) is None
    assert cache.get("b", ttl=60) == [2]
