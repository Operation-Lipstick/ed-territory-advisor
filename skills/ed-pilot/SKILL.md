---
name: ed-pilot
description: Fly and navigate a ship in Elite Dangerous on the user's PC by keyboard, alongside or instead of COVAS:NEXT, and learn from every attempt. Use when the user asks to launch, undock, dock, plot or follow a route, jump, fuel scoop, escape a star, approach a station, get unstuck in game (blocked jump, mass lock, stuck view, keybind problems), watch where the ship ends up after each jump, or decide whether Claude or COVAS should fly. Not for BGS or Powerplay advice; that is the elite-territory skill.
---

# ED pilot

Fly Elite Dangerous for the player when asked, by keyboard, confirming every step from the game files. The pilot keeps its own memory of what worked and what failed, and under which conditions, and picks its method from that memory before each manoeuvre.

## Rules

- **Check the ship's assists first.** Every time the skill is called, run `edstate.ps1` and read its `assists` line (supercruise assist, docking computer, AFMU, fuel scoop, from the newest journal Loadout). Plan only with what is fitted, switched on and working: without supercruise assist the ship never drops by itself, and without a docking computer you fly the docking yourself. Read it again after a ship swap or a game restart. SupercruiseDestinationDrop in the journal does not mean an assist flew; it is written for manual drops too.
- **Supercruise assist flies every supercruise leg.** Always use it for in-system supercruise travel, never steer supercruise by hand (the player's rule, 2026-12-10). The system grid and the course line watch the assist (on the line, closing, arrival time); they do not steer in supercruise. A ship without a working assist: say so and stop, do not fly the leg manually.
- **One controller.** Either COVAS:NEXT flies or Claude flies, never both. COVAS by default for routine route following; Claude when COVAS is stuck or the player asks. Before sending keys make sure COVAS is not flying (ask, or tell it to stop with `edcovas.ps1 "..."`). If the screen, a menu or the ship does something you did not send, someone else is driving: stop at once and ask.
- **Only while the player is present.** Ask before bringing Elite to the front in a new session: Elite takes input only while its window is in front. With the player at the PC, chain as many steps as the request needs without asking between them, and stop if they say stop or leave.
- **edkey for every game key.** `edkey.ps1 action:<Name>` (held scan-code keys, looked up in the live binds file). Never raw letters, never cua-driver key presses (they drop silently).
- **Mouse only in the galaxy and system maps** (`edmouse.ps1`, which refuses anywhere else). Head look is on, so press `HeadLookReset` after every mouse use.
- **The grid points the ship in a system, not the compass** (the player, 2026-12-10). The system grid is the ship's GPS: its x, y, z from the Navigation panel's distances to the moving bodies, its heading from how that changes while flying forward, then turns toward the destination's coordinates before switching on the assist (`Invoke-EdGridAlign` in edflylib). Do not argue for the compass here. Near a planet the same goes by latitude and longitude: Status.json gives the ship's point in the planet's frame and the journal's ApproachSettlement gives the port's (`Invoke-EdLatLonAlign`). The compass (`Get-EdCompass`) is still used only for star escapes and route jumps (edhop, edalign).
- **Files for outcomes.** Jump done, where the ship is, docking granted, why a step failed: read the journal and Status.json (`edstate.ps1`), NavRoute.json and the COVAS log (`edcovas.ps1 -Read 8`). A script's printout or a screenshot is not proof.
- **Screenshots only when a decision depends on one** (a menu highlight before a press that cannot be undone, an obstructed target). Show the player a crop when it drives a choice they would care about, not for every step.
- **Speed.** Batch keys that follow each other into one `edkey.ps1` call. Never put a screenshot round trip in front of a time-critical key (DISENGAGE, the moment a jump starts).
- **Blocked means text first.** When a step is blocked (destination obscured, mass locked, interdicted, low fuel, overheating, hull under 60%), send a push notification with what happened and the plan, then try another way.
- **Ask before:** a self-destruct (even a free one), any purchase (item and total), editing the binds file.

## Memory: learn from every attempt

The memory lives in the data folder, outside the skill, so an update never erases it:

- `outcomes.jsonl`: every attempt, with action, method, result (ok, fail, partial), a note, and the game conditions at that moment (place, star class, hardpoints, heat, danger, mass lock, fuel, engine pips, hull, seconds since the jump, last drop body).
- `lessons.md`: one-line rules drawn from the outcomes, tagged by action.

The loop:

1. **Before a manoeuvre:** `edlearn.ps1 advise <action>` (escape, interdiction, combat, jump, arrive, scoop, approach, drop, dock, launch, plot, target, repair, menu, mission). It ranks the methods by their record under conditions like now, shows when similar attempts failed, and lists the lessons. Use the best method; if it has never been tried here, start from [reference/procedures.md](reference/procedures.md).
2. **During:** the scripts record their own outcomes (edalign: escape; edhop: scoop, jump, arrive; edface: approach, drop; edrun: each step). For anything done by hand, record it: `edlearn.ps1 record dock -Method "ADC after Reboot/Repair" -Result fail -Note "ADC at 0%"`. Add `-Cond "key=value;key=value"` for conditions the files cannot see (obstructed=true, body=ring, station_type=settlement).
3. **After every flight:** `edlearn.ps1 review`. It lists methods that keep failing and the best method per star class. For each finding that is new, write a lesson (`edlearn.ps1 lesson <action> "rule"`) and fix the matching step in procedures.md, deleting any line the outcomes proved wrong. If a script itself is at fault, fix the script. Never leave two rules that contradict.

## Tools

Scripts are in `scripts/` next to this file. Run them with PowerShell (`powershell -NoProfile -ExecutionPolicy Bypass -File <script>`).

| Need | Command |
|---|---|
| Where am I, what is the ship doing | `edstate.ps1` (flags, GUI, fuel, target, system, last journal events, route left with unscoopable stars) |
| Wait for an outcome | `edstate.ps1 -WaitFor FSDJump -TimeoutSec 90` (also StartJump, SupercruiseEntry, SupercruiseExit, Docked, Undocked, FuelScoop) |
| Press game actions | `edkey.ps1 action:TargetNextRouteSystem action:HyperSuperCombination`; hold with `action:PitchUpButton@1500` (ms) |
| Which method to use, record, lessons, review | `edlearn.ps1 advise <action>`, `record`, `lesson`, `lessons`, `review`, `summary` |
| Escape a star's exclusion zone | `edalign.ps1 -Key Supercruise -BoostEvery 999` (pips, throttle, retracts hardpoints, steers to the escape vector while charging, re-presses on a dropped charge) |
| Keep the target centred through a jump charge | `edtrack.ps1 -Seconds 25 -UntilChargeEnds` |
| Missions | `edmissions.ps1` lists accepted missions from the journal (`-Here`: due at this station); `-Plan` writes an edrun plan to hand them all in (plot, jumps, goto and dock, turnin; a handover where cargo is short). Show the plan to the player before running it |
| Ship health | `edhealth.ps1`: OK, WARN, REPAIR, REBOOT or STOP from the journal; `-Fix` runs Reboot/Repair on REBOOT. The flight scripts check it themselves |
| Station repair | `edrepair.ps1` reads the bill; `-Approve <cr>` pays up to that, only after the player says yes |
| Under attack | `edcombat.ps1`: flees (pips, boost, jump when the FSD is ready); fights back only if that fails, only at Wanted ships. The flight scripts call it themselves. Prints FLED, FOUGHT or FAILED |
| Interdiction | `edinterdict.ps1`: fights the pull at the escape vector while flag 23 is on; lost: flees (pips, boost, jump when the FSD is ready). The flight scripts call it themselves. Prints ESCAPED, FLED or FAILED |
| One route hop | `edhop.ps1` (checks the next route target, pitch off, scoop, retract hardpoints, align, jump, goes around an obscured target up to 3 times, throttle zero at the jump, checks the arrival); `-NoJump` stops before the charge. `edrun.ps1 jumps` runs it for every jump left |
| Lock a station, planet or star in this system | `ednavlock.ps1 -Name "girard city" -Open` (Navigation panel, confirmed by Status.json Destination) |
| Fly to a station, outpost, settlement or planet in this system | `edgoto.ps1 "<name>" [-Dock]` (launches if docked, points by the grid, supercruise assist flies, docking request inside 7.5 km by the panel's distance, docking computer lands; EXPERIMENTAL, procedures: Go to one place) |
| Visit several bodies in one system | `edtour.ps1 -Plan`, then `edtour.ps1` one leg at a time or `-All` (supercruise assist flies; EXPERIMENTAL, procedures: Tour several bodies) |
| Face the target, approach and drop | `edface.ps1` (face only) or `edface.ps1 -Approach -Throttle SetSpeed50 -Seconds 300` |
| Plot a route | galaxy map with `edmouse.ps1` (procedures.md, Plot a route), or `edcovas.ps1 -Plot "SYSTEM"` |
| Talk to COVAS:NEXT | `edcovas.ps1 "text"`, `edcovas.ps1 -Read 8` |
| See the screen | `edlook.ps1` (compass and target panel crop), `edcompass.ps1 [-Save]` (the dot as numbers), `edocr.ps1 -X -Y -W -H` (text) |
| Binds | `edbinds.ps1` (check and conflicts), `edbinds.ps1 -Suggest`, `edbinds.ps1 -Set Action=Key_X` (asks first; backs up; restart Elite after) |
| Learn from the player flying | `edwatch.ps1 -Minutes 45` records Status.json changes, journal events and a small Elite screenshot every 2 s into `watch\<time>\` (no input sent, no keyboard read). Afterwards turn what the player did differently into lessons |
| Session log | `edlog.ps1 note "text"`, `edlog.ps1 -Tail 40`. edkey, edstate and the flying scripts log themselves |
| Whole mission from a plan (experimental) | `edrun.ps1 -Plan <name>` (`-DryRun`, `-From N`). It stopped early on most runs so far: watch it, and on a failure fix the cause and resume with `-From N` |

Older steering scripts (edmarker, edapproach, edfollow, and the mouse-flight loop edlive.py with edrecord.py) were retired on 2026-12-10, since supercruise assist now flies every in-system leg. They are kept in `%LOCALAPPDATA%\EDPilot\archive\scripts-retired-2026-12-10`, not in the skill.

## Data folder

`%LOCALAPPDATA%\EDPilot` (or `ED_PILOT_DATA`): `memory\outcomes.jsonl`, `memory\lessons.md`, `logs\YYYY-MM-DD.log`, `logs\shots\`, `plans\`. Nothing in it leaves the PC.

## Flying loop

1. `edstate.ps1`: system, GUI, flags, fuel, target, and the assists fitted.
2. `edlearn.ps1 advise <action>` for the next manoeuvre; pick the method.
3. Send it (a script, or `edkey.ps1` keys from procedures.md).
4. Confirm from the files (`edstate.ps1 -WaitFor ...`). The game can lag a few seconds; wait before a retry, or a key lands twice.
5. Record anything you did by hand with `edlearn.ps1 record`.
6. After each jump tell the player in one line: system, star class, fuel.
7. After the flight: `edlearn.ps1 review`, then lessons and procedures fixes.

Fuel: on the Anaconda Mk II a 25 ly jump burns about 17 t of a 64 t tank, so scoop at every scoopable star (K G B F O A M) and be full before any star `edstate.ps1` lists under `route_unscoopable`. edhop does this itself: it scoops to the Loadout's tank size, pulls out at the first HeatWarning, and will not jump without fuel for every jump to the next scoopable star.

Never boost in supercruise on a ship with an overcharge drive (the Lynx Highliner has one): boost switches overcharge on, and on 2026-12-11 it burned a 16.6 t tank in 5 minutes and the ship was lost. Every script boosts through `Send-EdBoost` (edloglib), which holds off in supercruise and during an FSD charge, and edcombat checks the fuel for a drain after fleeing into supercruise. Any boost you send by hand must follow the same rule. Details: procedures.md, Supercruise approach and drop.

## When things go wrong

See the troubleshooting section of [reference/procedures.md](reference/procedures.md): keys doing nothing, a turned view, a menu opening by itself, destination obscured, mass lock, interdiction.
