# Galaxy map (new in 2.8.0)

A 3D map of the populated galaxy inside the dashboard, coloured by who holds what, with your campaign, your route and the advisor's recommendations on top.

## What it needs

- **ED Territory Advisor 2.8.0 or newer**, installed through COVAS:NEXT (or EDMC, or the Claude skill's `map open`).
- **A browser with WebGL.** Any current Chrome, Edge or Firefox. A graphics card helps but is not required: without one the map lowers its own quality to stay smooth.
- **Disk space** for the galaxy data, only if you fill the map (see below): about 330 MB for the full Spansh import, much less for EDSM, nothing for live only.
- **Internet** for the one-time download if you choose to fill the map. Nothing else is downloaded.
- Nothing new to install: the map is part of the plugin and runs on the Python that COVAS:NEXT already has.

## Opening it

- Start a COVAS:NEXT conversation (the dashboard opens with it), then pick **Map** in the dashboard's left menu.
- Or say "open the dashboard" to COVAS:NEXT, press **Dashboard** in EDMC, or ask Claude to run `map open`.

## Filling the map the first time

The map fills itself as you play, from your journal, the galaxy feed and your squadron. The first time you open it, it offers to fill the whole galaxy at once. You pick one:

| Choice | Download | What you get |
|---|---|---|
| Spansh, full | about 4.7 GB, streamed (not kept on disk) | Factions, influence, states and Powerplay for every populated system |
| EDSM, smaller | about 540 MB | Factions and influence, no Powerplay |
| Live only | nothing | Only what you and the feed see from now on |

The import runs in the background and can be cancelled; a cancel leaves your data as it was. Newer readings from your journal, the feed or your squadron always replace the imported ones. Imported data is display only: it never goes into the BGS simulator.

You can redo or remove it later from the map, or with Claude: `map seed spansh`, `map seed edsm`, `map seed status`, `map seed remove`.

## How it works

- **Move around:** drag to turn, right-drag to slide, scroll to zoom. Zoom from the whole galaxy down to one system; names appear as you get closer.
- **Click a system** for its panel: who controls it, faction influence, states, Powerplay, history, and what to do there. Click empty space in a sector for the sector's summary.
- **Search** for a system by name in the box at the top of the menu.
- **Colour** by faction or by power. The power list turns each power on or off; powers you turn off fold away under "Show all" so the list stays short.
- **Overlays** (menu checkboxes): campaign targets, recommended for your goals, wars and elections, boom and trouble states, Powerplay state, control changes in the last 24 hours, your position, teammates, plotted route, the 100 ly grid.
- **Recommended for your goals:** amber names and sector outlines mark where to work for your campaign targets, your faction's close fights and thin leads, your current goal, and your power's acquisition and undermining range. The "Recommended" list in the menu and each system's panel say why, and which missions to take.
- **Routes:** a route plotted in game shows on the map. Press `r` to show it.
- **Bookmarks:** press `b` on a selected system, or use the bookmark list in the menu. **Share to squadron** sends a bookmark to everyone in your squadron campaign.
- **Live:** the map updates while it is open, and shows changes since you last looked.
- **Quality:** set to Auto by default. It drops through Balanced, Light and Lite only if your PC cannot keep up, and climbs back when it can. The frame rate is capped at 60. The small **fps** button in the map's bottom bar shows the frame rate.

### Keys on the map

| Key | Does |
|---|---|
| `f` | Switch between 3D and flat |
| `c` | Colour by faction |
| `p` | Colour by power |
| `g` | Back to the whole galaxy |
| `r` | Show the plotted route |
| `b` | Bookmark the selected system |
| `h` | Height filter: all, 25, 50, 100, 250 ly up and down |
| `x` | Clear the focus |
| `Esc` | Close the panel |

## New commands in 2.8.0

**Type `/` in the dashboard's comms box** to see every command, grouped by where it works. Arrow keys move, Enter or Tab picks one, Esc closes.

- **Dashboard** (type them in comms, they run on your PC): `/brief`, `/region`, `/changes`, `/campaign`, `/targets`, `/next`, `/target add|remove`, `/goal`, `/goal start`, `/goal stop`, `/sim`, `/pp`, `/live`, `/live faction`, `/live power`, `/squadron`, `/learnings`, `/playbook`, `/help`.
- **COVAS:NEXT** (say them, or type them in comms without the `/`; these exact phrases run straight away): "brief me", "what changed", "campaign status", "list targets", "next target", "station advice", "check my missions", "goal status", "run the simulator", "powerplay outlook", "any alerts", "squadron status", "whats the invite code", "open the dashboard".
- **Claude skill** (ask Claude in plain words), new: `map open` opens the map in its own window, `map seed spansh|edsm|status|remove` fills or clears it.

## If something is wrong

- **Map stays blank:** turn on hardware acceleration in the browser's settings, or try another browser.
- **Map is slow:** leave Quality on Auto, or pick Light or Lite. Turning off the Systems overlay or using the height filter (`h`) also helps.
- **Map is empty:** fill it (above), or fly a little; it fills from your journal.
- **No recommendations:** set your faction, target faction and power on the dashboard's Campaign page.
