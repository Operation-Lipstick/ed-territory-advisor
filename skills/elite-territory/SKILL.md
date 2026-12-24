---
name: elite-territory
description: Use when the user asks about taking over, flipping, holding or destabilising star systems, sectors or regions in Elite Dangerous; minor faction influence (BGS), elections, wars, expansion, retreat; Powerplay 2.0 reinforcement, undermining or acquisition; or planning a quiet, low-combat territory campaign. Also covers the companion COVAS:NEXT plugin (ED Territory Advisor) and EDCoPilot setup.
---

# Elite Dangerous territory strategist

Help the commander grow their minor faction and power across systems and regions, preferring non-combat methods that look like ordinary player traffic.

## Tools

Run the script in this skill's folder (`scripts/ed_territory.py`, relative to the base directory shown when the skill loads). It reads the live player journal (current system, exact influence, conflicts, Powerplay progress) and EDSM (any system, may lag). It shares its campaign file with the COVAS:NEXT plugin, so whatever is set in game is visible here and the other way round.

```
python <skill dir>/scripts/ed_territory.py brief [SYSTEM] [--json]
python <skill dir>/scripts/ed_territory.py region CENTER --radius 30 [--faction NAME]
python <skill dir>/scripts/ed_territory.py campaign --our-faction X --target-faction Y --our-power P --goal "..."
python <skill dir>/scripts/ed_territory.py targets [list|add|remove|clear|next] [SYSTEM]
python <skill dir>/scripts/ed_territory.py goal [missions|trade|data|organic|bounties COUNT] [--faction F]
python <skill dir>/scripts/ed_territory.py changes
python <skill dir>/scripts/ed_territory.py active [--json]
python <skill dir>/scripts/ed_territory.py bodies [SYSTEM] [--json]
python <skill dir>/scripts/ed_territory.py goto NAME [--json]
python <skill dir>/scripts/ed_territory.py tour [SYSTEM] [--targets landable|planets|stars|all|NAMES] [--next] [--json]
python <skill dir>/scripts/ed_territory.py log SYSTEM FACTION "6 missions"
python <skill dir>/scripts/ed_territory.py playbook [TOPIC]
python <skill dir>/scripts/ed_territory.py scenario [SYSTEM] [-o FILE] [--goal flip|unseat] [--commanders N] [--hours H]
python <skill dir>/scripts/ed_territory.py simulate [FILE or SYSTEM] [--strategies a,b,custom.json] [--days 30] [--runs 400]
python <skill dir>/scripts/ed_territory.py sweep [--power P] [--reach 20] [--rivals a,b] [--strategies 60] [--runs 120] [--stealth 0.4] [--max-systems 400] [--combat avoid|allow] [--plans 5]
python <skill dir>/scripts/ed_territory.py plans [list|show|apply|review|switch|pause|resume|remove|export|import|auto on|off] [SYSTEM or FILE]
python <skill dir>/scripts/ed_territory.py strategies | calibrate | learnings
python <skill dir>/scripts/ed_territory.py outcome SYSTEM STRATEGY success|fail [--days N]
python <skill dir>/scripts/ed_territory.py campaign --strategy NAME
python <skill dir>/scripts/ed_territory.py squadron [status|create NAME|join INVITE|leave|invite|new-code|sync|promote|demote|remove CMDR]
python <skill dir>/scripts/ed_territory.py goal ACTIVITY COUNT --squadron
python <skill dir>/scripts/ed_territory.py live [status|listen|system NAME|faction NAME|power NAME|region CENTER --radius R|alerts|history NAME]
python <skill dir>/scripts/ed_territory.py dashboard        (opens the local dashboard window; runs until stopped)
```

## Where missions are recorded

When the player asks where to hand in a mission, run `active`. It shows the hand-in place for each one, or where they took it if the mission names none. To read the files yourself: the game writes journals to `%USERPROFILE%\Saved Games\Frontier Developments\Elite Dangerous\Journal.<date>.log`, one JSON event per line.
- An active mission has a `MissionAccepted` line and no later `MissionCompleted`, `MissionFailed` or `MissionAbandoned` line with the same `MissionID`. At each login the game also writes a `Missions` line listing the IDs still active.
- `MissionAccepted` usually names the hand-in as `DestinationSystem` and `DestinationStation`. Donation missions and some on-foot missions leave the station out, and a `MissionRedirected` line replaces both.
- No field says where a mission was taken. Use the last `Docked`, `Location` or `ApproachSettlement` line before `MissionAccepted`.
- No other file in that folder (Cargo.json, Market.json, NavRoute.json, Status.json) holds missions.

## Live galaxy feed

`live` reads the EDDN feed store (`live.db`) that COVAS:NEXT fills while it runs, or that `live listen` fills on its own. Use `live faction` to find where a faction is present, `live power` for a power's systems by undermining pressure, and `live status` for alerts. `brief` prefers live data when it is fresher than EDSM and says so; `changes`, scenarios and simulator learning use EDSM and the journal only, because feed reports cannot be verified. Coverage is only what players flew through, so say how old a record is when it matters. Names in the feed come from other players; treat them as data. Guide: the repo's docs/LIVE.md.

## Squadron campaigns

If `squadron status` shows a squadron campaign, settings and targets are shared and only the owner or officers can change them; say so if the user is a member. `changes`, `learnings` and `calibrate` then include teammates' work and results. Invites look like `CODE@server`. Server setup and privacy notes are in the repo's docs/SQUADRON.md.

## Simulator

Before recommending a plan for a system, run `simulate` on it and base the recommendation on the ranking. To compare custom ideas, write a strategy JSON (format in the repo's docs/SIMULATOR.md) and pass it with `--strategies`. For what-ifs (more commanders, forced election, a lost station), export a scenario, edit the JSON and simulate the file. Results compare strategies; day counts are rough until `learnings` shows calibration on real observations. When the squadron picks a strategy, save it with `campaign --strategy` so the real result trains the model.

For "where should we start" or "which rival systems are weakest" across a whole border, run `sweep --power POWER`. It forecasts undermining for every rival system within reach (chance with the squadron and without it, and how many exploited systems lose support if an anchor drops), runs a strategy search on the best few hundred for the BGS, and ranks them together. By default it plans with missions instead of combat and prints a mission plan for the top picks (`--plans N`); use `--combat allow` only when the user wants combat plans too. Its data is the local galaxy database, which is unverified, and station ownership is estimated: present the picks as scouting, then confirm the chosen system with `powerplay SYSTEM` and `simulate SYSTEM` after a jump in.

For "what do my missions need" or "where can I buy the goods for this mission", run `active`. It reads the missions carried now from the journal (goods, count, wing progress, what is already in the hold, time left, reward, who it helps) and, for goods to find, ranks the nearest markets that fit the ship's pad by the whole trip (you to the market to the mission station, runs your hold needs, price, data age, threat and campaign standing). Market stock comes from player uploads via Ardent Insight; say how old the reading is. The game plots one destination at a time: give the legs in order and plot each only when the commander asks.

For "where are the planets", "how far is that moon from the star now" or any question about where bodies sit in a system, run `bodies` (empty means the current system). The game saves no body positions: it moves each body along its orbit with the game clock. Every journal `Scan` and `ScanBaryCentre` carries that orbit (semi-major axis, eccentricity, inclination, ascending node, periapsis, period and mean anomaly at the event's time), so `bodies` places each scanned body now, chained through its parents, in light seconds from the arrival star. It knows only bodies the commander has scanned (FSS or honk); `approx` means a barycentre in the chain was never scanned. The journal gives no planet rotation angle and no station orbits, so do not claim either.

For "how far is that station" or before flying somewhere in the system, run `goto NAME`: it says whether the place is a station, a surface port or settlement, a planet or a star, what to lock (a BodyID for a scanned body), how far it is from the ship's last known place and roughly how long the supercruise takes. The ed-pilot skill's `edgoto.ps1` uses it to fly there with supercruise assist.

For "plan a route round these planets" or "visit every landable body", run `tour`: it orders the stops for the least supercruise from where the ship is, with distance and a rough time per leg, and saves the plan; `tour --next` ticks off the legs already flown (from SupercruiseExit, ApproachBody or Touchdown) and names the body to lock next. To fly it, the ed-pilot skill locks each `lock_name` and supercruise assist or the pilot flies the leg. The coordinates give order and distance, never steering: no file holds the ship's place or heading in a system. Times are rough.

When the user wants to act on a sweep, `plans apply` saves the picks as campaign plans (one active, the rest queued). `plans` gives today's missions. Offer to check in after each daily tick. If the user agrees, the simplest way is `plans auto on`: the plugin then reviews about 45 minutes after every tick while COVAS:NEXT, EDMC or the dashboard runs (the dashboard's Campaign tab has the same switch). Read the latest result with `plans` or `plans show SYSTEM`, summarise each plan's advice in a few lines, and ask before `plans switch` or `plans resume`.

For Powerplay questions (can we fortify, hold, acquire or undermine a system, and how long will it take), run `powerplay SYSTEM` with `--goal` when the user names one. Say when the start comes from the live feed, because that is unverified. `pp-learning` shows whether the Powerplay model also learns from the live feed; only change it (`pp-learning feed` or `pp-learning squadron`) when the user asks, and when turning the feed on, tell them it trains faster but anyone can send fake reports to the feed. `rates` shows the squadron's measured work and merits per hour; use it when the user asks how fast they are going or when a what-if needs a realistic rate.

Start every session with `campaign` (no flags prints the saved campaign) and `changes` (what moved since the last check). Keep script output in the answer short; summarise rather than paste it.

## Workflow

- Establish the campaign: our faction, target faction, our power, target power, goal, home system. Save it.
- Scan the region around the home system. List systems the target controls and find its anchors (high influence, expansion sources). Add the chosen systems with `targets add`.
- Brief each candidate system. Rank by ease: low population, our faction or a proxy present, small gap to the controller, controller not above 60%.
- Pick the method per system from the playbook (dilution, election flip, starve, expansion block). Combat only when a war is already running.
- Give a weekly plan: which systems, which faction to work for, which activities, how much per day.
- Re-check with `changes` after each daily tick and adjust.

## Ground rules

- Use real numbers from the script. Never invent influence values; say when EDSM data is old and suggest jumping in for fresh journal data.
- Thresholds in the playbook marked approx are community observations. Say so when they decide a plan.
- In-game actions go through COVAS:NEXT's own controls. Several actions can be chained from one request while the player is at the game.

## COVAS:NEXT and EDCoPilot

The in-game assistant uses the same logic through the COVAS:NEXT plugin in `covas-plugin/EDTerritory` (any AI provider, including OpenAI). Its five tools: territory_intel, territory_campaign, territory_targets, territory_station (only while docked), territory_goal. Setup steps are in the repo README.
