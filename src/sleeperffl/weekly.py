"""Weekly start/sit: games, locks, the best legal lineup, and the free-agent wire.

Everything here is pure — the CLI fetches from Sleeper and hands the raw rows in.
That keeps the lineup logic testable without HTTP mocks.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .league import BENCH_SLOTS, flex_eligible

# Statuses that mean a player will not score this week. Sleeper's weekly
# projection often still carries full points for these, so it cannot be trusted.
NOT_PLAYING = frozenset({"Out", "IR", "Doubtful", "Suspended", "PUP", "NA", "COV", "Inactive"})

SECONDS_PER_DAY = 24 * 60 * 60


@dataclass(frozen=True)
class Game:
    week: int
    date: str
    away: str
    home: str
    status: str

    @property
    def matchup(self) -> str:
        return f"{self.away}@{self.home}"

    @property
    def locked(self) -> bool:
        """True once kickoff has passed. Locked players cannot move in or out."""
        return self.status != "pre_game"


@dataclass
class WeeklyPlayer:
    player_id: str
    name: str
    position: str
    team: str | None
    injury_status: str | None
    projection: float
    game: Game | None
    points: float = 0.0

    @property
    def on_bye(self) -> bool:
        return self.game is None

    @property
    def ruled_out(self) -> bool:
        return self.injury_status in NOT_PLAYING

    @property
    def locked(self) -> bool:
        return self.game is not None and self.game.locked

    @property
    def expected(self) -> float:
        """Projection after zeroing byes and players ruled out."""
        if self.on_bye or self.ruled_out:
            return 0.0
        return self.projection

    @property
    def outlook(self) -> float:
        """Final points once the game is over, otherwise the expected projection."""
        if self.game is not None and self.game.status == "complete":
            return self.points
        return self.expected

    @property
    def flags(self) -> list[str]:
        out = []
        if self.on_bye:
            out.append("BYE")
        if self.injury_status:
            out.append(self.injury_status)
        if self.locked:
            out.append("locked")
        return out


def week_games(schedule: Iterable[Mapping[str, Any]], week: int) -> dict[str, Game]:
    """Team abbreviation -> its game this week. Teams on bye are absent."""
    games: dict[str, Game] = {}
    for row in schedule:
        if int(row.get("week") or 0) != week:
            continue
        game = Game(
            week=week,
            date=str(row.get("date") or ""),
            away=row.get("away") or "",
            home=row.get("home") or "",
            status=row.get("status") or "pre_game",
        )
        games[game.away] = game
        games[game.home] = game
    return games


def weekly_player(
    player_id: str,
    players_map: Mapping[str, Mapping[str, Any]],
    projections: Mapping[str, float],
    games: Mapping[str, Game],
    points: Mapping[str, float] | None = None,
    injuries: Mapping[str, str | None] | None = None,
) -> WeeklyPlayer:
    """``injuries`` overrides the players map, which is cached for a day."""
    meta = players_map.get(player_id) or {}
    team = meta.get("team")
    name = meta.get("full_name") or (
        f"{meta.get('first_name', '')} {meta.get('last_name', '')}".strip() or player_id
    )
    return WeeklyPlayer(
        player_id=player_id,
        name=name,
        position=meta.get("position") or "",
        team=team,
        injury_status=(injuries or {}).get(player_id, meta.get("injury_status")),
        projection=projections.get(player_id, 0.0),
        game=games.get(team) if team else None,
        points=float((points or {}).get(player_id) or 0.0),
    )


def projection_rows(
    rows: Iterable[Mapping[str, Any]], scorer: Any
) -> tuple[dict[str, float], dict[str, str | None]]:
    """Split weekly projection rows into points and current injury status.

    Each row embeds the player's latest injury status, refreshed with the
    projections (hourly) rather than with the day-old players map.
    """
    points: dict[str, float] = {}
    injuries: dict[str, str | None] = {}
    for row in rows:
        player_id = row.get("player_id")
        if not player_id:
            continue
        points[player_id] = scorer(row.get("stats"))
        if isinstance(row.get("player"), Mapping):
            injuries[player_id] = row["player"].get("injury_status")
    return points, injuries


def _fits(slot: str, position: str) -> bool:
    return position == slot or position in flex_eligible(slot)


def best_lineup(
    slots: list[str],
    current: list[str],
    players: Mapping[str, WeeklyPlayer],
) -> list[str | None]:
    """The highest-expected legal lineup, respecting game locks.

    ``slots`` is the league's starting-slot list and ``current`` is the matching
    starter list (same order). A locked starter keeps its slot. A locked bench
    player cannot be brought in. Dedicated slots are filled before flex slots,
    which is optimal here because every flex slot accepts a superset of the
    positions a dedicated slot does.
    """
    result: list[str | None] = [None] * len(slots)
    used: set[str] = set()

    for index, player_id in enumerate(current):
        player = players.get(player_id) if player_id else None
        if player and player.locked:
            result[index] = player_id
            used.add(player_id)

    available = sorted(
        (p for p in players.values() if p.player_id not in used and not p.locked),
        key=lambda p: p.expected,
        reverse=True,
    )

    order = [i for i, s in enumerate(slots) if not flex_eligible(s)]
    order += [i for i, s in enumerate(slots) if flex_eligible(s)]
    for index in order:
        if result[index] is not None:
            continue
        for player in available:
            if player.player_id in used or not _fits(slots[index], player.position):
                continue
            result[index] = player.player_id
            used.add(player.player_id)
            break
    return result


@dataclass
class Change:
    slot: str
    start: WeeklyPlayer | None
    bench: WeeklyPlayer | None


def lineup_changes(
    slots: list[str],
    current: list[str],
    best: list[str | None],
    players: Mapping[str, WeeklyPlayer],
    min_gain: float = 0.5,
) -> list[Change]:
    """Slot-by-slot moves from the current lineup to ``best``.

    Pure reshuffles (the same starters in different slots) produce no change.
    Swaps that gain less than ``min_gain`` points are dropped as noise, unless
    the outgoing starter is on bye or ruled out.
    """
    # Sleeper marks an empty starting slot as "0"; anything not on the roster is empty.
    current_set = {pid for pid in current if pid in players}
    best_set = {pid for pid in best if pid}
    incoming = [pid for pid in best if pid and pid not in current_set]
    outgoing = [pid for pid in current if pid in players and pid not in best_set]

    changes: list[Change] = []
    for pid_in in incoming:
        slot = slots[best.index(pid_in)]
        player_in = players[pid_in]
        candidates = [pid for pid in outgoing if _fits(slot, players[pid].position)] or outgoing
        pid_out = candidates[0] if candidates else None
        player_out = players.get(pid_out) if pid_out else None
        if player_out is not None:
            outgoing.remove(pid_out)
            gain = player_in.expected - player_out.expected
            dead = player_out.on_bye or player_out.ruled_out
            if gain < min_gain and not dead:
                continue
        changes.append(Change(slot=slot, start=player_in, bench=player_out))
    return changes


def recent_drops(
    transactions: Iterable[Mapping[str, Any]], now: float, clear_days: int | None
) -> dict[str, float]:
    """player_id -> drop time (epoch seconds) for drops still inside the waiver window.

    A player dropped within ``clear_days`` is on waivers: adding him files a
    claim that resolves later instead of an instant pickup.
    """
    window = (clear_days or 0) * SECONDS_PER_DAY
    drops: dict[str, float] = {}
    for txn in transactions:
        if txn.get("status") != "complete":
            continue
        stamp = (txn.get("status_updated") or txn.get("created") or 0) / 1000
        if now - stamp > window:
            continue
        for player_id in (txn.get("drops") or {}):
            drops[player_id] = max(stamp, drops.get(player_id, 0.0))
    return drops


def starting_slots(roster_positions: Iterable[str]) -> list[str]:
    return [slot for slot in roster_positions if slot not in BENCH_SLOTS]
