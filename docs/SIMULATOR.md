# Outcome simulator

Test takeover strategies against a snapshot of real data before spending a week on one, and let the model get more accurate as your squadron plays.

## What it is, honestly

Frontier does not publish the BGS formula. The simulator is a Monte Carlo model built from community observations: it plays each strategy out hundreds of times with random background traffic and reports how often it worked, how long it took and how visible it was. All its constants live in one model file, and the learning step rewrites them from your own logged work and the influence changes you actually saw.

Use it to **compare strategies on the same scenario**. Trust the ranking more than the exact day counts, especially before it has learned from real data.

## Quick start

```
python skills/elite-territory/scripts/ed_territory.py scenario Gongali
python skills/elite-territory/scripts/ed_territory.py simulate <path printed above>
```

Or in one go, straight from live data: `simulate Gongali`. In game, ask "simulate this system" or "run the simulator on Gongali".

Example output:

```
Gongali: 400 runs x 30 days, budget 18 units/day, model trained on 0 observations.
  1. direct: 92% success, median 13 days, footprint 8.38/day
  2. dilution: 85% success, median 19 days, footprint 6.55/day
  ...
Backing: TerraLight Industries.
```

- **success**: share of runs where the goal was reached within the horizon.
- **median days**: among successful runs.
- **footprint**: how visible the campaign is per day. Negative actions weigh most, then combat, then sheer volume.
- **real a/b**: shown once real results exist for that strategy (see learning below).
- **Backing**: the faction the strategy works for. If our faction is not in the system, the simulator backs the strongest other faction that owns a station.

Ranking score = blended success chance minus a footprint penalty, so a quiet strategy that almost always works can beat a loud one that is slightly faster.

## Commands

| Command | What it does |
|---|---|
| `scenario [SYSTEM] [-o FILE] [--goal flip\|unseat] [--commanders N] [--hours H]` | Export a scenario JSON from live data (journal if you are there, else EDSM, plus EDSM station ownership and population). Saved under `scenarios/` in the data folder unless `-o` is given. |
| `simulate [FILE or SYSTEM] [--strategies a,b,file.json] [--days 30] [--runs 400] [--budget U] [--seed N] [--json]` | Run strategies against a scenario. |
| `strategies` | List the built-in strategies. |
| `calibrate` | Refit the model from collected observations. |
| `outcome SYSTEM STRATEGY success\|fail [--days N]` | Record a real campaign result. |
| `learnings` | What the model has learned so far. |
| `campaign --strategy NAME` | Say which strategy the squadron is running now. |

## Scenario file

You can edit any value to try what-ifs: more commanders, a different conflict type, the target losing a station.

```json
{
  "format": "ed-territory-scenario/1",
  "system": "Gongali",
  "population": 6957,
  "controlling_faction": "Lords of Mirdhr",
  "factions": [
    {"name": "Lords of Mirdhr", "influence": 60.44, "government": "Feudal",
     "allegiance": "Independent", "states": ["CivilUnrest"], "assets": 4},
    {"name": "TerraLight Industries", "influence": 11.2, "government": "Corporate",
     "allegiance": "Federation", "states": [], "assets": 1}
  ],
  "campaign": {"our_faction": "TerraLight Industries", "target_faction": "Lords of Mirdhr", "goal": "flip"},
  "squadron": {"commanders": 3, "hours_per_day": 1.5, "units_per_hour": 4.0},
  "overrides": {"conflict_types": {"Lords of Mirdhr|TerraLight Industries": "election"}}
}
```

- **assets**: stations and settlements each faction owns. Only factions with assets can fight conflicts.
- **goal**: `flip` means our faction takes control. `unseat` means anyone but the target controls it.
- **squadron**: daily effort budget = commanders x hours x units per hour. One unit is about one mission with a single + influence reward.
- **overrides.conflict_types**: force the conflict type for a pair (names sorted alphabetically, joined by `|`). Without it the type is drawn at random using the model's weights.

## Strategy file

Built-in strategies cover the common plans. Write your own as JSON and pass the path to `--strategies`. See `examples/strategies/slow_dilute_then_strike.json`.

```json
{
  "name": "slow_dilute_then_strike",
  "description": "Ten quiet days diluting, then a full push.",
  "phases": [
    {"until_day": 10, "budget_factor": 0.6,
     "alloc": {"ours": 0.4, "rival1": 0.3, "rival2": 0.3},
     "conflict_mode": "noncombat"},
    {"alloc": {"ours": 1.0}, "conflict_mode": "match"}
  ]
}
```

- **phases** run in order; a phase lasts until `until_day` (the last phase runs to the end).
- **alloc** splits the day's effort. Roles: `ours`, `rival1` and `rival2` (the two strongest factions other than ours and the target, recalculated daily), or an exact faction name.
- **negative_target**: share of effort spent against the target (mission failures, loss trades, settlement crimes). Costs footprint fast.
- **budget_factor**: multiply the day's effort. Above 1.5 counts as a visible spike.
- **conflict_mode**: what the squadron does during a conflict involving our faction. `match` fights whatever comes up, `noncombat` only helps in elections, `combat` only helps in wars and civil wars.

## How a simulated day works

- Each faction not frozen in a conflict gains influence from the effort aimed at it: effort x influence per unit x population scale. Small systems move more.
- The target's own supporters add a little each day, and every faction gets random noise for other players' traffic.
- Influence is renormalised to 100%.
- Two factions with stations that are within the conflict gap (5 points), or one that has overtaken the controller, go to a conflict after a pending day. Their influence is frozen while it runs.
- Each conflict day is won by whichever side puts in more of the right kind of effort, with a margin. First to 4 days wins, up to 7 days. The winner takes a station, and the loser loses influence. Losing the main station can hand over control.
- Factions under 2.5% with no stations retreat after 5 days.

## How it learns

The simulator gets better from three sources, all automatic once you play with the plugin installed:

- **Work logs.** Every piece of BGS work is logged with its raw size and the tick it happened in:
  - Missions: the + count per faction, signed by the journal's `Trend` (a Down trend counts against that faction), and filed under the system each effect lands in, which can differ from where the mission was handed in. Failed and abandoned missions count -1 for the giver. Election and war missions with no influence are marked as conflict work.
  - Trade: sale profit with its demand bracket, purchases with their stock bracket, and black market profit counted against the station's faction.
  - Bounties: credits per faction, at half effect when cashed at a fleet carrier. Combat bonds and conflict zone wins are kept as conflict work and do not count toward influence.
  - Murders count -1 against the victim's faction.
  - Data and organic sales: the credits involved.
- **Observations.** Each time `changes` runs (say "what changed?" or schedule it after the tick), it pairs the work logged in each target system with the influence change that actually happened, and saves that to `observations.jsonl`. With tick stamps it pairs exactly: work done from the previous check's tick up to the latest tick, because influence only moves at the tick. If no tick passed between two checks, nothing is recorded. Older entries without a stamp fall back to the time of the last check. The tick time comes from tick.edcd.io and is refreshed every five minutes while COVAS:NEXT runs.
- **Calibration.** `calibrate` refits how much influence one unit of effort is worth, and how much systems drift on their own, from those observations. It blends them with the starting values so a few odd days cannot swing the model, and gives the same answer however often you run it. Days during a conflict are left out, because influence is frozen then.
- **Real outcomes.** Set the strategy you are running (`campaign --strategy dilution`, or say "we're running dilution"). When `changes` sees a target system flip to our faction, it records a win for that strategy automatically. Record failures yourself with `outcome`. Future rankings blend real results with the simulated chance, so strategies that keep working in your part of the galaxy rise.

`learnings` shows the current model values, how many observations and simulations exist, the real win record per strategy and which strategies the simulator ranks best most often.

## Files

All in the campaign data folder (`%APPDATA%\com.covas-next.ui\plugin_data\EDTerritory`, or `~/.ed-territory` without COVAS:NEXT):

| File | Contents |
|---|---|
| `scenarios/*.json` | Exported scenarios |
| `model.json` | Model constants, rewritten by `calibrate` |
| `observations.jsonl` | Effort vs observed influence change |
| `outcomes.jsonl` | Real campaign results |
| `sim_history.jsonl` | Summary of every simulation |

Each player learns from their own data. To pool learning across the squadron, combine everyone's `observations.jsonl` and `outcomes.jsonl` into one folder and run `calibrate`.

## Limits

- Single-system model. Region plans are one scenario per system.
- Powerplay is not simulated, only the BGS.
- Conflict types, stake choice and the day-win rule are approximations.
- Before calibration the effort-to-influence rate is a guess. Expect the first week's day counts to be rough.
