# Install ED Territory Advisor

**For the player:** open [Claude Code](https://claude.com/claude-code) on the Windows PC you play Elite Dangerous on, drag this file into the chat (or paste it), and say "install this". It works for a first install and for updates. Claude asks before every download, before closing or starting COVAS:NEXT, and before changing any setting. You only need to answer its questions. Typing your AI provider's API key into COVAS:NEXT is the one thing you do yourself, and only if you have never set it up.

---

**For Claude:** install or update ED Territory Advisor on this PC, then restart COVAS:NEXT so the new version loads. Work through the steps in order. Stop and ask the player whenever a step says so, and never take a yes for one step as a yes for the next.

## Rules

- Ask before each download, before closing or starting COVAS:NEXT, and before the first change to its settings.
- Never read, print, copy or change an API key, in COVAS:NEXT's `config.json` or anywhere else.
- Make every change with `tools/install.py`, never by editing files by hand. Run it from the repo folder.
- Never force-close COVAS:NEXT or any other app. Never set up anything that plays the game for the player (no loops, macros or key presses).
- Keep the player's commander name, campaign and invite codes out of anything you post or commit.

## Step 1: get the files

Look for an existing copy first (a folder named `ed-territory-advisor`, often in Documents). 

- **Already there:** run `git pull` in it. If it was downloaded as a zip, ask, then download the zip again (below) into a new folder.
- **Not there:** ask where to keep it (Documents is a good default), then:
  ```
  git clone https://github.com/Operation-Lipstick/ed-territory-advisor
  ```
  Without git, ask first, then download `https://github.com/Operation-Lipstick/ed-territory-advisor/releases/latest/download/ED-Territory-Advisor.zip` and unzip it into its own new folder.

Check `covas-plugin/EDTerritory/manifest.json` says version `2.8.0` or newer before going on.

## Step 2: check the PC

```
python tools/install.py status
```

Read it like this:

- `python_ok` false: Python 3.10 or newer is needed. Send the player to python.org and wait until they have installed it (tick "Add to PATH").
- `elite_journal_folder` false: the player starts Elite Dangerous once on this Windows account.
- `covas_installed` false: send them to https://ratherrude.github.io/Elite-Dangerous-AI-Integration/ to install COVAS:NEXT, then wait.
- `covas_set_up` or `covas_ai_provider_chosen` false: the player opens COVAS:NEXT, finishes its first screen, picks an AI provider and types in their key. They do this, not you.
- `covas_plugin_version` empty means a fresh install. Older than `repo_version` means an update. Equal means only a restart may be needed.
- `edmc_installed` true: they may also want the EDMC plugin (step 5).

## Step 3: install the plugin

```
python tools/install.py covas-plugin
```

Safe to run on an update: it keeps the player's campaign, squadron link and data.

## Step 4: COVAS:NEXT settings (fresh installs, or if status shows a problem)

Do this step if `covas_plugin_version` was empty, or `character_rules_block` is `missing` or `old`, or `covas_game_actions`, `covas_action_cache` or `covas_plot_route_allowed` is false. Otherwise skip to step 5.

These settings can only change while COVAS:NEXT is closed. If `covas_running` is true, ask the player, then:

```
python tools/install.py covas stop
```

If it says COVAS:NEXT is still open, ask the player to close it from its window or its tray icon (it may be minimised to the tray), then run `status` again until `covas_running` is false.

Then follow the "Character prompt" and "COVAS:NEXT settings" sections of `docs/INSTALL.md` in the repo: ask how they want their character (keep their own, use the default, or describe a new one), and whether they use EDCoPilot. Use `tools/install.py character ...` and `tools/install.py covas-settings` as that page says.

## Step 5: optional extras

- **EDMC plugin**, only if they fly with EDMarketConnector: `python tools/install.py edmc-plugin`, then they restart EDMC themselves.
- **Claude skill**, if they want to plan from Claude Code too: `python tools/install.py skill`. It works in a new Claude Code session.
- **Update skill** (offer this to everyone): a small Claude skill that checks GitHub for a newer version and, when they say yes, updates the plugin, the Claude skill and itself, then restarts COVAS:NEXT. Ask, then run `python tools/install.py update-skill`. Later they just tell Claude "check for ED Territory updates". It needs the repo folder kept where it is (it remembers the path).

## Step 6: restart COVAS:NEXT

If it is still running, ask the player, then `python tools/install.py covas stop` (same as in step 4: if it stays open, the player closes it from its window or tray). Then:

```
python tools/install.py covas start
```

Wait about half a minute, then:

```
python tools/install.py verify
```

- `loaded: true`: done.
- `failed: true`: read `detail` to the player. Usually the folder was half copied: close COVAS:NEXT, run step 3 again, start it, verify again.
- Neither: it is still starting. Wait and run `verify` again.

## Step 7: tell the player

Say, in a few lines:

- Which version is installed, and that it loaded.
- The dashboard opens when they start a conversation in COVAS:NEXT (or say "open the dashboard"). The new **Map** is in its left menu. The first time, the map offers to fill the whole galaxy: Spansh (about 4.7 GB download, includes Powerplay), EDSM (about 540 MB, no Powerplay) or live only (no download). It needs a browser with WebGL, which any current Chrome, Edge or Firefox has.
- Typing `/` in the dashboard's comms box lists every command.
- In game, try: "brief me", "next target", "station advice", "open the dashboard".
- If they have no campaign yet, they can say "set our campaign: our faction X, target Y, our power Z", or join a squadron with "join campaign" plus the invite they were given.
- The full map guide is `docs/MAP.md` in the repo folder.
- When a new version is out, the dashboard shows an update bar: Download, then Install with Claude (or Copy prompt for Claude) does the rest. If they took the update skill, they can also tell Claude "check for ED Territory updates".
