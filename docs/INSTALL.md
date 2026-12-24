# Guided install

The easy way to install ED Territory Advisor: open [Claude Code](https://claude.com/claude-code) on the Windows PC you play on, paste this repo's address and say "install this":

```
https://github.com/Operation-Lipstick/ed-territory-advisor
Install this for me.
```

Claude reads this page and does the setup with `tools/install.py`. It asks before it downloads anything, closes an app or changes a settings file, and it backs up every settings file it edits. You still do four things yourself: install the apps, type your AI provider's API key into COVAS:NEXT, choose your microphone and voice, and fly.

The rest of this page is written for Claude, but every step also works by hand.

## Rules for Claude while installing

- Ask before each download, before closing or starting COVAS:NEXT, and before the first change to its settings. One clear yes per step; do not take a yes for one step as a yes for the next.
- Never read, print, copy or change an API key, in COVAS:NEXT's `config.json` or anywhere else. If the player offers a key, tell them to type it into COVAS:NEXT themselves. `install.py` never touches keys.
- Change COVAS:NEXT settings only while it is closed. It writes `config.json` when it exits and would undo your change. `install.py` refuses while it is running.
- Use `tools/install.py` for every change instead of editing files by hand. Run anything that changes something with `--dry-run` first if you are unsure, and read its output back to the player in plain words.
- Never set up anything that plays the game: no loops, macros, key presses or repeated actions. The advisor only reads the journal and answers.
- Keep the player's campaign details, commander name and invite codes out of anything you post or commit.

## Get the files

If you were given only the address, clone it somewhere the player will keep, for example their Documents folder:

```
git clone https://github.com/Operation-Lipstick/ed-territory-advisor
```

Without git, download `https://github.com/Operation-Lipstick/ed-territory-advisor/releases/latest/download/ED-Territory-Advisor.zip` (ask first) and unzip it into its own new folder. Run every command below from the repo folder.

## Check the PC

```
python tools/install.py status
```

It prints JSON. What to do with each field:

| Field | If false or empty |
|---|---|
| `python_ok` | Python 3.10 or newer is needed only for the Claude skill and the change report. The COVAS:NEXT plugin runs inside COVAS:NEXT. Offer the installer from python.org; the player runs it. |
| `elite_journal_folder` | Elite Dangerous has not been run on this Windows account. Have the player start the game once. |
| `covas_installed` | Send the player to https://ratherrude.github.io/Elite-Dangerous-AI-Integration/ to install COVAS:NEXT. Wait until they have. |
| `covas_set_up` | COVAS:NEXT has never been started. Have them start it once and finish its first-run screen. |
| `covas_ai_provider_chosen` | They still need to pick an AI provider and type in their key in COVAS:NEXT. They do this, not you. Any provider works; a small fast model is enough. |
| `covas_plugin_version` | Not installed yet, or older than `repo_version`. Install below. |
| `character_rules_block` | `missing` or `old`: the character step below fixes it. |
| `edmc_installed` | Only matters for players who use EDMarketConnector instead of COVAS:NEXT. |

## COVAS:NEXT plugin

```
python tools/install.py covas-plugin
```

Copies the plugin into `%APPDATA%\com.covas-next.ui\plugins\EDTerritory`. Safe to run again to update; it keeps a squadron owner's `create_key.txt`. COVAS:NEXT needs a restart to load it, which happens at the end.

## Close COVAS:NEXT for the settings steps

The next two steps change COVAS:NEXT's settings. If `status` says `covas_running` is true, ask the player, then:

```
python tools/install.py covas stop
```

This asks COVAS:NEXT to close normally and is never forced. If it says it is still open, ask the player to close it from its window or tray icon.

## Character prompt

COVAS:NEXT sends the active character's text with every request. The advisor needs a short rules block in it. The block has a marker line at the top and bottom, so it can sit under any personality, and later updates replace only the block.

First see what they have:

```
python tools/install.py character show
```

Then ask the player this, in your own words:

> Your ship's AI needs a short rules block for the territory tools. Do you want to keep your current character and add the block under it, use our default character (a calm, dry-witted flight officer), or describe the personality you want and I will write it?

Show them their current character's name and the first lines of `own_text` so they know what "keep" means. Then:

- **Keep**: `python tools/install.py character apply --mode keep`
- **Default**: `python tools/install.py character apply --mode default`
- **Their own**: write the personality as a short paragraph (name, voice, tone, humour, backstory), read it back to them, save it to a text file outside the repo, run `python tools/install.py character lint FILE`, fix anything it flags with them, then `python tools/install.py character apply --mode file --file FILE`.

`apply` removes an older copy of the block (also the unmarked one from before 2.7.0) so there is only ever one, and backs up `config.json` first. It changes only the active character.

### What they can and cannot change

The personality is free: name, accent, backstory, humour, formality, how it addresses the commander, even another language. The tools, the simulator and the dashboard work the same with any of that.

What weakens the advisor is text that fights the rules block. `character lint` warns about each of these:

- "never use tools" or "answer from your own knowledge": every number comes from the tools
- "guess" or "estimate" numbers: the rules say never invent numbers
- "always answer in detail" or "give long answers": spoken replies get slow and the two-sentence rule stops working
- "you love war" or "go straight to combat": the strategy puts combat last
- "repeat the missions until I say stop", "automate", "on your own": the advisor never runs gameplay
- "ignore the rules": self explanatory
- very long text (over about 4000 characters): sent with every request, so it costs more and small models lose track of the rules

If they want one of these anyway, explain the trade and let them choose. Never edit the block itself; if they want to change how it behaves, that is a change to the repo, not to their character.

## COVAS:NEXT settings

```
python tools/install.py covas-settings
```

Turns on game actions and the action cache, and allows the `plotToTarget` route plotter. These are required: without actions COVAS:NEXT offers no tools at all.

Ask whether they use EDCoPilot. If yes, add `--edcopilot on` to that command. To hear replies in an EDCoPilot voice they also pick EDCoPilot under Advanced Settings > TTS Settings in COVAS:NEXT themselves.

## EDMarketConnector plugin (only if they use EDMC)

For squadron members who fly with EDMarketConnector instead of COVAS:NEXT. Skip this if `edmc_installed` is false or they use COVAS:NEXT.

```
python tools/install.py edmc-plugin
```

They restart EDMarketConnector afterwards. If both COVAS:NEXT and EDMC run on one PC the EDMC plugin stands by, so nothing is counted twice.

## Claude side (optional)

Ask whether they want to plan from Claude Code between sessions too. Install one of these, never both, or Claude loads the skill twice:

- **Claude Code plugin** (gets updates). Ask, then run:
  ```
  claude plugin marketplace add Operation-Lipstick/ed-territory-advisor
  claude plugin install ed-territory-advisor@operation-lipstick
  ```
- **Plain skill folder** (no updates): `python tools/install.py skill`

Either takes effect in a new Claude Code session.

Also offer the **update skill** to everyone, whichever of the above they chose: `python tools/install.py update-skill`. Afterwards "check for ED Territory updates" in Claude Code runs `check-update` and, on a yes, pulls the new version, reinstalls and restarts COVAS:NEXT.

## Start COVAS:NEXT and check

```
python tools/install.py covas start
```

Give it about half a minute to load, then:

```
python tools/install.py verify
```

`loaded: true` means the plugin is running. If `failed` is true, read `detail` to the player, fix the cause (usually a half-copied folder: run `covas-plugin` again with COVAS:NEXT closed) and check again. If neither shows, COVAS:NEXT has not finished starting; wait and check again.

## Campaign

Ask the player which kind they want:

- **Their own campaign**: ask for our faction, the target faction, our power and the target power (any can be blank), and optionally a home system. Either tell them to say "set our campaign: our faction X, target Y, our power Z" in game, or run:
  ```
  python skills/elite-territory/scripts/ed_territory.py campaign --our-faction "X" --target-faction "Y" --our-power "Z"
  ```
- **Join a squadron campaign**: ask for the invite (looks like `ABCD-EFGH@server`). In game: "join campaign ABCD-EFGH@server". Or:
  ```
  python skills/elite-territory/scripts/ed_territory.py squadron join ABCD-EFGH@server
  ```
- **Start a squadron campaign**: needs a sync server address, see [SQUADRON.md](SQUADRON.md). In game: "create a squadron campaign", then "what's the invite code" to share it.

Both write to the same data folder COVAS:NEXT uses, so it does not matter which way they do it.

## Hand over

Tell the player, briefly:

- In COVAS:NEXT they still set their microphone, push-to-talk key and voice if they have not.
- Things to try in game: "brief me", "simulate this system", "next target", "open the dashboard".
- Their old settings are in `config.json.ed-territory-*.bak` next to the settings file if anything needs undoing.
- To update later: say "check for ED Territory updates" in Claude Code if they took the update skill. Otherwise `git pull` in the repo folder (or download again), then run this guide again. Every step is safe to repeat; the character step keeps their personality and refreshes only the block.

## By hand, without Claude

- Copy `covas-plugin/EDTerritory` into `%APPDATA%\com.covas-next.ui\plugins\`.
- In COVAS:NEXT > Character, paste the three lines of `covas-plugin/character-block.txt` under your own character text, unchanged.
- Turn on Actions in COVAS:NEXT and allow the route plotting action.
- Restart COVAS:NEXT and say "set our campaign".
