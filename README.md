# ED Territory Advisor

A strategy assistant for Elite Dangerous squadrons who want to take over systems and whole regions through the background simulation (BGS) and Powerplay, with as little open combat and as small a footprint as possible.

It comes in three forms that share the same code:

- **COVAS:NEXT plugin**: gives your in-game voice assistant (COVAS:NEXT, which some call Clovis) new tools, plus a dashboard window with every stat, the campaign setup, a live simulator replay and a command line to your ship. Works with any AI provider COVAS:NEXT supports, including OpenAI, and can speak through EDCoPilot. This is the main piece.
- **Claude Code plugin** (optional): the planning skill for Claude Code, installed and updated with one command.
- **Standalone Claude skill** (optional): the same skill as a plain folder, for people who do not want plugin updates.

Pick one of the two Claude options, not both, or Claude Code loads the skill twice.

There is also an optional navigation skill in beta, **ed-pilot** (`skills/ed-pilot`), for Claude Code on Windows: text and voice commands for navigation ("plot a route to X", "jump", "dock"), carried out while you are at the PC. It is experimental and will make mistakes; it logs each one with the conditions it happened under, so it stops repeating it and improves itself from its own memory. It comes with the Claude Code plugin; standalone users add it with `python tools/install.py pilot-skill`. See [Flying skill](#flying-skill-ed-pilot) below.

**[Open the project page](https://operation-lipstick.github.io/ed-territory-advisor/)** for a tab by tab guide to every part, in the same look as the dashboard.

See [CHANGES.md](CHANGES.md) for what changed between versions and why.

**Quick install:** open Claude Code on the PC you play on, paste this repo's address and say "install this". Claude follows [docs/INSTALL.md](docs/INSTALL.md): it copies the plugins, sets up COVAS:NEXT, asks how you want your ship's character, and checks that it all loaded. It asks before changing anything and never touches your API key.

## What it does

Ask your assistant in plain speech or type it in chat. It picks the right tool on its own.

| Ask something like | What happens |
|---|---|
| "Brief me on this system" | Every faction's influence, government, active and pending states, running wars or elections with days won, and Powerplay progress, ending with recommended quiet moves. |
| "What's the situation in Gongali?" | Same brief for any system, using EDSM data (can be hours or days old). |
| "Scan 30 light years around our home" | Who controls every populated system in range, and which systems the target holds. |
| "What changed?" | What moved in your target systems since the last check. |
| "What's the playbook on elections?" | Tactics on a topic. |
| "Set our campaign: our faction X, target Y, our power Z" | Saves the campaign so every later answer is tailored to it. |
| "Campaign status" | Campaign, targets, goal progress and recent work. |
| "Check my missions" | Sorts your active missions into ones that help us and ones that help the target. |
| "Add Gongali to our targets" | Keeps an ordered list of target systems. |
| "Take me to the next target" | Picks the next target and plots the route with COVAS:NEXT's own route plotter. |
| "What should I do here?" (docked) | Whose station it is, whether to sell data or trade here, and whose missions to take or skip. |
| "I'm going to run 8 missions for our faction" | Counts each one as you complete it and tells you when you're done. |
| "Simulate this system" | Plays seven takeover strategies out hundreds of times on the current data and names the best three, with success chance, days and how visible each is. |
| "We're running dilution" | Saves the strategy in use, so real results train the simulator. |
| "What has the simulator learned?" | Model values, real win record per strategy, most successful strategies. |
| "Create a squadron campaign" / "Join campaign ABCD-EFGH@server" | Shares one campaign with your squadron: same targets and plan, everyone's work counted, pooled learning. |
| "Squadron status" | Members, the squadron goal with each commander's share, teammates' work today. |
| "Open the dashboard" | Opens the dashboard window: campaign forms, system scans, galaxy feed, the simulator played out day by day, squadron, work log, and a comms panel to type or speak to your ship. |

Missions, trade, data, bounty handins, conflict zone wins and negative work (failed missions, black market sales, murders) are logged automatically from game events, so nobody has to report their work. Each entry carries the BGS tick it happened in, and Powerplay merits are tallied per system for the week.

## How it works, step by step

Say you jump into a system and ask "Can we take this one?":

- COVAS:NEXT turns your speech into text and sends it to your AI provider with the list of available tools.
- The AI calls `territory_intel` itself.
- The plugin runs on your PC, reads your newest game journal and pulls the faction data the game wrote when you arrived.
- It runs the analysis and hands a short text report back to the AI.
- The AI turns the report into a spoken answer.

The AI never guesses influence numbers. They come straight from the game, or from EDSM for systems you are not in.

Some common phrases skip the AI's tool-picking step entirely, through COVAS:NEXT's own action cache: "brief me", "what changed", "simulate this system", "run the simulator", "campaign status", "check my missions", "squadron status", "what's the invite code", "next target", "list targets", "goal status", "how many left", "any alerts", "live status", "open the dashboard", "station advice", "what should I do here".

When you ask to go somewhere, the plugin only picks the system. The route is plotted by COVAS:NEXT's built-in `plotToTarget` action. The plugin never presses keys itself.

### Tools the assistant can call

| Tool | Actions | When it is offered |
|---|---|---|
| `territory_intel` | brief, region, changes, playbook, simulate, learnings, live, dashboard | always |
| `territory_campaign` | show, set (including strategy), log, missions, and squadron: squadron, create, join, leave, invite, new_code, remove, promote, demote | always |
| `territory_targets` | list, add, remove, clear, next | always |
| `territory_station` | (none) | only while docked in your ship |
| `territory_goal` | start, status, stop (personal or squadron) | always |

All tools need **Actions** turned on in COVAS:NEXT, the same switch its own ship controls use.

### What the character prompt does

It is a short rules block sent with every request: the strategy order (dilution, elections, starving the target, combat last), the rule never to invent numbers, to chain route plotting, and to keep spoken answers to two sentences. Everything else lives in the tool descriptions.

The block sits under your own character text, between two marker lines. Above it the personality is yours: name, voice, humour, backstory, language. The tools work the same with any of that. Updates replace only the block. What weakens the advisor is character text that fights the block, such as "never use tools", "always answer in detail", "you love war" or "repeat the missions until I say stop". `python tools/install.py character lint FILE` warns about those. Details in [docs/INSTALL.md](docs/INSTALL.md#character-prompt).

### The Claude skill

The same analysis from Claude Code, for longer planning between sessions ("plan our week across these six systems"). It reads and writes the same campaign file, so targets and goals set in Claude show up in game and the other way round.

### The change report

`python skills/elite-territory/scripts/ed_territory.py changes` compares every target system with the last check and writes `report.txt` next to the campaign file. It needs no AI at all, so you can schedule it after the daily tick with Windows Task Scheduler. Asking "what changed?" in game runs the same check.

### The outcome simulator

Exports a snapshot of a system as a JSON scenario, plays built-in or custom strategies out hundreds of times, and ranks them by success chance, speed and footprint. It knows which faction owns each station and which services it has (from your own docking, else EDSM), plays out faction states and wars or elections already running, and uses your squadron's real work rate and activity mix. It learns from your logged work, what each kind of work is really worth, the influence changes seen after each check, and real campaign results. It also simulates Powerplay weeks: the chance of fortifying, holding, acquiring or undermining a system, from its state, this week's totals and your merits per hour. Full guide: [docs/SIMULATOR.md](docs/SIMULATOR.md).

```
python skills/elite-territory/scripts/ed_territory.py simulate Gongali
python skills/elite-territory/scripts/ed_territory.py simulate scenario.json --strategies direct,examples/strategies/slow_dilute_then_strike.json
python skills/elite-territory/scripts/ed_territory.py powerplay Lave --goal fortify
```

### Dashboard

![Dashboard simulator replay](docs/images/dashboard-replay.jpg)

Say "open the dashboard" and a window opens with everything in one place: the campaign as a form, a Missions list of the best missions to take for the campaigns (nearest first, with optional safe routes), the target list in flight order, goals, system scans with influence bars, the galaxy feed, the squadron, the work log, and the simulator, which plays a sample run of each strategy day by day so you can watch influence move and conflicts start and end. The comms panel mirrors the conversation with your assistant; type there or press the microphone, and plain text goes to COVAS:NEXT (which can also fly the ship) while `/` commands run the advisor directly. It runs only on your PC. Full guide with a screenshot of every section: [docs/DASHBOARD.md](docs/DASHBOARD.md).

```
python skills/elite-territory/scripts/ed_territory.py dashboard
```

Typing `/` in comms lists every command, grouped by where it works.

### Galaxy map

The dashboard's Map page shows the populated galaxy in 3D, coloured by faction or power, with your campaign targets, your route, wars and elections, and amber marks where the advisor recommends you work next. It needs a browser with WebGL and nothing else to install; the first time it offers to fill the whole galaxy from a galaxy dump. What it needs, how to use it and its keys: [docs/MAP.md](docs/MAP.md).

### Trips

The dashboard's Trips tab plans a route of many stops with Spansh (neutron highway, Road to Riches, exobiology, fleet carrier, trade) or the safe route planner, shows it on the map, and with Follow ticked plots each next stop in the game when you arrive. Every stop and the game's own jumps are checked for threat, and on arrival it warns when the next jump is likely behind the star.

### Live galaxy feed

While COVAS:NEXT runs, the advisor listens to EDDN, the network other players' uploaders send every system arrival to, and keeps the latest influence, states and Powerplay numbers of every populated system it hears. Briefs use it when it is fresher than EDSM (labelled as unverified player reports; the change report, the simulator and campaign results never do), and you are warned when a target changes hands, our or the target faction heads into a conflict, or a system our power controls starts being undermined. Ask "any alerts", "where is Faction X present" or "which Aisling Duval systems are under pressure". Full guide: [docs/LIVE.md](docs/LIVE.md).

```
python skills/elite-territory/scripts/ed_territory.py live listen
python skills/elite-territory/scripts/ed_territory.py live faction "Our Faction"
```

### Squadron campaigns

One commander creates a campaign and shares an invite like `ABCD-EFGH@sync.example.com`; everyone who joins gets the same targets and plan, their work counts toward a squadron goal, and the simulator learns from all of them. Owners and officers steer the plan; members add work. It runs on a small server your squadron hosts on Cloudflare's free plan (code in `server/`). Full guide, including the one-time server setup: [docs/SQUADRON.md](docs/SQUADRON.md).

### What it does not do

- The advisor does not fly, fight, accept or complete missions, or repeat any activity for you. (The separate ed-pilot skill carries out navigation commands you give it while you are at the PC.) Goal tracking only counts what you do yourself. Ship commands you type or speak in the dashboard go to COVAS:NEXT, which carries out that one command, the same as in its own chat.
- It sends nothing anywhere except EDSM lookups by system name, and, only if you join a squadron campaign, campaign data and your commander name to your squadron's own server.
- It cannot read the mission board itself (the game does not log it), so it tells you which factions' missions to pick.

Playbook topics: layers, influence basics, raise influence, quiet pressure, conflicts, states, elections, dilution, regional campaign, powerplay, undermining, opsec.

## Data flow

```
Elite Dangerous ──writes──> Journal files (your PC)
                                 │
EDDN live feed ───> live.db   │
EDSM public API ──────────┐      │
                          v      v
                 ed_territory_core.py  (analysis + playbook)
                    │                        │
     COVAS:NEXT plugin (EDTerritory.py)   Claude skill (scripts/ed_territory.py)
                    │
         your AI model (OpenAI etc.) decides when to call a tool
                    │
         spoken reply, through COVAS:NEXT or EDCoPilot voice
```

- **Journal**: the game writes every jump to `Saved Games\Frontier Developments\Elite Dangerous`. The jump event holds exact faction influence, states, conflicts and Powerplay progress for the system you arrive in.
- **EDDN live feed**: other players' system arrivals, relayed in real time and kept in `live.db`. Used for briefs on systems you are not in when it is fresher than EDSM, for faction and power lookups, and for alerts, always labelled as unverified. Includes Powerplay data.
- **EDSM**: used for systems you are not in when the live feed has nothing fresher, region scans, simulator scenarios and the change report. No Powerplay data.
- **Analysis**: flags faction pairs within about 5 points (conflict risk), factions near 75% (expansion) or under 2.5% (retreat), compares your faction to the target, then suggests a method: close the gap, dilute a dominant faction, steer toward an election, or block an expansion.
- **Campaign file**: `%APPDATA%\com.covas-next.ui\plugin_data\EDTerritory\campaign.json`. Each player has their own.

## Strategy in one paragraph

Influence in a system always adds up to 100%, so every point you give a rival comes out of the target. Raise our faction and its rivals instead of attacking the target directly, give the target no work at its stations, and steer conflicts toward elections, which are won with missions, trade and data rather than combat. Hold negative actions (mission failures, loss trades, settlement crimes) for late in a push and use them in small doses. Spread work over several days and several commanders so the influence curve looks like normal traffic. The thresholds are community observations, so check them against current patch notes.

## Install

### What each person needs

- Elite Dangerous on Windows
- [COVAS:NEXT](https://ratherrude.github.io/Elite-Dangerous-AI-Integration/) set up with an AI provider (their own API key), with Actions turned on
- Optional: EDCoPilot, Claude Code, Python 3.10 or newer (for the Claude skill and the change report)

### Guided (recommended)

Paste this repo's address into Claude Code and say "install this". See [docs/INSTALL.md](docs/INSTALL.md) for what it does. Or give anyone [install.md](install.md): they drop it into their Claude Code and say "install this", and it installs or updates and restarts COVAS:NEXT. You still install the apps, type your API key into COVAS:NEXT and pick your microphone and voice yourself.

When a new version is out, the dashboard shows an update bar with what is new. **Download** fetches it from GitHub into your Downloads folder, and **Install with Claude** opens Claude Code there to install it and restart COVAS:NEXT, asking before it closes anything. Without Claude Code on the PC, **Copy prompt for Claude** gives you the same request to paste.

Every step is also a command you can run yourself, from the repo folder:

```
python tools/install.py status
python tools/install.py covas-plugin
python tools/install.py character apply --mode keep
python tools/install.py covas-settings
python tools/install.py verify
```

Settings changes need COVAS:NEXT closed; `install.py` backs up its settings file before each change.

### Territory Advisor app (Windows installer)

The app runs everything on its own, without COVAS:NEXT: the dashboard, the map, voice, the microphone and the advisor AI. Run **TerritoryAdvisor-Setup-<version>.exe**: it brings its own Python and lets you pick the parts (Edge voices, quick Windows voices, microphone and speech model, beta pilot pad), each with what it gives and what you go without. Build it with `python tools/build_installer.py` (needs Inno Setup 6 and Python 3.14 with the optional packages installed).

Without the installer: unzip `ED-Territory-Advisor.zip` (or this repo) and double-click **Install Territory Advisor.cmd**. It needs Python 3.11 or newer from python.org (tick "Add python.exe to PATH"), installs for your Windows user only, adds a Start menu entry and starts the app; its Setup page shows what works and what is missing. It downloads nothing.

The app installs its own updates: when the bar at the top says a new version is out, **Download** and then **Install now** close the app, copy the new files and start it again in about 10 s. Tick **Update by itself** on the Setup page to have new versions download and install on their own while the game is closed. The COVAS:NEXT and EDMC plugins, if you use them too, still update through Claude or `tools/install.py`.

### COVAS:NEXT plugin by hand

- Download this repo (Code > Download ZIP) and unzip it, or unzip `ED-Territory-Advisor.zip` if someone sent you that.
- Copy the `EDTerritory` folder (in the repo it is at `covas-plugin/EDTerritory`) into `%APPDATA%\com.covas-next.ui\plugins\` (paste that path into the File Explorer address bar).
- Fully close and restart COVAS:NEXT.
- In COVAS:NEXT > Character, paste the three lines of `character-block.txt` under your own character text, unchanged. No character yet? `default-character.txt` has one.
- Say "set our campaign" with your squadron's faction, target and power.
- Tip: a small, fast model is enough for the assistant. The analysis is done by the plugin's code; the model only picks a tool and talks.

### EDMC plugin (optional, for members without COVAS:NEXT)

Squadron members who fly with [EDMarketConnector](https://github.com/EDCD/EDMarketConnector) instead of COVAS:NEXT can still log their work, docking and Powerplay readings for the campaign, and open the dashboard.

- Run `python tools/build.py`, or take `EDMC/EDTerritory` from the zip.
- In EDMC open File > Settings > Plugins > Open, and copy the `EDTerritory` folder there.
- Restart EDMC. The main window gets a Territory line with a Dashboard button.
- Optional: in Settings, on the EDTerritory tab, set the data folder. Left blank it uses the COVAS:NEXT data folder if there is one, else `~/.ed-territory`.

If COVAS:NEXT is running on the same PC, the EDMC plugin stands by so nothing is counted twice; every journal line is also remembered, so running both never doubles your log.

### EDCoPilot (optional)

- In COVAS:NEXT go to Plugin Settings > EDCoPilot and turn on **Enable EDCoPilot Integration**.
- To hear replies in an EDCoPilot voice, choose EDCoPilot as the provider in Advanced Settings > TTS Settings (a little slower).

### Claude Code plugin (optional, gets updates)

In Claude Code:

```
/plugin marketplace add Operation-Lipstick/ed-territory-advisor
/plugin install ed-territory-advisor@operation-lipstick
```

Update later with `/plugin marketplace update operation-lipstick`.

### Standalone Claude skill (optional, no updates)

- Run `python tools/build.py`, or take the `elite-territory` folder from the zip.
- Copy `elite-territory` to `%USERPROFILE%\.claude\skills\`.

## Sharing it

- **Zip file**: `python tools/build.py` makes `dist/ED-Territory-Advisor.zip`. Send it over Discord or Drive.
- **This repo**: anyone can download it or `git clone` it, and get updates by downloading again or with `git pull`. Your campaign plan, targets, logs and simulator data stay in each player's own data folder and are never part of the repo, so keep that folder to your squadron.
- **Same campaign for the whole squadron**: use a squadron campaign (see above). Without one, each install keeps its own campaign file and work log.

## Files

| File | Purpose |
|---|---|
| `covas-plugin/EDTerritory/EDTerritory.py` | COVAS:NEXT plugin: five tools, event tracking, phrase cache, starts the feed and dashboard |
| `covas-plugin/EDTerritory/ed_territory_core.py` | Journal reader, EDSM client, analysis, change report (shared by everything) |
| `covas-plugin/EDTerritory/ed_territory_sim.py` | Outcome simulator, scenario export and learning |
| `covas-plugin/EDTerritory/ed_territory_sync.py` | Squadron campaign sync client |
| `covas-plugin/EDTerritory/ed_territory_live.py` | EDDN live feed listener, store, lookups and alerts |
| `covas-plugin/EDTerritory/ed_territory_dash.py` | Dashboard server (local only) |
| `covas-plugin/EDTerritory/dashboard/` | Dashboard page, style and script |
| `covas-plugin/EDTerritory/ed_territory_trip.py` | Trips: Spansh and safe routes followed stop by stop, behind the star warning |
| `covas-plugin/EDTerritory/ed_territory_navread.py`, `ed_territory_ocr.ps1` | Lock an in-system target by reading the Navigation list on screen |
| `tools/obscured_experiment.py` | Measures how often the next jump is behind the star, by angle, from the journals |
| `edmc-plugin/EDTerritory/load.py` | EDMC plugin: logs work for players without COVAS:NEXT, uses the same shared modules |
| `server/` | Squadron sync server (Cloudflare Worker and D1 schema) |
| `docs/SIMULATOR.md` | Simulator guide and file formats |
| `docs/SQUADRON.md` | Squadron campaigns and server setup |
| `docs/LIVE.md` | Live galaxy feed guide |
| `docs/DASHBOARD.md` | Dashboard guide |
| `docs/index.html`, `docs/site.css`, `docs/site.js` | Project page (GitHub Pages) |
| `docs/images/` | Dashboard screenshots |
| `examples/strategies/` | Example custom strategy files |
| `covas-plugin/EDTerritory/playbook.md` | Tactics the assistant reads from |
| `covas-plugin/EDTerritory/manifest.json` | COVAS:NEXT plugin manifest |
| `covas-plugin/character-block.txt` | Rules block for the COVAS:NEXT character (keep it as it is) |
| `covas-plugin/default-character.txt` | Default ship's AI personality |
| `covas-plugin/character-prompt.txt` | How to add the block by hand |
| `tools/install.py` | Installs and sets up every part; used by the guided install |
| `docs/INSTALL.md` | Guided install steps (Claude follows these) |
| `CLAUDE.md` | Points Claude Code to the install guide |
| `skills/elite-territory/SKILL.md` | Claude skill definition |
| `skills/elite-territory/scripts/ed_territory.py` | Command line used by the Claude skill and the change report |
| `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` | Claude Code plugin packaging |
| `skills/ed-pilot/SKILL.md` | Flying skill: rules, tools and the learning loop |
| `skills/ed-pilot/reference/procedures.md` | Flight procedures the skill starts from and keeps correcting |
| `skills/ed-pilot/scripts/` | Keyboard, compass, steering, state and memory scripts (PowerShell) |
| `tools/build.py` | Builds the standalone skill folder, the ed-pilot folder, the EDMC plugin folder and the share zip |
| `CHANGES.md` | What changed and why |

## Ground rules

Everything here uses normal play. Solo and private group modes are allowed.

## Flying skill (ed-pilot)

Beta. Text and voice commands for navigation: ask Claude Code to launch, plot a route, jump, scoop, escape a star, approach or dock, and it carries out that command by keyboard.

**Experimental: expect mistakes.** It can misjudge a turn, drop out too close to a star, overheat or miss a docking window. Stay at the PC and be ready to take over. The point of the skill is that each mistake is logged with the conditions it happened under, so it stops repeating it and improves itself from its own memory. It only runs while you are at the PC, needs Elite in front, and hands over to COVAS:NEXT or to you at any time (one controller at a time).

It learns as it flies. Every attempt is recorded with the game conditions at that moment (where the ship was, star class, hardpoints, heat, mass lock, fuel, hull). Before each manoeuvre `edlearn.ps1 advise` ranks the methods by how they did under conditions like now, and after each flight `edlearn.ps1 review` points out methods that keep failing, so the skill rewrites its own procedures and lessons. The memory, logs and plans live in `%LOCALAPPDATA%\EDPilot` and stay on your PC; reinstalling or updating the skill never erases them.
