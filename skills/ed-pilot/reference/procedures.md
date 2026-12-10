# Flight procedures

Key names below are binds file actions; press them with `edkey.ps1 action:<Name>` (several in one call when they follow each other). Confirm each step from the journal and Status.json (`edstate.ps1`), and look at the screen (`edlook.ps1`, `edcompass.ps1`) only for what no file says: where the target or escape vector sits relative to the nose.

These are the starting methods. Before a manoeuvre run `edlearn.ps1 advise <action>`: when the outcome memory ranks another method higher under the current conditions, use that one, and when a method here keeps failing, change this file (see "Keeping this file right" at the end).

## Launch from a station

1. Docked, cockpit menu showing (Starport Services, Auto Launch, Disembark). If the view is turned away, `HeadLookReset`.
2. `UI_Down` once (Starport Services to Auto Launch), check it is highlighted, then `UI_Select`.
3. `edstate.ps1 -WaitFor Undocked -TimeoutSec 90`. Wait for the docking computer to finish (journal Music changes after Undocked) before touching the controls.
4. Clear of the station: `LandingGearToggle` if GearDown, `ToggleCargoScoop` if the cargo scoop is out.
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

`edhop.ps1` does all of this after scooping, and will not press J unless edface reports AHEAD. Right after a launch (normal space, no star to scoop) use `edhop.ps1 -FromNormal`. `edhop.ps1 -NoJump` stops before the charge so you can check the target is centred and unobscured first.

## Arrival and fuel scoop

1. On arrival the ship faces the star. Pitch off the star before anything else.
2. If the star is scoopable (K G B F O A M) and fuel is not full: at arrival distance scoop at ZERO throttle, pitching up a little the moment `ScoopingFuel` shows. Any throttle there pulls the ship into the star's drop zone. Further out, 50% with the star just below the nose works.
3. Stop on the `Overheating` flag. Be full before any star `edstate.ps1` lists under `route_unscoopable`.
4. A 25 ly jump burns about 17 t of the Anaconda Mk II's 64 t tank.

## Escape a star's exclusion zone ("Align with escape vector")

The charge puts a NEW cyan dot on the compass: the escape vector. It is not the route target. Filled dot = ahead, hollow = behind, hollow and centred = straight behind. If the star is in view, you are facing the wrong way. An on-screen marker labelled ESCAPE VECTOR also shows; steering onto it works when the compass reader fails.

1. `edlearn.ps1 advise escape` first: the best method depends on the star class and damage.
2. Starting point: `edalign.ps1 -Key Supercruise -BoostEvery 999` (full engine pips, full throttle, no boost, steers onto the dot while charging, retracts hardpoints, re-presses when a charge drops). Near a G star, facing away with a boost every 6 s and J pressed only once the FSD shows "Frame shift online" worked.
3. Never cancel the charge. Heat up to about 300% is acceptable; damage starts near 180%, the ship dies near 400%.
4. `edalign.ps1` does nothing if the ship is already in supercruise. Check the flags, not its message.
5. "OXYGEN DEPLETED IN" means life support is at 0%: Reboot/Repair (below).
6. Push-notify the player when the hull drops below 60% or life support fails.

## Supercruise approach and drop

- `edface.ps1 -Approach -Throttle SetSpeed50` keeps the target ahead and presses J when DISENGAGE shows. Read the HUD label with `edfollow.ps1 -Name '<label start>'` when the compass reader struggles against a bright planet.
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
- Supercruise Overcharge is for a few seconds; watch the fuel while it runs.
- Killing Elite in supercruise brings you back in normal space, far from where you were.

## Dock

1. Throttle to zero the moment the ship is inside 7.5 km (the player's rule), then request docking: `FocusLeftPanel`, `CycleNextPanel` twice to CONTACTS, the station is the first row, `UI_Right` to REQUEST DOCKING, `UI_Select` (or COVAS). Keeping 50% on through the request carried the ship from 6.75 km back out to 7.84 km. DockingDenied with Reason Distance just after the drop is normal: fly at the station about 20 s and ask again. Sometimes the request goes out by itself after the drop (COVAS or EDCoPilot); check the journal before asking twice. Once granted: `SetSpeedZero` and hands off; the Advanced Docking Computer flies.
2. Journal Music "DockingComputer" means auto dock engaged. Nothing within 10 s: check the docking computer's health in the right panel MODULES; at 0% Reboot/Repair revives it.
3. Distance to the station growing means it is not docking: `SetSpeedZero` at once.
4. Settlements: hardpoints retracted and confirmed first, request before getting close, never hover over a pad without permission. Weapons detected makes the settlement hostile and its turrets fire.

## Repair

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
- **Destination target obscured:** a star or body is between you and the target. Push-notify, fly sideways 20 to 40 s at 75%, turn back and charge. In an exclusion zone, escape first.
- **Interdicted or attacked:** stop and tell the player. Don't fight on their behalf.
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
