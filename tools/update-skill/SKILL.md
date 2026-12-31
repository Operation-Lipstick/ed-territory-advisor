---
name: ed-territory-update
description: Check whether a newer version of EDICT (the Elite Dangerous BGS and Powerplay plugin for COVAS:NEXT and EDMC) is out, and install it. Use when the player asks to check for updates, update EDICT, check for ED Territory updates (its old name), update the territory plugin or skill, or asks which version they have.
---

# EDICT: check for updates and update

The advisor's files are in this folder (written in when this skill was installed):

```
{{REPO}}
```

Run every command below from that folder. If it no longer exists, ask the player where their copy is, or follow `install.md` from https://github.com/Operation-Lipstick/ed-territory-advisor for a fresh install.

## Rules

- Ask before downloading, before closing or starting COVAS:NEXT, and before changing any setting. One yes per step.
- Never read, print or change an API key, in COVAS:NEXT's settings or anywhere else.
- Use `tools/install.py` for every change. Never force-close an app.

## Check

```
python tools/install.py check-update
```

Tell the player in one or two lines:

- `update_available` true: version `latest` is out; they have `covas_plugin_version` (and `edmc_plugin_version` if they use EDMC). Offer to update. Read the newest entries of `CHANGES.md` after pulling, and summarise what is new in a few plain lines.
- `update_available` false and `latest` set: they are up to date.
- `error` set: GitHub could not be reached. Say so; nothing changed.

## Update (after the player says yes)

1. **Get the new files.**
   - `repo_is_git` true: `git pull`. If git reports local changes, stop and tell the player instead of overwriting anything.
   - `repo_is_git` false: ask, then download `https://github.com/Operation-Lipstick/ed-territory-advisor/releases/latest/download/ED-Territory-Advisor.zip`, unzip it into a new folder, and from now on use that folder. Run `python tools/install.py update-skill` from the new folder at the end so this skill points to it.
2. **Check:** `python tools/install.py status`. `repo_version` should now equal `latest`.
3. **Plugin:** `python tools/install.py covas-plugin`. It keeps the player's campaign, squadron link and data. If they use EDMC (`edmc_plugin` true): `python tools/install.py edmc-plugin`, then they restart EDMC themselves.
4. **Claude skill:** if `claude_skill_folder` is true, `python tools/install.py skill`. Also run `python tools/install.py update-skill` so this skill is current.
5. **Character and settings:** if `status` shows `character_rules_block` as `old` or `missing`, or any of `covas_game_actions`, `covas_action_cache`, `covas_plot_route_allowed` is false, these need COVAS:NEXT closed. Do them in step 6 between stop and start, using the "Character prompt" and "COVAS:NEXT settings" sections of `docs/INSTALL.md`. Ask how they want their character first (keep theirs is the usual answer).
6. **Restart COVAS:NEXT** (ask first): `python tools/install.py covas stop`. If it says it is still open, the player closes it from its window or tray icon. Then `python tools/install.py covas start`, wait about half a minute, and `python tools/install.py verify`.
   - `loaded: true`: done.
   - `failed: true`: read `detail` to them; usually a half-copied folder. Close COVAS:NEXT, run step 3 again, start, verify.
   - Neither: still starting. Wait and verify again.
7. **Tell the player** the new version is loaded, the main things that are new, and that the Claude skill changes take effect in a new Claude Code session.
