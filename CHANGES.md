# Changes

What changed in each version and why. Newest first.

## 2.11.3: Market search by system, planet and sector, pad sizes, Galaxy Feed map links, security review

- **Location search finds systems, planets and sectors.** The Location box now matches stations, systems, planets (and stars) and sectors as you type. A system opens every market in it; a planet opens its system's markets with the ones on that planet marked; a sector opens the markets of its nearest 30 populated systems, with the total count shown. Each list is split into In space and On the surface (settlements, surface ports and outposts), with type, where it is, pad, distance from the star and controlling faction, and a View market button that makes it the location. Fleet carriers are left out. Systems and sectors come from the map data and Spansh's search; stations in a system from Ardent Insight. New route GET `/api/market/system` (system, body or sector) and `places=1` on `/api/market/stations`. Why: a player knew the planet or sector they were flying to but not the station names.
- **Pad sizes written out.** Every pad shows as Pad: Small, Medium or Large instead of a single letter, in the Market tab, the active missions list, the station panel and what COVAS:NEXT reads.
- **Warning when the pad is too small for your ship.** Any station whose largest pad is smaller than your current ship needs (from the journal Loadout) shows "Pad too small for your <ship> (needs Large)" in the search list, the chosen location, the station panel and the system lists, and the system lists can hide those stations. Why: medium-pad outposts were offered to a large ship with no word of it.
- **Galaxy Feed alerts link to the map.** Each alert now has its system in its own column as a link, and how far it is from you in light years. The link opens the map on that system with only the powers the alert is about shown (the power holding the system and any power named in the alert), so the map is not crowded with all twelve; the map's power list turns the others back on. The map's system panel now shows its buttons, Plot route first, right under the system name instead of below the faction list, and Plot route keeps its name when COVAS:NEXT is off (it then copies the name for the galaxy map search). The diamond beside a system's name now lines up with the text, and a panel drawn twice at once no longer shows its buttons twice. Why: an undermining alert said where but not how far or what was around it, and the full map was too busy to read.
- **Markets from the System tab.** A scanned system now has an orange "Markets in this system" button beside its name. It opens the Market tab on that system's market list, split into In space and On the surface, with pads and the too-small warning. Why: after reading a system's factions, the next question is usually where to trade there.
- **Fix: a lead was called "behind".** When the faction you back led the campaign target, the System tab's first move said it was a negative number of points behind (FFMF "-7.8 points behind" Rackham at 43.9% to 36.1%) and that a conflict was close. It now says the faction leads by that many points and gives advice that fits the size of the lead: under 5 points a conflict can start, under 10 widen it, otherwise hold it. Being level or behind reads as before.
- **Size caps on every download.** Replies from EDSM and from the squadron server were read whole, so a broken or hostile server could fill memory; they now stop at 4 MB, and a squadron server's error text is cleaned and cut to 200 characters before it is shown. An update zip is refused when its files would unpack to more than 400 MB, before anything is written.
- **Simulator cache bounded.** The dashboard kept every scenario it built, one per system name asked for; it now keeps the 40 newest.
- **Sync server refuses oversize bodies up front.** A request that declares more than 256 KB is turned away before it is read.
- Reviewed and found sound: the dashboard only listens on this PC and checks the Host, the Origin and a secret key on every call; every SQL query uses placeholders; the pages put outside text in with textContent only under a strict CSP; names from the live feed, Ardent or teammates reach COVAS:NEXT only after a strict system-name check, and squadron data is marked as data; the sync server scopes every read and write to the caller's own campaign; no key or token is in the repository, the share zip, the dashboard's replies or the AI's messages.

## 2.11.2: active missions, the Market tab and a project page

- **Missions you carry now, in full.** The top of the Missions tab, `/active` in the dashboard, `active` in the Claude skill and "active missions" in COVAS:NEXT now read every active mission straight from the journal: what it asks for (goods and count, kills, passengers), wing progress from CargoDepot, what is already in your hold, how much is still to get, the hand-in station and its distance, time left, reward, and whether it helps our faction or the campaign target. The game's own mission list at login prunes anything finished while the advisor was not running. Why: the old list only said who a mission helped, so working out what a delivery still needed meant opening the game's transactions panel.
- **Where to buy the goods.** For a mission that needs goods you have to find (collect and mining missions, or a delivery still short), the advisor asks Ardent Insight for markets selling them within 100 ly of you and of the hand-in. It keeps only stations your ship can land at (pad size from the journal Loadout; fleet carriers left out) and ranks them by the whole trip: jumps to the market and on to the hand-in, distance from the star, how many runs your hold needs, the price, how old the market reading is, and the market system's threat and campaign standing (a market held by the campaign target ranks lower). Every market shows its stock, price, data date and threat. Lookups are cached for 15 minutes in `market_cache.json`.
- **Legs to plot.** Each mission lists its route as legs (buy at the market, then hand in), each with a Plot button, and every market row has one too. Plot goes through COVAS:NEXT one leg at a time, or copies the name when COVAS:NEXT is not running; with Safe routes on it opens the map's safe route instead. Only names from your own active missions board (or the map data) can be plotted.
- **Mission types like the game's board.** Above your missions sit buttons for All, Combat, Transportation, Freelance, Infiltration, Support and Thargoid, each with how many of your missions are of that type; clicking one shows only those. Source and return missions count as Transportation, mining and salvage as Freelance, on-foot hacking and theft as Infiltration, donations, rescues and reboots as Support, and Mission_TW_ work as Thargoid. Best missions to take has the same buttons: each suggested system counts under every type its recommended work falls in ("any missions" counts under all but Thargoid), and with a type picked the Take line lists only that type's work.
- **Enemy markets marked.** Every market the advisor suggests for mission goods is checked against your enemies: a system with anything known against you (wanted, hostile faction or rival power, threat from low up) or controlled by the campaign target carries a red Enemy label with the reason, and the buy leg of the route goes to the best market that is not enemy ground when there is one. COVAS:NEXT reads the safe markets first and names the ones to avoid. Cargo a delivery gave you and still in your hold no longer counts as goods to buy.
- **Where you took each mission.** Each active mission now carries the place you were when you accepted it: the station, or else the settlement and the planet it is on, or else the planet, or at least the system (`from_place`, with `from_system`, `from_body` and `from_station`). The journal never names where a mission came from, so the advisor follows you through Location, FSDJump, CarrierJump, Docked, Undocked, ApproachBody, LeaveBody, Touchdown and ApproachSettlement and takes the place at the moment of MissionAccepted. When a mission has no destination (donations, some on-foot work), the Missions tab and COVAS:NEXT say to hand it in there; otherwise the tab also shows "Taken at" unless it is the same station. Missions known only from the login list have none. Why: a player asked where to redeem a mission they had forgotten, and the journal checked on 2026-12-09 showed MissionAccepted has DestinationStation for collect, courier and salvage missions but nothing for Mission_AltruismCredits or on-foot contacts.
- **Market tab.** A new dashboard tab with a commodity search (nearest places to buy and to sell, within 60 ly), a Best to sell list for a station you trade at (it starts on the last station your campaign faction runs, Laconia Reclamation for FFMF), and every station's full rates on a click. Each good in Best to sell shows the nearest seller your ship can land at, the profit per ton and per hold, and that seller's alignment: its faction, allegiance and government, labelled Ours, Enemy (campaign target or anything known against you, with the reason) or Neutral. Your own stations' prices come from Market.json, saved per station in `market_snaps.json`; the rest from Ardent Insight with their age shown. New `ed_territory_market.py`, routes `/api/market/best`, `/api/market/station`, `/api/market/commodities`, `/api/market/commodity` and POST `/api/market/sell_at`. Why: a player wanted to see what to haul to Laconia and where to buy it, the way RS3GE shows Grand Exchange items.
- **Project page.** `docs/index.html` is a GitHub Pages site with a tab for every part of the advisor (install, voice assistant, dashboard, missions, market, map, simulator, Powerplay, galaxy feed, squadron, Claude skill, pilot, EDMC and EDCoPilot, data and privacy), in the dashboard's own look. The README links to it. Why: one long README was hard to find your way around.
- **Fix: "wanted" stayed after dying.** Fines and bounties are charged in the rebuy when you die, but the journal reader only cleared them on PayFines or PayBounties, so a settled docking fine kept showing "you are wanted by" its faction. A rebuy (Resurrect) now clears them.
- **Market labels only from your own settings.** A station is labelled Campaign faction (the faction you back, which need not be your own allegiance) or Campaign target only when its faction matches what you set on the Campaign tab; no other station gets a label. The automatic Enemy and Neutral labels are gone, and what was behind Enemy (wanted, hostile faction, rival power, threat) shows as a Caution line. Why: labels appeared without the player choosing them, and "Ours" was poor English.
- **Market tab reorganised into sub tabs.** Location, Compare two markets and Find a commodity each have their own view instead of one long page. Location replaces "Best to sell at": one box chooses any station (by name, or from those you docked at), shows its price source and alignment once, then Bring here (what it buys, with the nearest seller) and Buy here (what it sells), under one row of filters. Compared stations show once, under their boxes, instead of again above the table. Why: the comparison sat below a list of over 100 goods and the stations were listed twice.
- **Market tab: any station, wider range, comparison.** Best to sell now works for any station with a market, found by name (Ardent's station search, nearest to you first), not only stations you docked at. A Range menu (30 to 200 ly) sets how far to look for sellers. Station prices fall back to Spansh when Ardent has none or an older copy. New Compare two markets section: two stations side by side with the profit per ton each way, filters for type, sort high to low or low to high, mission goods only, and goods with no trade. Goods an active mission still needs carry a Mission label in every view. Station rates gained buttons to sell there or compare it. New routes `/api/market/stations`, POST `/api/market/radius` and `/api/market/compare`. Why: the tab only knew stations the player had visited and offered no way to weigh two markets against each other.
- **Fix: "null" in a station's rates.** A station run by a faction you did not label showed the word "null" under its faction in the rates panel. The empty line is now left out.
- **A station cannot be compared with itself.** The station already chosen as A is not offered for B (and the other way round), and Compare as A or B on that same station says to pick a different one.
- **Plainer labels and boxes.** The System tab tags factions "campaign faction" and "campaign target" instead of "ours" and "target", the Simulator's role menu says Campaign faction, and empty boxes say what they use ("Where you are") instead of "blank: where you are". The more-sellers button in Bring here is a short "+4" so the table fits without scrolling sideways.
- **Screenshots for every section.** The project page and the dashboard guide have new screenshots of every dashboard section, taken from a demo journal.
- **Proper names for goods and ships.** Goods show as the game names them ("Micro Controllers", "Agri-Medicines", "Liquid oxygen") instead of market codes like `microcontrollers`: names and categories come from the game's Market.json, else EDCD's FDevIDs commodity lists (cached a week in `commodity_names.json`). Categories use one spelling. The ship shows as "Anaconda Mk II", not `anaconda_mkii`.
- **Commodity names from Market.json read right.** The market writes `$indium_name;` in lower case where missions write `$Indium_Name;`, and the old parser left `indiumname`, so no seller was ever found for a good read from the market.
- **Dashboard's Claude command list** now includes `active` and `sweep`, which was missing.
- **Plot from the dashboard reaches the game.** Clicking Plot in the dashboard or the map now brings Elite to the front before COVAS:NEXT plots (new `ed_territory_focus.py`). Why: COVAS:NEXT plots by typing into the galaxy map, and Windows refuses a background program the switch to the game while you are using another window, so the keys and the typed system name went to the dashboard and the route never appeared (COVAS:NEXT log on 2026-12-08: "Failed to set game window as active", then "Failed to plot a route"). If Windows still refuses, the dashboard says to click into the game.

### Also: the pilot checks which flight assists the ship has

- **Assists read from the ship.** `edstate.ps1` now prints an `assists` line from the newest journal Loadout: supercruise assist, docking computer (advanced, standard or none), AFMU and fuel scoop, each counted only when fitted, switched on and above 0%. The skill reads it every time it is called and plans only with what is there, and the outcome memory records `sca` as a condition so advice matches the ship. Why: the pilot assumed supercruise assist on an Anaconda Mk II that has none.
- **Wrong rule removed.** The 2.11.1 procedures line "supercruise assist drops at a locked, centred station by itself" is gone. SupercruiseDestinationDrop is written for manual drops too, so it never proved an assist flew.
- **DISENGAGE seen by colour.** `Test-EdDisengage` now counts the prompt's bright blue pixels in the band above the compass (new `Get-EdBlueCount`, about 0.2 s a check) and keeps OCR only as a fallback. edface, edfollow, edrun and edapproach pick it up unchanged. Why: on 2026-12-07 Windows OCR returned empty text for every HUD region, so the old test never saw the prompt and the ship flew past Laconia Reclamation; the pixel count read 8 without the prompt and 77 with it, and pressed J at 936 km.
- **Live loop steers like the player.** `edlive.py` (face, escape) aims at where the compass dot really sits when the nose is on the target, dx -0.055 and dy +0.045, not the crop's middle (`centre` in `live\calib.json`). Close in it no longer holds the stick: it taps the yaw keys for 60 to 120 ms at least 0.28 s apart, and pitches in short mouse pulses (0.2 to 0.35 stick, out and back) with a 0.6 s pause for the ship to settle. A new `record` mode logs the player's raw mouse, keys, Status.json, journal and frames while they fly. Why: two recordings of the player (29,000 frames) showed the dot held within 0.03 of that point using 0.06 s yaw taps and small pitch nudges; the continuous PD hold swung past the target every time.
- **Approach speed and docking throttle.** Procedures now follow the player's rules: speed falls with distance (75% only for long cruises, 50% from a few kLs, 25% inside about 1,800 Ls), one loop steers and watches for DISENGAGE through the whole final approach, and the throttle goes to zero inside 7.5 km before docking is requested. The CONTACTS key sequence for REQUEST DOCKING is written out.

## 2.11.1: the pilot learns from watching the player

- **edwatch.ps1** records the player flying, with no input sent and no keyboard read: Status.json changes, journal events and a small screenshot of the Elite window every 2 seconds, into `%LOCALAPPDATA%\EDPilot\watch`. Afterwards the pilot turns what the player did differently into lessons. Why: the player flies these routes cleanly, and watching one hour of it taught more than the failed attempts did.
- **DISENGAGE found where it shows.** "PRESS [J] TO DISENGAGE" is small text just above the compass, not mid-screen. A new `Test-EdDisengage` reads that band at 3x zoom, and edface, edfollow, edrun and edapproach use it. Why: the old wide, low-zoom box never caught the prompt.
- **Procedures from the recording.** Supercruise assist drops at a locked, centred station by itself; J without a destination lock drops in open space; docking denied for distance just after the drop is normal, so fly closer and ask again; request docking from the left panel CONTACTS tab.
## 2.11.0: follow camera, mission board and safe routes

Goal of this release: get from "where am I" to "what do I take, and how do I get there without trouble" in one place.

- **Map camera: Free or On me.** A new Camera row in the map menu (and the `m` key). On me centres the view on your ship, orbits and zooms around it without panning, and follows you after each jump. Selecting anything, opening a map link or showing a route goes back to Free. Why: the map opened wherever it was last left, and finding yourself again after a few jumps meant searching for your own system.
- **Missions tab on the dashboard.** The best missions to take for your campaigns, nearest first among work of the same value. Each row says which faction to work for, which mission types count in that faction's state right now (an election wants courier, delivery and data missions; a war wants combat, or a pause when the plan sits wars out), whose missions to skip, today's mission count from an active plan, and stations you have docked at. A "Never work for" list, and the missions you carry now marked as helping or hurting. Also `/missions` in the dashboard and "best missions" in COVAS:NEXT. Why: the advice was spread over plans, targets, goals and the map's recommendations; the board joins them into one list sorted by value and distance.
- **Safe routes.** A toggle in the map menu and on the Missions tab. With it on, Plot route becomes Safe route: a jump route through known systems within your ship's jump range (read from the journal, or set by hand) that stays out of systems held by enemy powers (every power but ours, the enemy power only, or none) and the campaign's enemy factions. When there is no way round, it takes the route through the fewest enemy systems and says so. Safe hops are joined into legs you plot one at a time with Plot next leg, which moves on as you jump. A warning shows whenever it is on: safe routes can take more jumps, safety is not guaranteed, and sometimes there is no way round. Trips that leave populated space (over 1,500 ly) get the game's own route with that said. Why: a pledged commander crossing rival territory is a target, and the game's plotter only knows the shortest way.
- **Threat on every jump, from your standing.** The safe route planner reads your standing from the journal: your pledge (rank and merits), superpower reputation, reputation with every faction you have met, unpaid bounties and fines, and where you were interdicted, attacked or killed in the last 30 days. Every system gets a threat score (0 to 100, low to extreme) with its reasons: rival power territory weighted by its state and only when you are pledged, campaign enemy factions, hostile or unfriendly controllers, factions that want you, low superpower reputation, Anarchy and wars. The route takes the least total threat, lists every jump with its level and reasons, and colours the line green to red. The map's safe route settings show Your standing, and the Missions rows show each system's threat. Why: the same system is harmless for one commander and deadly for another, and avoiding a list of enemies said nothing about how dangerous each jump actually is.

## 2.10.0: flying skill that learns

Goal of this release: let Claude Code fly the ship reliably, and get better at it from its own successes and failures.

- **ed-pilot skill, beta** (`skills/ed-pilot`). Experimental: it will make mistakes. It logs each one with the conditions it happened under, so it stops repeating it and improves itself from its own memory. Text and voice commands for navigation, carried out by keyboard while the player is at the PC: launch, plot a route, jump, scoop, escape a star's exclusion zone, approach, drop and dock. One rule set: every game key through `edkey.ps1` (held scan-code keys, looked up in the live binds file), the mouse only in the galaxy and system maps with the view reset afterwards, the HUD compass for alignment, and the journal and Status.json for outcomes. Screenshots only when a decision depends on one. Why: the flying notes had grown contradictory rules (keyboard and mouse, two compass readers, screenshots for every step), and each flight broke on a different one.
- **Outcome memory** (`edlearn.ps1`). Every attempt is stored with its method, result and the game conditions (place, star class, hardpoints, heat, danger, mass lock, fuel, engine pips, hull, time since the jump). `advise` ranks the methods for an action by how they did under conditions like now and shows the lessons; `record` and `lesson` add to it; `review` finds methods that keep failing and the best one per star class, so the procedures get rewritten from evidence. Why: the same mistakes came back flight after flight because nothing remembered when a method worked.
- **Scripts record themselves.** edalign records each escape, edhop each scoop, jump and arrival, edface each approach and drop, edrun each step.
- **Safer hops.** edhop retracts hardpoints before the charge, cuts the throttle the moment the jump starts, and stops if the ship drops at the arrival star. edalign retracts hardpoints and does nothing when already in supercruise.
- **Steering back on the strict compass reader.** edtrack, edface and edalign read the compass with `Get-EdCompass`; the looser reader misread against bright planets. edtrack keeps turning the short way round when the target is behind.
- edfollow needs the target's label (`-Name`); edmouse refuses outside the maps; edrun is marked experimental and finds plans by name.
- **Data outside the skill.** Memory, logs, crops and plans live in `%LOCALAPPDATA%\EDPilot`, so updates never erase them. `install.py pilot-skill` installs the skill for standalone users and moves logs and plans out of an old skill folder.

## 2.9.0: frontier sweep

Goal of this release: find the best places to start along a whole border, not one system at a time.

- **Frontier sweep** (`sweep --power P`). Finds every rival system within reach of your power's space and ranks it on Powerplay and the BGS together. Powerplay picks compare the chance with the squadron and without it, count the exploited systems that lose support if an anchor drops, and reward cover from other underminers. The BGS search plays the built-in strategies and dozens of generated ones on each system with successive halving, scoring success minus a stealth penalty. A full border is tens of thousands of system and strategy pairs and close to a million simulated campaigns in a few minutes, on every core. Why: choosing where to start meant running the simulator by hand on systems picked by guesswork.
- **Missions first.** By default the sweep plans with missions instead of combat: 80% missions, the rest data and trade, no bounty hunting, and only elections fought. It also tries each strategy with each of the three factions most worth backing, since that decides whether a conflict is an election or a war. `--combat allow` brings combat plans back. Why: the squadron wants to win with missions and stay out of conflict zones.
- **Mission plans.** The top picks come with the missions to run: which faction, how many missions a day, the data and trade on top, what to do in a conflict and who never to work for, plus the Powerplay undermining for the same system and the hours it needs.
- Strategies can now name a third rival (`rival3`) in `alloc`.
- **Campaign plans** (`plans`). `plans apply` saves the sweep's top picks into the campaign as one plan per system: who to unseat, which faction to back, the strategy, the daily missions and the Powerplay undermining, and adds them to the targets. Each plan assumes the whole squadron, so one starts and the rest wait in a queue. `plans` prints today's work for the active plan, from the right phase for the day. Why: a sweep's picks had to be turned into a campaign by hand.
- **Daily review** (`plans review`). After each tick, checks every active plan on fresh journal or EDSM data: the gap and which way it moved, elections and wars (also from faction states when EDSM has no conflict record), the Powerplay progress, and the plan's odds from today against a new strategy search. It says keep going, switch, fly in for data, consider dropping, or won (and records the win so the model learns). `plans switch` adopts the better method, `plans resume` starts the next queued plan. Why: plans drift as other players move influence, and the sweep's estimates need checking against real station ownership.
- **Review after every tick.** The daily review can run on its own about 45 minutes after each tick (so EDSM has the new numbers) while COVAS:NEXT, EDMC or the dashboard is open. Switch it on with the tickbox in the dashboard, `plans auto on`, or by asking COVAS:NEXT. A lock file keeps it to one review per tick on a PC, however many of the three are running. The verdicts go to comms, and COVAS:NEXT reads them out and asks before switching a plan. Why: the plans need checking every day, and nobody should have to remember to.
- **Campaign plans in the dashboard.** The Campaign tab lists every plan with today's missions, the last verdict and buttons to review, switch to a better plan, start, pause or remove, plus Review now and the full last report. COVAS:NEXT gets `campaign plans` and `review the campaign`, and the dashboard `/plans` and `/review`.
- **Update bar.** The dashboard checks GitHub for a newer version a few times a day (one small public file; nothing about you is sent) and shows a bar with what is new. Download fetches the newest copy into its own folder in Downloads, checks it is a real copy of the advisor and newer than yours, and unpacks it. Then Install with Claude opens Claude Code in that folder with a fixed request to install it (it still asks before closing or restarting COVAS:NEXT), or Copy prompt for Claude puts the same request on the clipboard. Later hides the bar until the next version. Why: players only found out about updates by asking.
- **Shareable plans.** `plans export FILE` and `plans import FILE` pass a squadron's plans to teammates.

## 2.8.0: galaxy map

Goal of this release: see the whole territory at once, and know where to fly next without asking.

- **Galaxy map** (Map tab, also `map open` in the skill). A 3D map of every system from a galaxy dump (`map seed`), filled in as you and the galaxy feed see changes. Zoom from the whole galaxy down to one system, colour by faction, power or state, plot routes and see recent history. The frame rate is capped at 60 and never set lower. Why: the advisor knew the territory but could only describe it in text.
- **Adaptive quality.** On weaker PCs or without a graphics card the map steps down through four quality levels instead of stuttering, and steps back up when it can. An fps readout can be switched on in the map's corner.
- **Bookmarks and Share to squadron.** Save a view of the map, and share it with your squadron through the sync server.
- **Recommended for your goals.** A map toggle that marks the systems and sectors worth working for your campaign targets, your faction's close fights and thin leads, your goal and your power's acquisition and undermining range, with the missions to take in each. Why: the next move should be visible on the map, not worked out by hand.
- **Tidier Powerplay menu.** Powers you turn off fold away under "Show all"; the separate Powerplay legend is gone because the toggles say the same thing.
- **Command list.** Typing `/` in comms lists every command, grouped by where it works: the dashboard, COVAS:NEXT (phrases that run straight away), the Claude skill and EDMC. Arrow keys and Enter pick one.
- **Safer squadron data.** Squadron Powerplay reports stamped in the future are ignored, so they cannot outrank newer reports.
- The dashboard and EDMC plugin now show the right version number.

## 2.7.0: guided install

Goal of this release: paste the repo's address into Claude Code, say "install this", and have everything set up without reading a manual.

- **Installer** (`tools/install.py`). Checks the PC, copies the COVAS:NEXT plugin, the EDMC plugin or the Claude skill, writes the character, turns on the COVAS:NEXT settings the advisor needs (actions, the action cache, route plotting, optional EDCoPilot), closes and starts COVAS:NEXT politely and checks its log that the plugin loaded. Every step is safe to repeat and has a dry run. It backs up COVAS:NEXT's settings before each change, refuses to change them while COVAS:NEXT is running, and never reads or writes API keys. Why: setup was a dozen manual steps, and the character paste was the one most often done wrong.
- **Guided install guide** (`docs/INSTALL.md`, plus a root `CLAUDE.md` pointing to it). Tells Claude what to check, what to ask and what never to touch. During setup it asks whether to keep your current character, use the default one or describe a new personality.
- **Character rules block.** The prompt is now a marked block (`character-block.txt`) that sits under your own character text. Updates replace only the block and keep your personality; the old unmarked paste is found and replaced too. `character lint` warns about lines that fight the block, such as "never use tools", "always answer in detail" or "repeat the missions until I say stop". Why: players can make the ship's AI anyone they like without breaking the tools.
- **Default character** (`default-character.txt`): a calm, dry-witted flight officer, for players who have none.

## 2.6.0: a richer simulator, Powerplay weeks and EDMC

Goal of this release: simulate with the things that actually decide the BGS and Powerplay, measured from your own play where possible.

- **Exact station ownership.** Every Docked event saves the station's owner and its market, cartographics and genomics services (`stations.json`). Scenarios use your own docking first and EDSM for the rest, without fleet carriers. Why: trade, data and organic data only help the faction that owns the station where they are sold, and EDSM can be weeks out of date.
- **States and running conflicts.** Scenarios now carry active and pending states and any war or election already running, with its score and stakes. States change what each kind of work is worth (Boom, Lockdown, Civil Unrest and others, all editable in `model.json`), run out and give way to pending ones, and a faction over 75% expands. Several conflicts can run at once. The conflict type follows community rules: no elections for Anarchy factions, and civil war or war more likely by allegiance.
- **Measured work rate and activity mix.** The work log is split into sessions per commander, which gives real units per hour, what the squadron spends its time on, missions per hour, the average + per mission and merits per hour. Once 3 hours are logged the simulator uses these instead of guesses. New `rates` command.
- **Per-activity learning.** Observations now store how much of the work was missions, trade, data, organic data, bounties, black market, purchases and crime, and calibration fits what one unit of each is really worth. Teammates' observations carry the same fields through the sync server without a server change.
- **Powerplay simulator.** New `powerplay` command, COVAS:NEXT action ("simulate Powerplay") and dashboard section. It plays the coming weeks from a system's state, control progress, this week's reinforcement and undermining, acquisition progress and earlier weeks, with your squadron's merits on top, and gives the chance of holding, fortifying, reaching Stronghold, acquiring or undermining. Merit rates per state are learned from pairs of readings in the same week.
- **Choose what Powerplay learns from.** By default the Powerplay model learns only from your own jumps and your teammates' jumps, which are now shared through the squadron sync (no server change needed). A checkbox in the dashboard, or `pp-learning feed`, adds the live feed: it trains far faster but is unverified, because anyone can send reports to it. Each change relearns from scratch, so switching the feed off keeps nothing learned from it.
- **EDMC plugin** (`edmc-plugin/EDTerritory`). Members who use EDMarketConnector instead of COVAS:NEXT now log their work, docking and Powerplay readings, and can open the dashboard. It stands by while COVAS:NEXT runs, and every journal line is remembered so nothing is counted twice.
- **Safer saves.** Campaign, model and log files are written to a temporary file and swapped in, so a crash cannot leave half a file.
- **Dashboard.** Plain tags instead of boxed ones, a notes list under the simulator ranking, stations and services in the factions table, and a Powerplay section.

## 2.5.0: dashboard

Goal of this release: see and steer everything in one window instead of only through voice and text in COVAS:NEXT.

- **Dashboard window** (`ed_territory_dash.py`, `dashboard/`). Say "open the dashboard", or run `ed_territory.py dashboard` without COVAS:NEXT. Sections: Campaign (form, target list in flight order, goals, merits), System (influence bars, states, close pairs, quiet moves, Powerplay, history chart), Galaxy feed (status, alerts, faction, power and region lookups), Simulator, Squadron, Work log. Styled after the cockpit HUD. Guide with screenshots of every section: [docs/DASHBOARD.md](docs/DASHBOARD.md).
- **Simulator replay.** The simulator can now record each day of a run. The dashboard ranks every strategy, then plays a sample run day by day: influence lines move, conflicts are shaded, control changes are marked and an event list follows. Squadron size, hours, work rate, days, goal, faction roles and starting influence can all be changed to try "what if". These runs are not saved to the simulator history.
- **Comms panel with commands and voice.** It mirrors the conversation with the assistant and shows live alerts. Plain text typed or spoken there goes to COVAS:NEXT exactly like its own chat box, so the assistant can answer and use its ship controls. Text starting with `/` runs an advisor command directly, without the AI.
- **Locked down to this PC.** It listens on 127.0.0.1 only, every request needs a secret key, foreign Host and Origin headers are refused, bodies are capped, and the page loads nothing from the internet under a strict content security policy.

## 2.4.2: live data treated as unverified

Fixes from a second security review.

- **The two report check was not a security control.** The uploader ID in an EDDN message is chosen by the sender, so one person can send the same forged report under two IDs and have it "confirmed". The check stays, because it filters out buggy and stale clients, but nothing relies on it for trust any more.
- **Live data never reaches anything saved or learned from.** The change report snapshots, the simulator's observations, automatic campaign results and simulator scenarios now use EDSM and your own journal only. Live data is still used for briefs, lookups and alerts, where it is labelled as unverified player reports, and the assistant is told to say so when it matters.
- **Confirmation compares the whole record.** A second report now has to match every faction, state, conflict and Powerplay number, not just the headline figures.
- **Future timestamps are clamped** to the time the report arrived, so a forged report cannot stay "newest" forever.

## 2.4.1: live feed hardening

Fixes from a security review of 2.4.0.

- **Two reports before anything counts.** Anyone can post to EDDN, so one forged report could have steered a brief, a change report snapshot, the simulator's observations or even an automatic campaign win. A system's live picture now counts only once a second, different uploader reports the same numbers. Briefs, change reports, history and alerts use confirmed pictures only; a lone disagreeing report is shown as unconfirmed and never replaces a confirmed one.
- **Strict timestamps and numbers.** The report time is rebuilt from the parsed time instead of stored as sent, so extra text cannot ride along into a brief. Population, system address and position must be real numbers or the report is dropped.
- **No decompression bombs.** Messages are capped at 1 MB after decompression and 1 MB on the wire.

An existing `live.db` is upgraded in place.

## 2.4.0: live galaxy feed

Goal of this release: see the galaxy as it changes, not as EDSM last saw it.

- **EDDN listener** (`ed_territory_live.py`): while COVAS:NEXT runs, the advisor listens to EDDN, where other players' uploaders send every system arrival, and keeps the latest influence, states, conflicts and Powerplay numbers of every populated system it hears in `live.db`. It uses COVAS:NEXT's bundled pyzmq, or a small built-in ZeroMQ client when that is missing, so nothing extra needs installing. Why: EDSM can be days old and carries no Powerplay data; the feed is minutes old and has reinforcement and undermining totals.
- **Fresher briefs and change reports.** A system heard live in the last 6 hours is briefed from the feed; otherwise the newer of the feed and EDSM is used, and the brief says which.
- **Faction and power lookups.** "Where is Faction X present" lists every system heard with that faction, and "which Aisling Duval systems are under pressure" lists a power's systems by undermining against reinforcement.
- **Alerts.** Spoken when a target or the home system changes hands, our or the target faction heads into war, civil war or election, a system our power controls tips into being undermined, or Powerplay control of a target changes. Smaller moves (the target faction gaining 2 points or more, our faction losing 2 or more, Expansion or Retreat) are kept for "any alerts". At most one announcement every ten minutes, and never on a system's first report.
- **History** for the campaign's systems and for systems with our or the target faction or power, kept 90 days.
- **Command line** `live` with listen, status, system, faction, power, region, alerts and history. `live listen` runs on its own, so an always-on PC or server can keep building the picture while nobody plays.
- **docs/LIVE.md**: what it does, alerts, coverage limits, privacy and how to turn it off (`no_live.txt` in the plugin folder).

### Safety

Listening is read only and anonymous. Feed text comes from other players' uploaders, so names are shortened and stripped of markup before they are stored, and alerts reach the assistant labelled as data. Legacy galaxy data, test feeds and reports older than an hour are ignored.

### Token cost

About 80 tokens more per request: the `live` action and a `power_name` field on `territory_intel`. Two new phrases skip the tool-picking step: "any alerts" and "live status". A spoken alert costs one AI call, at most every ten minutes.

## 2.3.0: work logging that counts what the BGS counts

Goal of this release: log squadron work the way the game scores it, so the simulator learns from correct numbers. The approach follows the journal format and the counting BGS-Tally made standard.

- **Negative missions fixed.** The journal writes a mission's influence as + marks and puts the direction in a separate `Trend` field, so a mission that lowers a faction still shows `+`. These were logged as gains. Now a Down trend counts against that faction. Why: negative pressure strategies were teaching the model the opposite of what happened.
- **Effects filed under the right system.** A mission's influence can land in a different system from where it was handed in. Each effect now goes to the system it names, using system addresses remembered from your jumps.
- **Failed and abandoned missions** count -1 for the faction that gave them.
- **Election and war missions** with no influence data are marked as conflict work instead of logging nothing.
- **Trade by bracket.** Sales keep their demand bracket, purchases are logged with their stock bracket, and black market sales are kept separate and counted against the station's faction.
- **Bounties per faction.** A voucher's credits are split between the factions that issued them, and vouchers cashed at a fleet carrier count at half effect. Combat bonds are logged as conflict work.
- **Conflict zone wins.** A kill bond within five minutes of dropping into a space conflict zone, or of approaching a settlement, records one win of that size for the awarding faction.
- **Murders** count -1 against the victim's faction, because negative strategies depend on them.
- **Tick stamps.** Every entry carries the BGS tick it happened in, from tick.edcd.io (refreshed every five minutes while COVAS:NEXT runs). `changes` now pairs exactly the work done between the two checks' ticks with the influence change, and records nothing when no tick passed. Why: influence only moves at the tick, so pairing by clock time mixed up days.
- **Powerplay merits** are tallied per system for the current Powerplay week and shown with campaign status.

Old log entries are kept as they were. Squadron members on older versions still sync; they see the new kinds of work as plain entries.

### Token cost

Unchanged. One optional merits sentence is added to campaign status when you earned merits this week.

## 2.2.1: security fixes for squadron sync

Goal of this release: close the problems a full security review found in the squadron server and the plugin's sync code.

- **Removing a member now replaces the invite code.** Before, a removed commander still knew the code and could join again under another name. Why: "remove" has to actually keep someone out.
- **Create key and rate limits on the server.** A server can require a create key (`CREATE_KEY` secret) to start campaigns. Creating and joining are limited per connection, each member per minute, and each member to 5,000 synced entries a day. Why: the server address is in every invite, and without limits anyone could use up the free Cloudflare plan and take the squadron's server offline for the day.
- **Stricter https check.** Addresses with a user name part, like `http://localhost:80@example.com`, could pass as a local test server while really connecting elsewhere over plain http. They are now refused.
- **Bounded syncing.** The plugin stops a download that makes no progress and keeps at most 20,000 of teammates' simulator entries. Why: a broken or hostile server could otherwise freeze the assistant or fill the disk.
- **Squadron goal text cleaned** before the assistant reads it, like every other piece of teammate data.
- **Unique names enforced by the database**, so two people joining at the same moment cannot end up with the same name.
- **Page size checked.** A negative page size no longer returns a whole table in one request.
- **Builds never include personal files.** The share zip now skips campaign data, `sync.json` (your token), `create_key.txt` and simulator data even if they sit in the plugin folder.

Upgrading a server you already deployed: run the two lines in `docs/SQUADRON.md` under "Upgrading the server", then deploy.

## 2.2.0: squadron campaigns

Goal of this release: let a whole squadron run one campaign together, with invites, instead of each commander keeping a separate copy.

### What was added

- **Squadron sync server** (`server/`): a small Cloudflare Worker with a D1 database that the squadron hosts itself, on Cloudflare's free plan. Why: a shared campaign needs one place everyone can reach, and hosting it yourselves keeps the plan out of anyone else's hands.
- **Create, invite, join**: the owner creates a campaign and gets an invite like `ABCD-EFGH@server`; anyone with it can join, by voice, chat or command line. Invites can be renewed and members removed. Why: joining has to be one step, and a leaked code has to be easy to shut off.
- **Roles**: owner, officers and members. Only the owner and officers can change settings, targets and the squadron goal. Why: so the plan cannot drift when ten people talk to their assistants at once.
- **Shared plan**: factions, powers, goal text, home system, target list and the strategy in use are kept in step for everyone.
- **Squadron goals**: a goal counted across every member, with each commander's share. Personal goals still work and stay private.
- **Shared work log**: everyone's automatically logged work is sent to the server in the background. Squadron status shows who did what today.
- **Pooled learning**: the simulator's observations and real campaign results are shared, and `changes` counts teammates' work when it measures what moved influence. Why: the simulator learns several times faster from a whole squadron, and one person's view of a system misses everyone else's work.
- **Works offline**: if the server cannot be reached, work waits in an outbox and is sent later. Nothing in game waits on the network.
- **docs/SQUADRON.md**: how to use it, server setup, what the server stores and the privacy notes.

### Privacy

The server stores campaign data and in-game commander names only: no emails, account names, real names or IP addresses. Each member has a private token, stored on the server only as a hash. The server address appears in invites, so the guide explains how to keep a personal name out of it.

### Security hardening (from a review before release)

- The plugin only talks to the server over https (plain http only for a test server on the same PC), because every request carries a member's token.
- Commander names are unique within a campaign, so removing or promoting someone by name can never hit the wrong person.
- Everything that comes from other players is shortened, stripped of markup and labelled before the AI reads it, and teammates' free-text notes are not passed on. Why: shared data reaches your assistant, and a teammate should not be able to slip instructions into it.
- Removing, promoting or demoting members, renewing the invite and leaving need the commander to say or type the exact confirm phrase, like "confirm remove Charlie Nine" with the full commander name. The plugin reads the commander's real message from COVAS:NEXT and compares it word for word, so the AI cannot confirm by itself or get a yes for something the commander did not hear.
- The server keeps only short, flat fields per entry and rejects oversized ones, instead of cutting them mid-way, so a bad entry can never break syncing.

### Token cost

The squadron actions add about 140 tokens to the tool list sent with each request (558 characters of schema). Two new phrases skip the AI's tool-picking step: "squadron status" and "what's the invite code".

## 2.1.0: outcome simulator that learns

Goal of this release: try takeover strategies against real data before committing a week of squadron time to one, and have the tool get more accurate the more you play.

### What was added

- **Scenario export** (`scenario`): saves everything a simulation needs as a JSON file: faction influence, governments, states, how many stations each faction owns (from EDSM), population, the campaign roles and the squadron's daily effort. Why: a frozen snapshot lets you compare strategies fairly and edit what-ifs by hand.
- **Simulator** (`simulate`, and "simulate this system" in game): plays each strategy out hundreds of times over a set number of days with random background traffic, then ranks strategies by success chance, days to success and footprint. Seven built-in strategies, plus custom strategies as JSON with phases, effort splits, negative pressure and conflict behaviour. Why: comparing direct pushes, dilution and negative pressure on the same numbers shows the trade-off between speed and visibility instead of guessing.
- **Learning**:
  - Work logs now keep the raw size of each piece of work (+ count per faction for missions, credits for trade, data and bounties).
  - `changes` pairs that work with the influence change seen at the next check and stores it as an observation.
  - `calibrate` refits the model from those observations.
  - When a target system flips to our faction while a strategy is set, the win is recorded automatically. Failures can be recorded with `outcome`.
  - Rankings blend real results with simulated ones.

  Why: Frontier's BGS formula is not public. The only way to get accurate numbers is to measure your own results, and this does it without extra work.
- **`learnings`**: shows what the model has learned, the real win record per strategy and which strategies the simulator ranks best most often.
- **Campaign strategy field**: set which strategy the squadron is running, so real results are credited to it.
- **docs/SIMULATOR.md**: file formats, how a simulated day works, how learning works, and the limits.

### Fixed during testing

- A conflict day could be credited to the wrong faction when our faction was listed second in the pair, which made "election only" look better than fighting. Fixed before release, and the results now rank as expected.
- A faction overtaking the controller now triggers a conflict even when it jumps past the 5-point window in a single day.
- Calibration always shrinks toward the built-in starting values, so running it twice gives the same answer. Background noise is measured only in systems where nobody logged work.

### Token cost

The simulator adds two words to the `territory_intel` action list and one field to `territory_campaign`. All the simulation runs on your PC and costs no tokens; only the three-line result is read back to the AI.

## 2.0.0: lower token use, Claude Code plugin

Goal of this release: get the same results while sending far less text to the AI on every request, and make the Claude side easy to install and update.

### Why tokens mattered

The plugin's own code runs on your PC and costs nothing. What costs tokens is what COVAS:NEXT sends your AI provider on **every** request: the description of every tool, the character prompt, and a status block. Version 1.1 added about 2,160 tokens of that overhead to every single request, even "deploy landing gear".

Measured overhead added by this plugin per request (characters divided by four, the usual rough estimate):

| | 1.1 | 2.0 |
|---|---|---|
| Tool descriptions | about 1,560 tokens (12 tools) | about 810 tokens (4 tools when undocked), about 860 when docked |
| Character prompt | about 600 tokens | about 150 tokens |
| Total | about 2,160 tokens | about 960 tokens |

That is roughly 55% less on every request, before the phrase cache below.

### What changed in the COVAS:NEXT plugin

- **Twelve tools merged into five** (`territory_intel`, `territory_campaign`, `territory_targets`, `territory_station`, `territory_goal`). Each takes an `action` field instead of being its own tool. Why: every tool's description is sent with every request, so fewer, shorter tools cost less. Nothing was removed; every old command is still an action.
- **Station tool only while docked.** `territory_station` uses COVAS:NEXT's built-in `in_station` type, so it is not sent at all while you fly. Why: no point paying for a tool that cannot be used.
- **Phrase cache.** Fourteen common phrases ("brief me", "what changed", "next target", "goal status" and others) are pre-filled in COVAS:NEXT's own action cache. When you say one, COVAS:NEXT calls the tool directly and skips the AI's tool-picking call; only the short spoken reply uses the AI. Why: it removes a whole AI call for the things you say most. This uses COVAS:NEXT internals, so if a future COVAS:NEXT version changes them the plugin simply skips the cache and keeps working.
- **Leaner tool schemas.** The automatic "title" entries that Python adds to every field are stripped before the tool list is sent. Why: about 600 characters of text the AI never needs.
- **Shorter character prompt.** It now holds only the strategy order, the "never invent numbers" rule, the route-plotting hint and the answer length. Tool usage moved into the tool descriptions. Why: the prompt is sent every turn; tool descriptions are needed anyway.
- **Shorter status line.** One compact line ("us X vs Y; goal 3/8 missions") and only while a campaign is set. Target lists are no longer repeated every turn.
- **One announcement per goal.** The halfway announcement was removed; the assistant only speaks up when a tracked goal is finished. Why: each announcement is a full AI call.
- **Change report.** New `changes` action compares every target system (plus home) with the last check and lists what moved: influence changes of a point or more, new states, factions arriving or leaving, controller changes. It writes `report.txt` and works without any AI, so it can be scheduled after the daily tick.
- **Region scan defaults to where you are.** If no centre is given it uses your current system, then your home system.

### What changed on the Claude side

- **The repo is now a Claude Code plugin and marketplace.** Friends who use Claude Code install with two commands and update with one (see README). Why: no more copying folders by hand after each change.
- **The standalone skill stays.** `python tools/build.py` builds the plain `elite-territory` folder and the share zip from the same source, so both versions always match. Why: some people prefer a folder they control with no automatic updates.
- **Skill layout moved** to `skills/elite-territory/` (the place Claude Code plugins look for skills). The script finds the shared code whether it runs from the plugin, the standalone folder or the COVAS:NEXT install.
- **New CLI command** `changes` for the no-AI change report.

### Upgrading from 1.1

- Copy the new `covas-plugin/EDTerritory` folder over the old one in `%APPDATA%\com.covas-next.ui\plugins\` and restart COVAS:NEXT.
- Replace the old character prompt block with the new one from `covas-plugin/character-prompt.txt`.
- Your campaign, targets, goal and log are kept; the file format did not change.

## 1.1.0: voice commands for targets, routes, stations and goals

- Target list and "take me to the next target", which hands the route to COVAS:NEXT's own `plotToTarget`.
- Station advice and mission review.
- Goal tracking that counts missions, trade, data and bounty handins from game events, and automatic work logging.
- README gained a step-by-step explanation.

## 1.0.0: first version

- COVAS:NEXT plugin with system brief, region scan, campaign, work log and playbook.
- Claude skill using the same code.
