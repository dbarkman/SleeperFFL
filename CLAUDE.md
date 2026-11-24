# SleeperFFL — project context

Draft assistant and waiver-wire watcher for David's Sleeper fantasy football
league, on Sleeper's read-only HTTP API.

## The league

8 teams, snake draft, 15 rounds.
Full PPR (1.0/rec, 4pt pass TD, no bonuses). Starters are
QB/RB/RB/WR/WR/TE/FLEX/FLEX/K/DEF plus 5 bench. Rolling waiver priority (not
FAAB), 2-day clear. Playoffs start week 15. David is commissioner, roster 1.

The 8-team size matters everywhere: replacement level is much higher than in a
standard 12-team league, which is why the tool ranks by value over replacement
rather than raw projected points.

## Layout

| Module | Role |
|---|---|
| `api.py` | HTTP client, retry/backoff, both documented and undocumented hosts |
| `cache.py` | TTL disk cache, serves stale data when Sleeper is down |
| `config.py` | Environment configuration |
| `scoring.py` | Applies league `scoring_settings` to a stat line |
| `pool.py` | Merges player map + projections + schedule into `Player` records |
| `league.py` | League settings, managers, rosters, roster shape |
| `value.py` | Replacement level, VOR, ADP survival curve, roster need |
| `draft.py` | Snake math, live draft state, recommendations |
| `waivers.py` | Free-agent derivation, alert detection, watcher state |
| `weekly.py` | Weekly games and locks, best legal lineup, lineup moves, waiver-window drops |
| `notify.py` | ntfy push |
| `cli.py` | Typer CLI, rich output |

## Things that are easy to get wrong

* **The API is read-only.** No token exists because nothing can be written. The
  tool never makes a move; it only advises. Don't add "auto-draft" or
  "auto-claim" features — the endpoints do not exist.
* **Rolling waivers, not FAAB.** `waiver_type: 0`. Advice is framed as whether
  to burn waiver priority. `waiver_advice()` handles both, but this league is
  not a bidding league.
* **Bye weeks are not in the player map.** They are derived from the
  `/schedule` endpoint by finding each team's missing week.
* **Projections and ADP come from undocumented endpoints.** They work today but
  are unsupported. Anything reading them must degrade rather than crash.
* **`draft_order` is null until the commissioner sets it.** `resolve_my_slot`
  falls back to picks already made; `--slot` overrides for planning ahead.
* **Never cache `draft_picks`.** It is the live feed during a draft.
* **Sleeper asks for at most one `/players` call per day.** It is ~5MB. The
  cache TTL enforces this; do not bypass it.

## Weekly check (taking over for a week)

David is not a football person. He wants a decisive call — exact swaps, not
options — and usually sends a Sleeper screenshot asking "team ready?".

1. `uv run sleeperffl lineup --fresh` — his lineup with each game, byes,
   injuries and locks, the moves to make, and the opponent's lineup. Add
   `--week N` for another week. A finished week shows final points.
2. `uv run sleeperffl freeagents --fresh` — best pickups for the week. A player
   flagged WAIVERS was dropped inside the 2-day window, so adding him files a
   claim that resolves later. Never call that an instant pickup; a claim that
   resolves after his game has started is worthless for this week.
3. Compare the screenshot to the tool. Tell him each move as
   "start X over Y", the projected score against the opponent, and which
   questionable starters to recheck before kickoff.

Things that matter on game day:

* **Players lock at their own kickoff.** A locked player cannot move in or out,
  even if he gets hurt in the game. Thursday, Friday, and overseas morning games
  lock early.
* **Injury status in the weekly projection rows is fresher** than the players
  map (cached a day). The lineup command already prefers it.
* **Sleeper's raw projection still counts players ruled out.** The tool zeroes
  Out, IR, and Doubtful. Questionable players keep their projection; recheck
  them before kickoff.
* **The opponent can still change unlocked players.** Re-run before quoting their
  lineup, and treat their projection as a floor until their players lock.
* `--fresh` refetches only this week's projections and game status. Never
  delete the cache directory to get fresh data — that also refetches the 5MB
  `/players` map.

## Ranking model

`score = need_multiplier x (0.45 x VOR + 0.55 x max(VONA, 0))`

Hard rules layered on top: positions at their cap are filtered off the board
entirely (no third QB, no second kicker); when picks left no longer exceed
unfilled starting slots, only players who fill one are considered, because an
empty starting slot scores zero every week; K and DEF are suppressed until the
final rounds. When the score base is negative the need discount is mirrored
(`base x (2 - multiplier)`) so a discount can never make a player look better.

Validated by simulating the real draft against ADP-following opponents — see the
sim approach in git history. The engine wins that simulation comfortably, but it
is a heuristic, not an oracle.

## Conventions

* uv only, exact `==` pins, `uv.lock` committed.
* Tests with pytest, `respx` for HTTP mocking. Run `uv run pytest`.
* Deploy: watcher only, to web2 as a systemd timer. See `deploy/README.md`.
  The draft assistant runs locally.
