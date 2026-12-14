# Flight procedures

Key names below are binds file actions; press them with `edkey.ps1 action:<Name>` (several in one call when they follow each other). Confirm each step from the journal and Status.json (`edstate.ps1`), and look at the screen (`edlook.ps1`, `edcompass.ps1`) only for what no file says: where the target or escape vector sits relative to the nose.

These are the starting methods. Before a manoeuvre run `edlearn.ps1 advise <action>`: when the outcome memory ranks another method higher under the current conditions, use that one, and when a method here keeps failing, change this file (see "Keeping this file right" at the end).

## Launch from a station

1. Docked, cockpit menu showing (Starport Services, Auto Launch, Disembark). If the view is turned away, `HeadLookReset`.
2. Find AUTO LAUNCH on screen (OCR) and check its row is the filled orange one before `UI_Select`; move with `UI_Down`/`UI_Up` by what the screen shows, never by counting presses. A highlighted row is about 72% orange pixels, the others 0% (12-10 screenshot). A menu that says only LAUNCH has no docking computer: stop and let the player fly out. `Invoke-EdLaunch` in edflylib does this.
3. `edstate.ps1 -WaitFor Undocked -TimeoutSec 90`. Wait for the docking computer to hand over (journal Music leaves DockingComputer, 45 s at Laconia Reclamation) before touching the controls.
4. Then `LandingGearToggle` if GearDown, `ToggleCargoScoop` if the cargo scoop is out.
   - Orbital station: half throttle until mass lock clears, 25% if Status.json LegalState says Speeding. No full speed or boost inside the no-fire zone (until the journal's "No fire zone exited").
   - Surface port (Status.json has latitude and longitude right after the undock): no forward boost over the pad. Climb straight up on vertical thrust (`UpThrustButton`, R) at least 1.5 km by the Status.json altitude, point the nose straight up by coordinates, then climb until mass lock clears.
5. Press `TargetNextRouteSystem` and check the HUD target panel: after a launch the HUD target often stays on the station even when `edstate.ps1` shows the route system.

After a game restart the ship can appear in space outside the station (journal Location with Docked false). Skip launching then.

## Plot a route

1. Galaxy map mouse method (works every time, about 15 s): `GalaxyMapOpen`, `edmouse.ps1 600 84 -Text "<system>" -Enter`, `edmouse.ps1 550 104`, `edmouse.ps1 640 358 -Hold 3000`, check `NavRoute.json` ends at the system, `GalaxyMapOpen` to close, then `HeadLookReset`. edmouse refuses outside the galaxy and system maps.
2. COVAS (`edcovas.ps1 -Plot "<system>"`) is the other route. It refuses while docked ("station UI is still open") and often right after launch ("GUI state"), and while it runs after a launch it can open and close the galaxy map in a loop.
3. Confirm with `edstate.ps1`: `route_destination` and `route_jumps_left`.

## Jump

1. Not mass locked, or the target is unobscured (a hyperspace jump works while mass locked; Supercruise does not).
2. Hardpoints retracted (Status flag 6 off). They deploy on their own after some arrivals and give "FSD disrupted".
3. Face the target by the HUD compass, never by an on-screen marker: the target is the cyan dot in the small compass ring left of the radar. Filled = ahead, hollow = behind (it is dim then; the reader handles it since 12-07). Run `edface.ps1 -Seconds 45` and go on only when it prints AHEAD. On 12-07 a charge started with the target straight behind because an orange HUD marker looked centred.
4. Throttle up first (`SetSpeed100`). A charge from a standstill does not engage, and cutting the throttle during a charge stalls it with "Throttle up to engage".
5. `HyperSuperCombination` (J). Keep the target centred through the whole charge until the jump starts: `edtrack.ps1 -Seconds 25 -UntilChargeEnds`. Never steer once the charge ends. edtrack prints LOST and exits 3 when it sees no dot for 10 readings.
6. The moment the jump starts, `SetSpeedZero`, so the ship arrives slow.
7. `edstate.ps1 -WaitFor FSDJump -TimeoutSec 90`. Report the system, star class and fuel.

`edhop.ps1` does all of this after scooping, and will not press J unless edface reports AHEAD. It first checks Status.json Destination is the next system in NavRoute.json (by SystemAddress; `TargetNextRouteSystem` up to 3 times). A charge that does not show FsdCharging within 3 s of J, or drops before the jump, counts as an obscured target: it pitches up 4 s (about 90 degrees), flies 30 s at 75%, faces the target and charges again, 3 tries, each logged as an `obstructed` outcome. If the blocked J dropped the ship to normal space (Mannona, 12-05) it escapes back into supercruise with `edalign.ps1 -Key Supercruise` first. FSD cooldown is waited out, not counted. `edrun.ps1` `jumps` calls edhop once per jump. Right after a launch (normal space, no star to scoop) use `edhop.ps1 -FromNormal`. `edhop.ps1 -NoJump` stops before the charge so you can check the target is centred and unobscured first.

## Arrival and fuel scoop

1. On arrival the ship faces the star. Pitch off the star before anything else.
2. If the star is scoopable (K G B F O A M) and fuel is not full: at arrival distance scoop at ZERO throttle, pitching up a little the moment `ScoopingFuel` shows. Any throttle there pulls the ship into the star's drop zone. Further out, 50% with the star just below the nose works.
3. Pull out at the first `HeatWarning` in the journal (or the `Overheating` flag): in 101 heat episodes on 12-10 and 12-11 it came 5 to 10 s before any `HeatDamage`, and most scoops that warned took none. Status.json has no heat level, so there is no earlier signal in the files.
4. If `ScoopingFuel` goes off before the tank is full, the ship drifted out: nose down 0.6 s toward the star at zero throttle, at most twice.
5. Full means the tank size from the journal Loadout (`FuelCapacity.Main`) less 0.5 t; no `int_fuelscoop` module, no scooping.
6. Jump only with fuel for every jump up to and including the next scoopable star on the route. Fuel per jump is not per light year (12 ly took 2.6 t, 23 ly 17.7 t on the Anaconda): edhop fits fuel = c x ly^p to this ship's own FSDJumps and scales it to cover the worst of the last 15, plus 10%. No route plotted: a 30 t floor (`-MinFuelToJump`).

## Escape a star's exclusion zone ("Align with escape vector")

The charge puts a NEW cyan dot on the compass: the escape vector. It is not the route target. Filled dot = ahead, hollow = behind, hollow and centred = straight behind. If the star is in view, you are facing the wrong way. An on-screen marker labelled ESCAPE VECTOR also shows; steering onto it works when the compass reader fails.

1. `edlearn.ps1 advise escape` first: the best method depends on the star class and damage.
2. Starting point: `edalign.ps1 -Key Supercruise -BoostEvery 999` (full engine pips, full throttle, no boost; since 12-12 edalign never boosts during the charge whatever -BoostEvery says, because of Supercruise Overcharge; steers onto the dot while charging, retracts hardpoints, re-presses when a charge drops). Near a G star, facing away with a boost every 6 s and J pressed only once the FSD shows "Frame shift online" worked.
3. Never cancel the charge. Heat up to about 300% is acceptable; damage starts near 180%, the ship dies near 400%.
4. `edalign.ps1` does nothing if the ship is already in supercruise. Check the flags, not its message.
5. "OXYGEN DEPLETED IN" means life support is at 0%: Reboot/Repair (below).
6. Push-notify the player when the hull drops below 60% or life support fails.

## Target a station, planet or star in the system

`ednavlock.ps1 -Name "<part of the name>" -Open` (tested docked at Laconia Reclamation, 2026-12-10).

How it works:

1. `FocusLeftPanel` opens the left panel on the Navigation tab, with the cursor on the row locked last.
2. UI_Select on a row opens an info card. Its first button, already highlighted, is LOCK DESTINATION.
3. A second UI_Select locks the row.

What to know:

- Status.json `Destination` {System, Body, Name} changes at once. There is no journal event, so Status.json is the proof.
- The list is sorted by distance, so its order changes as the ship moves: search by name, never count rows.
- About 2.5 s a row.
- UI_Back closes the panel.
- With supercruise assist fitted, lock the station this way, then throttle into the blue zone and let the assist fly the approach.

## Go to one place in the system (autopilot, not flown yet)

`edgoto.ps1 "<station, outpost, settlement, planet or star>" [-Dock]`. `-DryRun` first: it says what it would do and sends nothing.

1. The territory skill's `goto` resolves the name: a scanned body gets its BodyID from the journal Scans; a station or settlement comes from the journal (docked, approached) or Ardent's station list, with its type and the planet it is on. The distance and a rough time come from the bodies' orbits.
2. Docked: Auto Launch as above (menu row checked on screen, hand-over, then clear the station at half speed or climb off the pad).
3. Lock the place in the Navigation panel: by BodyID when it has one (Status.json `Destination.Body`), else by name.
4. Point the ship by the system grid (the player's method, 12-10; no compass). In supercruise at half throttle, `edgrid.ps1` reads the Navigation panel's distances while the ship flies straight; the change in the ship's x, y, z against the moving bodies is its heading. The first time, one pitch-up hold and one yaw-right hold, each followed by a new heading, give the ship's up and right on the grid and its turn rates. Then pitch and yaw toward where the destination will be on arrival, re-read, and repeat until within 3 degrees (`ed_territory.py align start|step|mark`, state in `%LOCALAPPDATA%\EDPilot\align.json`).
5. Press SUPERCRUISE ASSIST AND ORBIT (second button in the destination's dialog). If the HUD still asks to align, point again within 2 then 1 degree. From then the assist steers and sets the throttle; every 45 s a panel reading logs the ship's grid point, the distance and the arrival time, and stops the run if the assist is not closing.
6. Arrival: a station, the assist's own drop (SupercruiseExit there); a planet or star, ORBITING DESTINATION on the HUD or SupercruiseExit at that body.
7. `-Dock` at a station: the station's distance from the Navigation panel (`ed_territory.py destdist`). Over 12 km half speed; under 12 km 25%; inside 7.5 km ask for docking (CONTACTS tab, UI_Right, UI_Select). A request counts only when the journal shows DockingRequested within 5 s (3 tries); one request at a time, a new one only after the station answers or 20 s pass; 5 answers without a grant stop the run. Never full speed. If the distance grows on two readings in a row: zero throttle and stop. Granted: zero throttle. The docking computer takes over and turns the ship to the slot itself (the player, 12-11), so no steering is needed before the grant, only to be inside 7.5 km. Its music (journal Music DockingComputer) must start within 20 s and Docked come within 6 minutes. Without a docking computer (journal Loadout, checked at the start) the run ends at the grant and the player lands.
8. A surface port, also without the compass: the assist parks the ship in orbit of the planet; from there the ship's live latitude, longitude and altitude (Status.json) against the port's (the journal's ApproachSettlement from this or any earlier visit, else Spansh) give its point and, over 3 s, its heading. The same align steps point it at the port at half throttle and the game glides when close; the FSD is never charged until the glide's SupercruiseExit. In normal space it points again by coordinates, flies at half speed, asks for docking inside 7.5 km at 25%, and points again if the distance grows. Without the port's coordinates it stops and says so.

It stops on a failed step, a screen other than the cockpit, a destination it did not lock (the player driving: then it sends no more keys), a drop somewhere else, or no arrival within three times the planned time plus 5 minutes (at least 10). Every run goes into the outcome memory with the real supercruise time against the planned one, so the time model can be fitted later.

Not checked in flight yet: that `edgrid.ps1` reads the panel (region, OCR) and whether the list shows enough bodies without scrolling; whether opening the panel disturbs the assist; how fast the ship turns in supercruise at half throttle; how close the assist needs the heading. Simulated (`.local/tests/test_align.py`, 12 random starts): all aligned within 0.4 to 2.6 degrees, after 3 to 6 turns and 14 to 56 panel readings. Watch the first run of each kind (station, surface, planet) and fix these lines.

## Tour several bodies in a system (not flown yet)

Plan: `edtour.ps1 -Plan [-Targets "landable" | "planets" | "A 4 b,A 4 e"]` (runs the territory skill's `tour`). It works out where each scanned body is from its orbit in the journal and orders the stops for the least supercruise. Fly: `edtour.ps1` flies the next leg and stops; `edtour.ps1 -All -DwellSec 60` flies every leg left. `-DryRun` first.

Each leg:

1. Lock the body in the Navigation panel with `ednavlock.ps1 -BodyId <id>`: the match is Status.json `Destination.Body`, the BodyID, so names never mix up "A 4" and "A 4 a".
2. Enter supercruise if needed, throttle `SetSpeed75` (blue zone), and let supercruise assist steer. The script sends no pitch, yaw or roll: steering input takes the ship off the assist.
3. Arrival is a SupercruiseExit, ApproachBody or Touchdown at that BodyID. The leg goes into the outcome memory with the real time against the planned one.

It stops on: docked or landed at the start, a screen other than the cockpit, the destination changing to something it did not lock (the player driving), a drop at another body, or no arrival within three times the planned time plus 5 minutes (at least 10).

What the plan does and does not do:

- The computed coordinates choose the order and measure the legs; the assist does the steering. The ship's own place and heading come from Navigation panel readings (the grid) or, near a planet, from Status.json latitude and longitude; no file gives them directly.
- Not checked in flight yet: that supercruise assist flies to a locked planet from a standing start with only the throttle set, what it does on arrival at a planet with no settlement (orbital cruise, glide or a drop), and whether SetSpeed75 sits in the blue zone on this ship. Watch the first leg and fix these lines.
- Bodies the commander has not scanned are not in the plan. Stations have no orbit; a station start is placed at the body whose distance from the star matches, as a best guess.

## Supercruise approach and drop

- `edface.ps1 -Approach -Throttle SetSpeed50` keeps the target ahead and presses J when DISENGAGE shows.
- Check the `assists` line of `edstate.ps1` first. Without supercruise assist fitted, the ship never drops by itself: press J at DISENGAGE. The journal writes SupercruiseDestinationDrop for every drop at a targeted station, manual ones too, so that event never proves an assist flew.
- Speed falls with distance (the player's rule). 75% only for long cruises; 50% from a few kLs; 25% (`SetSpeed25`) inside about 1,800 Ls. 44c at 872 Ls overshot twice; 50% then 25% brought the ship from 38c down to 72 km/s at 2 Mm and the prompt came at 936 km.
- One loop for the whole final approach: it steers the compass dot, watches for DISENGAGE and screenshots. A gap in steering in the last minute flew the ship past. The compass is the truth for alignment: with head look drift the station marker sits off centre while the dot is centred.
- A station close to its planet moves fast: under 3 Mm it can slide 90 degrees off the nose. Keep the loop running and turn with it; do not stop at zero throttle out there.
- "PRESS [J] TO DISENGAGE" is small blue text just above the compass (about y 505 of the 720 client), not mid-screen. Windows OCR of the HUD returned empty text on 2026-12-07, so `Test-EdDisengage` now counts bright blue pixels in the band x 440 to 840, y 484 to 528 (`Get-EdBlueCount`): baseline about 8, the prompt gave 77, the test fires above 60. OCR of the band is only the fallback. Call it every 0.5 s.
- J with no locked destination in range drops the ship in open space ("No destination lock"). Check the target panel shows the station first.
- Press J for DISENGAGE in the same command that watches for it. A screenshot round trip takes 16 to 19 s and overshoots by hundreds of km. What worked from 185 km: one command that presses SetSpeed100 and J, waits for the supercruise flag, sets zero, waits 2.5 s, presses J.
- A dotted target circle means the target is behind the planet. Climb away to 1 to 2 Ls and arc round the limb until the circle is solid. Never steer at the compass dot while it is dotted: the dot points through the planet.
- Near a planet keep 50% or less (100% gives an overspeed drop). "IMPACT" or a planet filling the view: turn away at once.
- HUD distances use thousands commas: "12,480 Ls" is twelve thousand.
- **Supercruise Overcharge burns the tank (Orin, 12-11):** on a ship with an overcharge drive (the Lynx Highliner has one), boost in supercruise switches overcharge on and it stays on. It burned 0.75 t every 5 s, the whole 16.6 t in about 5 minutes, and the ship dropped dry 12.6 ls from the station and was lost. Never boost in supercruise on such a ship. Before any boost, read the Loadout's FSD; after any flee into supercruise, check that overcharge is off. Journal `ReservoirReplenished` arriving every few seconds with `FuelMain` falling by about 0.75 t each time means overcharge is on: turn it off (boost again or throttle down) at once.
- Killing Elite in supercruise brings you back in normal space, far from where you were.

## Dock

1. Throttle to zero the moment the ship is inside 7.5 km (the player's rule), then request docking: `FocusLeftPanel`, `CycleNextPanel` twice to CONTACTS, the station is the first row, `UI_Right` to REQUEST DOCKING, `UI_Select` (or COVAS). Keeping 50% on through the request carried the ship from 6.75 km back out to 7.84 km. DockingDenied with Reason Distance just after the drop is normal: fly at the station about 20 s and ask again. Sometimes the request goes out by itself after the drop (COVAS or EDCoPilot); check the journal before asking twice. Once granted: `SetSpeedZero` and hands off; the Advanced Docking Computer flies.
2. Journal Music "DockingComputer" means auto dock engaged. Nothing within 10 s: check the docking computer's health in the right panel MODULES; at 0% Reboot/Repair revives it.
3. Distance to the station growing means it is not docking: `SetSpeedZero` at once.
4. Settlements: hardpoints retracted and confirmed first, request before getting close, never hover over a pad without permission. Weapons detected makes the settlement hostile and its turrets fire.

## Repair

- **Health check (12-11):** `edhealth.ps1` reads the newest Loadout plus later Repair, RepairAll, RebootRepair, AfmuRepairs and HullDamage. STOP: hull under 60% or power plant at 0%. REBOOT: a module a trip needs (FSD, thrusters, life support, distributor, sensors, supercruise assist, docking computer, fuel scoop) at 0%. WARN: one of those under 50%. REPAIR: anything under 95%. Loadout is written on docking, not in flight, so damage since the last dock is not seen. `edgoto` and `edtour` run it before every trip, `edhop` before every jump (`-Fix`).
- **Automatic Reboot/Repair:** on REBOOT in normal space, and when a granted docking request gets no docking computer within 20 s (once, then the request goes out again). Never in danger, interdicted, docked or in supercruise. REBOOT must be the highlighted row and SELF DESTRUCT not, before every Select; proof is the RebootRepair event.
- **Station repair:** `edrepair.ps1` (docked) reads the REPAIR ALL bill and backs out: `BILL <cr>`. Ask the player, then `edrepair.ps1 -Approve <cr>` pays only up to that amount; proof is RepairAll. The autopilot never pays by itself.

- **Reboot/Repair** (right panel, SHIP > FUNCTIONS: `UI_Right` twice lands on REBOOT/REPAIR, hold `UI_Select` about 1200 ms, `UI_Down` to CONFIRM, `UI_Select`; about 60 s, normal space only). It only revives modules at 0%. SELF DESTRUCT sits three rows below it: check the highlight before every press.
- **Self-destruct for a free repair:** when the ship rebuys for 0 cr, self-destruct after docking somewhere useful brings it back at that station with every module at 100%. Ask the player first, every time. Rebuy screen: `UI_Select` CONTINUE twice, `UI_Right` twice to REDEPLOY, `UI_Select`, then CONFIRM AND REDEPLOY.
- **Station repair** costs a fraction of each module's price; the bill shows in Starport Services, Repair. FSD and life support first.
- **AFMU** repairs modules in flight (not the power plant, hull or itself) for about 100 cr per 100 units of material.
- **Live module health:** the journal Loadout goes stale; read the right panel MODULES (`FocusRightPanel`, `CyclePreviousPanel` twice).
- **Finding repair with a large pad:** check Spansh or EDSM (`https://www.edsm.net/api-system-v1/stations?systemName=<name>`), not COVAS, which got pad sizes wrong. Outposts have no large pad.

## Missions and market (docked)

- Starport Services is a grid; Mission Board is the top-left tile, then a "Select Mission Board" chooser, then category tiles, then the list. Accept: `UI_Select` on the mission, then a NOTICE dialog with Cancel highlighted: `UI_Right`, `UI_Select`. Confirm with MissionAccepted in the journal.
- In a text box (market search), Backspace types; press Enter to leave the box, then `UI_Back`.
- The right panel remembers its last tab: count `CycleNextPanel` presses from where it opens.
- The discovery scanner is on secondary fire in the fire group two after the default; hold 6.5 s, confirm with FSSDiscoveryScan.

## Troubleshooting

- **Keys do nothing:** Elite must be in front (`edkey.ps1` checks). Then read `BindingLoadingErrors.log` in the Bindings folder, and run `edbinds.ps1`. Use `action:` names, not raw letters: the binds file changes.
- **View turned or canopy tilted in a screenshot:** head look. `HeadLookReset` before reading any flight screenshot, and always after mouse use.
- **A menu opened by itself, the ship moved, or the throttle changed without your keys:** someone else is flying (the player, COVAS:NEXT or EDCoPilot). Stop sending keys and ask. Tell COVAS to keep off with `edcovas.ps1 "..."`.
- **Destination target obscured:** a star or body is between you and the target. edhop goes around by itself (90 degrees, 30 s at 75%, 3 tries) and prints STOP "destination obscured" after the third; then push-notify the player. In an exclusion zone, escape first.
- **Interdicted (the player, 12-11):** fight the pull, and flee if it is lost. `edinterdict.ps1` does both and every flight script calls it (edgoto and edtour on every pass and at every cockpit check, edhop while scooping and before each charge, edrun per hop). Fight: while Status.json flag 23 (being interdicted) is on, 75% throttle and steer at the escape vector, which the HUD compass shows during an interdiction (the player, 12-11). Lost (journal `Interdicted`, or out of supercruise): systems and engines pips, hardpoints in, full throttle, boost every 5 s (held off during the FSD charge and in supercruise), and J as soon as the FSD cools: supercruise when not mass locked, a hyperspace jump through the mass lock if the target is another system. Never shoot back. Push-notify the player after any interdiction, with the hull if under 60%.
- **Attacked (the player, 12-11):** flee, and fight back only if fleeing fails. `edcombat.ps1`, called by every flight script on a journal `UnderAttack` (Target You) in normal space and after a lost interdiction. Flee as above, 150 s. Then fight: `SelectHighestThreat`, wait for the full scan, fire only at a Wanted ship or in a lawless system, never police, security or a clean ship (on 12-06 the attackers were the law, after a crime); hardpoints out, pips to systems and weapons, half throttle, steer on the HUD compass, 0.9 s bursts of primary fire (left mouse) when centred; keep trying to jump; under 30% hull stop fighting and run. Inside a station's no-fire zone it carries on docking: the station defends. Needs a keyboard bind for SelectHighestThreat.
- **Fuel falling fast with no jump:** the overcharge drive is on (see Supercruise approach). Since 12-12 every script boosts through `Send-EdBoost` (edloglib), which holds off in supercruise, during an FSD charge, in hyperspace, docked or landed, and when Status.json can't be read. `edcombat.ps1` (and so `edinterdict.ps1`) runs `Test-EdOverchargeDrain` after fleeing into supercruise: a fall of 0.25 t in 8 s gets one boost press to turn overcharge off, and the result line says `overcharge FIXED` or `overcharge DRAINING`. On DRAINING, throttle to zero and drop out. Both ships fly overcharge drives (`int_hyperdrive_overcharge` in the Loadout).
- **Ship drifts nose-up in supercruise** with no keys: re-check the target every 10 to 15 s.
- **One Status.json read shows no flags:** it was read mid-write; read it again before acting.
- **Search box won't take text:** it isn't in edit mode (`action:UIFocus+UI_Up`, then `UI_Select`).

## Input

- `edkey.ps1` (scan-code SendInput, each key held about 100 ms) is the only input that delivered every time. cua-driver key taps drop silently and cannot hold a turn. The mouse is for the galaxy and system maps only.
- Elite ignores all input, keyboard and controllers alike, unless its window is in front. There is no background route.
- Screen capture works in the background: `edlook.ps1` (compass and target panel), `edcompass.ps1` (the dot as numbers), `edocr.ps1` (text). `edcompass.ps1`'s `Get-EdCompass` is the reader the steering scripts use; `Get-EdDot` (looser) misread against bright planets on 2026-12-06 and is kept only for comparison.

## Keeping this file right

The pilot updates itself from what happens:

1. Every script records its outcomes (`escape`, `jump`, `arrive`, `scoop`, `approach`, `drop`, edrun steps) with the conditions they happened under. Record manual flying yourself: `edlearn.ps1 record <action> -Method "..." -Result ok|fail -Note "..."`.
2. After every flight run `edlearn.ps1 review`. For each method that keeps failing, or each condition where another method wins, write a lesson (`edlearn.ps1 lesson <action> "..."`) and change the matching step in this file, so the next flight starts from the method that works. Delete or rewrite any line here that the outcomes prove wrong; never leave two rules that contradict.
3. Script changes go into the ED Territory Advisor repo (`skills/ed-pilot/`) and reach the installed skill through `tools/install.py skill`, so a reinstall never loses them. The outcomes and lessons live in `%LOCALAPPDATA%\EDPilot\memory` and are never touched by an install.
