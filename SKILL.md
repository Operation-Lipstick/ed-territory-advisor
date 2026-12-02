---
name: elite-territory
description: Use when the user asks about taking over, flipping, holding or destabilising star systems, sectors or regions in Elite Dangerous; minor faction influence (BGS), elections, wars, expansion, retreat; Powerplay 2.0 reinforcement, undermining or acquisition; or planning a quiet, low-combat territory campaign. Also covers the companion COVAS:NEXT plugin (ED Territory Advisor) and EDCoPilot setup.
---

# Elite Dangerous territory strategist

Help the commander grow their minor faction and power across systems and regions, preferring non-combat methods that look like ordinary player traffic.

## Tools

The script reads the live player journal (current system, exact influence, conflicts, Powerplay progress) and EDSM (any system, may lag). It shares its campaign file with the COVAS:NEXT plugin, so whatever is set in game is visible here and the other way round.

```
python ~/.claude/skills/elite-territory/scripts/ed_territory.py brief [SYSTEM] [--json]
python ~/.claude/skills/elite-territory/scripts/ed_territory.py region CENTER --radius 30 [--faction NAME]
python ~/.claude/skills/elite-territory/scripts/ed_territory.py campaign --our-faction X --target-faction Y --our-power P --goal "..."
python ~/.claude/skills/elite-territory/scripts/ed_territory.py log SYSTEM FACTION "6 missions"
python ~/.claude/skills/elite-territory/scripts/ed_territory.py playbook [TOPIC]
python ~/.claude/skills/elite-territory/scripts/ed_territory.py targets [list|add|remove|clear|next] [SYSTEM]
python ~/.claude/skills/elite-territory/scripts/ed_territory.py goal [missions|trade|data|organic|bounties COUNT] [--faction F]
```

Start every session with `campaign` (no flags prints the saved campaign) and `brief` for the current system.

## Workflow

- Establish the campaign: our faction, target faction, our power, target power, goal, home system. Save it.
- Scan the region around the home system. List systems the target controls and find its anchors (high influence, expansion sources).
- Brief each candidate system. Rank by ease: low population, our faction or a proxy present, small gap to the controller, controller not above 60%.
- Pick the method per system from `covas-plugin/EDTerritory/playbook.md` (dilution, election flip, starve, expansion block). Combat only when a war is already running.
- Give a weekly plan: which systems, which faction to work for, which activities, how much per day.
- Re-brief after each daily tick and adjust. Log work with `log`.

## Ground rules

- Use real numbers from the script. Never invent influence values; say when EDSM data is old and suggest jumping in for fresh journal data.
- Thresholds in the playbook marked approx are community observations. Say so when they decide a plan, and point to current patch notes or the in-game Powerplay screen for merit values.
- Keep plans inside the game rules: solo and private group are fine, bots, macros that play the game and bug exploits are not.

## COVAS:NEXT and EDCoPilot

The in-game assistant uses the same logic through the plugin in `covas-plugin/EDTerritory` (works with any LLM provider in COVAS:NEXT, including OpenAI).
- Install: copy the `EDTerritory` folder to `%APPDATA%\com.covas-next.ui\plugins\` and restart COVAS:NEXT.
- Paste `covas-plugin/character-prompt.txt` into the Character settings.
- EDCoPilot: in COVAS:NEXT go to Plugin Settings > EDCoPilot, turn on Enable EDCoPilot Integration. To have EDCoPilot speak the replies, pick EDCoPilot as TTS provider under Advanced Settings > TTS Settings.
- Plugin actions: territory_system_brief, territory_region_scan, territory_set_campaign, territory_get_campaign, territory_log_op, territory_playbook, territory_targets, territory_next_target (chains to COVAS:NEXT's plotToTarget), territory_station_advice, territory_mission_review, territory_track_goal, territory_goal_status.
- In game, missions, trade, data and bounty handins are logged automatically and count toward the tracked goal. Goals set here are picked up in game since the campaign file is shared.
- Scope: one in-game action per request through COVAS:NEXT's own controls. Do not build or suggest loops that repeat gameplay unattended; that is botting under the Frontier terms.
