# Outcome simulator

Test takeover strategies against a snapshot of real data before spending a week on one, check the odds of a Powerplay goal over the next few weeks, and let both models get more accurate as your squadron plays.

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
| `scenario [SYSTEM] [-o FILE] [--goal flip\|unseat] [--commanders N] [--hours H] [--rate U]` | Export a scenario JSON (journal if you are there, else EDSM; station ownership and services from your own docking and EDSM). Saved under `scenarios/` in the data folder unless `-o` is given. `--rate` sets work units per commander hour; left out, the measured rate is used once there is enough logged play. |
| `simulate [FILE or SYSTEM] [--strategies a,b,file.json] [--days 30] [--runs 400] [--budget U] [--seed N] [--json]` | Run strategies against a scenario. |
| `powerplay [SYSTEM] [--goal hold\|fortify\|stronghold\|acquire\|undermine] [--commanders N] [--hours H] [--merits M] [--weeks 4] [--runs 400] [--seed N] [--json]` | Simulate Powerplay weeks for a system. See Powerplay below. |
| `rates` | What the squadron really does per hour, measured from the work log. |
| `pp-learning [feed\|squadron]` | Whether the Powerplay model also learns from the live feed (`feed`) or only from your own and teammates' jumps (`squadron`, the default). No argument shows the current setting. |
| `strategies` | List the built-in strategies. |
| `calibrate` | Refit the model from collected observations. |
| `outcome SYSTEM STRATEGY success\|fail [--days N]` | Record a real campaign result. |
| `learnings` | What the model has learned so far. |
| `campaign --strategy NAME` | Say which strategy the squadron is running now. |

## Scenario file

You can edit any value to try what-ifs: more commanders, a different conflict type, the target losing a station.

```json
{
  "format": "ed-territory-scenario/2",
  "system": "Gongali",
  "population": 6957,
  "controlling_faction": "Lords of Mirdhr",
  "factions": [
    {"name": "Lords of Mirdhr", "influence": 60.44, "government": "Feudal",
     "allegiance": "Independent", "states": ["CivilUnrest"], "pending": [], "assets": 4,
     "services": {"market": 3, "cartographics": 2, "genomics": 0}},
    {"name": "TerraLight Industries", "influence": 11.2, "government": "Corporate",
     "allegiance": "Federation", "states": [], "pending": ["Boom"], "assets": 1,
     "services": {"market": 1, "cartographics": 0, "genomics": 0}}
  ],
  "conflicts": [
    {"pair": ["Lords of Mirdhr", "TerraLight Industries"], "type": "election",
     "status": "active", "won": [1, 0], "stakes": ["Mirdhr Port", ""]}
  ],
  "stations_source": "EDSM and your docking (5 stations)",
  "campaign": {"our_faction": "TerraLight Industries", "target_faction": "Lords of Mirdhr", "goal": "flip"},
  "squadron": {"commanders": 3, "hours_per_day": 1.5, "units_per_hour": 5.2,
               "activity_mix": {"missions": 0.6, "trade": 0.25, "bounties": 0.15},
               "measured": true, "measured_hours": 11.5},
  "overrides": {"conflict_types": {"Lords of Mirdhr|TerraLight Industries": "election"}}
}
```

- **assets**: stations and settlements each faction owns. Only factions with assets can fight conflicts. Where you have docked, the count comes from your own journal; elsewhere from EDSM. Fleet carriers are left out.
- **services**: how many of the faction's stations have a market, Universal Cartographics and Vista Genomics. Trade, exploration data and organic data only help the faction that owns the station they are sold at, so a faction with no market cannot be helped by trade. `null` means unknown, and then nothing is ruled out.
- **states** and **pending**: active and pending states. Old version 1 scenarios still load.
- **conflicts**: wars and elections already running or pending, with the days won so far and what is at stake. They play out from the current score instead of starting fresh.
- **goal**: `flip` means our faction takes control. `unseat` means anyone but the target controls it.
- **squadron**: daily effort budget = commanders x hours x units per hour. One unit is about one mission with a single + influence reward. `activity_mix` is how that time splits between kinds of work. Both are measured from your work log once it holds 3 hours of play (`measured_min_hours`); until then the defaults are 4 units an hour, and half missions, a fifth trade, a fifth data and a tenth bounties.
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

- Each faction not frozen in a conflict gains influence from the effort aimed at it: effort x influence per unit x population scale x work factor. Small systems move more.
- **Work factor** comes from the activity mix: each kind of work is weighted by its learned value and by the faction's states (Boom makes trade count 1.5 times, Lockdown nearly stops everything; the full table is `state_effects` in `model.json`). Work the faction cannot receive, such as trade for a faction with no market, is switched to other work at 70% efficiency.
- **States** run for 3 to 8 days (the time left on a real state is unknown, so it is drawn). Pending states become active after a day. A faction over 75% goes into Expansion for 6 days.
- The target's own supporters add a little each day, and every faction gets random noise for other players' traffic.
- Influence is renormalised to 100%.
- Two factions with stations that are within the conflict gap (5 points), or one that has overtaken the controller, go to a conflict after a pending day. Their influence is frozen while it runs. Several conflicts can run at once, but a faction is only ever in one.
- **Conflict type** is drawn from the model's weights, adjusted by community rules: Anarchy factions do not get elections, two factions of the same allegiance are twice as likely to get a civil war, and different allegiances twice as likely to get a war. An `overrides.conflict_types` entry always wins.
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

- **Per-activity values.** Each observation also stores how much of the work was missions, trade, data, organic data, bounties, black market, purchases and crime. Once an activity has at least 5 observations, calibration fits how much one unit of it really moves influence compared with a mission unit (a ridge regression pulled toward 1.0, so a handful of days cannot swing it, and kept between 0.2 and 3).
- **Measured rates.** The work log is split into sessions per commander (a gap of more than 45 minutes starts a new one). That gives real units per hour, the activity mix, missions per hour, the average + per mission and, from Powerplay merit events, merits per hour. `rates` prints them.
- **Station records.** Every time you dock, the station's owner and services are saved, so scenarios know exactly which faction can be helped by which work there, even where EDSM is out of date.

`learnings` shows the current model values, how many observations and simulations exist, the real win record per strategy and which strategies the simulator ranks best most often.

## Powerplay

`powerplay [SYSTEM]` (or "simulate Powerplay" in game, or the Powerplay section of the dashboard) plays the next few Powerplay weeks for a system hundreds of times.

Where the starting numbers come from, best first:

- your journal, if you are in the system;
- the latest jump there by you or a teammate in a squadron campaign;
- the live galaxy feed. The result then says the start is unverified player reports.

What it models:

- **States.** Exploited, Fortified and Stronghold. Each week, net merits (reinforcement minus undermining) move the control progress bar. Reaching the top of the band moves the system up a state; dropping below the bottom moves it down, and losing Exploited loses the system.
- **Acquisition.** For unclaimed systems, each power's acquisition progress moves with its merits. At the end of the week the leader at or above 100% takes the system.
- **Weeks.** A Powerplay week starts on Thursday at 07:00 UTC. The rest of this week uses this week's totals so far, scaled up by how far into the week the reading is. Later weeks use the other players' weekly pace, blended with earlier weeks seen in your squadron's jumps (and in the feed, when feed learning is on), with random spread.
- **Your squadron.** Commanders x hours a day x merits per hour (measured from your merit events once there are 3 hours of them, else 1,500), aimed at the goal.
- **Goals.** `hold` keeps it, `fortify` reaches Fortified, `stronghold` reaches Stronghold, `acquire` takes it for your power, `undermine` knocks it down a state or out. Left out, the goal is picked: fortify (or hold at Stronghold) for your own power's systems, undermine for another power's, acquire for unclaimed ones.

The result gives the chance of the goal within the horizon, the median number of weeks, the merits the squadron adds each week, other players' pace and how many merits are still needed this week.

**How it learns.** How far one merit moves the progress bar depends on the state. Calibration takes pairs of readings of the same system in the same week and state, takes the median slope per state, and pulls it toward the starting guess.

Where those readings come from is a setting:

- **Your squadron only** (the default). Your own jumps, and in a squadron campaign your teammates' jumps too: each jump's Powerplay numbers are shared with the squadron. Every reading came from the game on a squadron member's PC. The catch is speed: it needs two readings of the same system in the same week, so it can take several weeks of play to learn much.
- **Also the live feed.** Adds the feed's history of every system other players' uploaders report. It learns within days instead of weeks. The catch is trust: anyone can send reports to the feed, and nothing proves they came from the game. One odd report barely moves a median, but someone sending fake reports for weeks could skew your Powerplay odds. It still only learns rates and pace, never a result.

Change it with the checkbox at the bottom of the dashboard's Powerplay section, or `pp-learning feed` and `pp-learning squadron`. Every change relearns from scratch, so turning the feed off keeps nothing that was learned from it. The setting is per player: it is stored in your own `model.json`.

There are no Powerplay missions in the journal or the feed to model; merits come from the activities the game already rewards.

## Files

All in the campaign data folder (`%APPDATA%\com.covas-next.ui\plugin_data\EDTerritory`, or `~/.ed-territory` without COVAS:NEXT):

| File | Contents |
|---|---|
| `scenarios/*.json` | Exported scenarios |
| `model.json` | Model constants, rewritten by `calibrate` |
| `observations.jsonl` | Effort vs observed influence change |
| `outcomes.jsonl` | Real campaign results |
| `sim_history.jsonl` | Summary of every simulation |
| `stations.json` | Owner and services of every station you docked at |
| `pp_seen.json` | Powerplay readings from your own jumps |
| `merits_log.json` | Merits earned, for merits per hour |

Each player learns from their own data. To pool learning across the squadron, combine everyone's `observations.jsonl` and `outcomes.jsonl` into one folder and run `calibrate`.

## Limits

- Single-system model. Region plans are one scenario per system.
- Powerplay uses the published state ladder but guessed merit rates until calibration has data. It does not model other powers reacting to your squadron.
- State effects are community estimates until edited in `model.json`.
- Conflict types, stake choice and the day-win rule are approximations.
- Before calibration the effort-to-influence rate is a guess. Expect the first week's day counts to be rough.
