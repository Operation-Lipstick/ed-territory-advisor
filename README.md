# ED Territory Advisor

A strategy assistant for Elite Dangerous squadrons who want to take over systems and whole regions through the background simulation (BGS) and Powerplay, with as little open combat and as small a footprint as possible.

It comes in two parts that share the same logic:

- **COVAS:NEXT plugin**: gives your in-game voice assistant new tools. Works with any AI provider COVAS:NEXT supports (OpenAI, Claude, local models and others), and can speak through EDCoPilot.
- **Claude Code skill** (optional): the same analysis from a desktop chat, for longer planning sessions between play.

## What it does

Ask your assistant in plain speech. It picks the right tool on its own.

| Ask something like | What happens |
|---|---|
| "Brief me on this system" | Reads your game journal and reports every faction's influence, government, active and pending states, running wars or elections with days won, and Powerplay progress. Ends with recommended quiet moves. |
| "What's the situation in Gongali?" | Same brief for any system, using EDSM data (can be hours or days old). |
| "Scan 30 light years around our home" | Lists who controls every populated system in range, and which systems your target faction holds. |
| "Set our campaign: our faction X, target Y, our power Z" | Saves the campaign so every later brief is tailored to it. |
| "Log that I ran six missions for X in Y" | Keeps a running log of the work done. |
| "What's the playbook on elections?" | Reads out tactics on a topic. |

Playbook topics: layers, influence basics, raise influence, quiet pressure, conflicts, states, elections, dilution, regional campaign, powerplay, undermining, opsec.

## How it works

```
Elite Dangerous ──writes──> Journal files (your PC)
                                 │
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

- **Journal**: the game writes every jump to `Saved Games\Frontier Developments\Elite Dangerous`. The jump event already holds exact faction influence, states, conflicts and Powerplay progress for the system you arrive in. This is the freshest data you can get.
- **EDSM**: used for systems you are not in and for region scans. Powerplay data is not available from EDSM, only from your journal.
- **Analysis**: sorts factions, flags pairs within about 5 points of each other (conflict risk), factions near 75% (expansion) or under 2.5% (retreat), and compares your faction to the target. It then suggests a method: close the gap, dilute a dominant faction, steer toward an election, or block an expansion.
- **Campaign file**: stored at `%APPDATA%\com.covas-next.ui\plugin_data\EDTerritory\campaign.json`. Each player has their own.
- Nothing is sent anywhere except a normal EDSM lookup by system name. No game input is automated.

## Strategy in one paragraph

Influence in a system always adds up to 100%, so every point you give a rival comes out of the target. Raise our faction and its rivals instead of attacking the target directly, give the target no work at its stations, and steer conflicts toward elections, which are won with missions, trade and data rather than combat. Hold negative actions (mission failures, loss trades, settlement crimes) for late in a push and use them in small doses. Spread work over several days and several commanders so the influence curve looks like normal traffic. The thresholds are community observations, so check them against current patch notes.

## Install for your friends

### What each person needs

- Elite Dangerous on Windows
- [COVAS:NEXT](https://ratherrude.github.io/Elite-Dangerous-AI-Integration/) set up with an AI provider (their own API key)
- Optional: EDCoPilot, Claude Code

### COVAS:NEXT plugin

- Download this repo (Code > Download ZIP) and unzip it, or unzip `ED-Territory-Advisor.zip` if someone sent you that.
- Copy the `EDTerritory` folder (in the repo it is at `covas-plugin/EDTerritory`) into `%APPDATA%\com.covas-next.ui\plugins\` (paste that path into the File Explorer address bar).
- Restart COVAS:NEXT. "ED Territory Advisor" should now be loaded.
- Open `character-prompt.txt`, copy the block under "PROMPT STARTS BELOW" and paste it into COVAS:NEXT > Character, added to the existing character text.
- Say "set our campaign" with your squadron's faction, target and power.

### EDCoPilot (optional)

- In COVAS:NEXT go to Plugin Settings > EDCoPilot and turn on **Enable EDCoPilot Integration**.
- To hear replies in an EDCoPilot voice, choose EDCoPilot as the provider in Advanced Settings > TTS Settings (a little slower).

### Claude Code skill (optional)

- Copy the whole `elite-territory` folder to `%USERPROFILE%\.claude\skills\`.
- Start Claude Code and ask about a system or campaign. The skill loads on its own.
- Python 3.10 or newer is needed for the script.

## Sharing it

- **Zip file**: send `ED-Territory-Advisor.zip` over Discord or Drive. Simplest option.
- **Private GitHub repo**: lets everyone pull updates with one command. Keep it private: the campaign plan is your opsec.
- **Same campaign for the whole squadron**: each install keeps its own campaign file. Agree on the faction names and targets in voice chat and have everyone set the same campaign. The work log stays per player.

## Files

| File | Purpose |
|---|---|
| `covas-plugin/EDTerritory/EDTerritory.py` | COVAS:NEXT plugin, registers the six tools |
| `covas-plugin/EDTerritory/ed_territory_core.py` | Journal reader, EDSM client, analysis |
| `covas-plugin/EDTerritory/playbook.md` | Tactics the assistant reads from |
| `covas-plugin/EDTerritory/manifest.json` | Plugin manifest |
| `covas-plugin/character-prompt.txt` | Text to paste into COVAS:NEXT Character |
| `SKILL.md` | Claude Code skill definition |
| `scripts/ed_territory.py` | Command line version for the skill |

## Ground rules

Everything here uses normal play. Solo and private group modes are allowed. Bots, macros that play the game for you and bug exploits break the Frontier terms, and this tool does none of them.
