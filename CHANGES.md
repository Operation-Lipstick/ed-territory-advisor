# Changes

What changed in each version and why. Newest first.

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
