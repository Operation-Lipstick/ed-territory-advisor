# Live galaxy feed (EDDN)

The advisor listens to EDDN, the Elite Dangerous Data Network, while COVAS:NEXT runs. Thousands of players run uploaders (EDMC, EDDiscovery and others) that send every system arrival to EDDN, and EDDN relays them to anyone listening. Each arrival carries every faction's influence and states, active conflicts, and the system's Powerplay state with reinforcement and undermining totals.

The advisor keeps the latest picture of every populated system it hears in `live.db`, next to `campaign.json`, keeps a history for the campaign's systems, and warns you when something important moves.

## What you get

| Say or type | What happens |
|---|---|
| "Any alerts" / "Live status" | Feed status, when each target and your home system was last heard, and alerts from the last 24 hours |
| "Where is Faction X present?" | Every system the feed has heard Faction X in, with influence and which it controls |
| "Which Aisling Duval systems are under pressure?" | That power's systems, most undermined first, with reinforcement, undermining and control progress |
| "Brief me on Gongali" | Uses the confirmed live record when it is from the last 6 hours, otherwise whichever of live and EDSM is newer, and says which it used |
| "What changed" | Uses the freshest data per target the same way |

Command line, from the repo or the skill folder:

```
python skills/elite-territory/scripts/ed_territory.py live listen [--minutes 60]
python skills/elite-territory/scripts/ed_territory.py live status
python skills/elite-territory/scripts/ed_territory.py live system "Lu Dis"
python skills/elite-territory/scripts/ed_territory.py live faction "Our Faction"
python skills/elite-territory/scripts/ed_territory.py live power "Aisling Duval"
python skills/elite-territory/scripts/ed_territory.py live region "Lu Dis" --radius 30
python skills/elite-territory/scripts/ed_territory.py live alerts
python skills/elite-territory/scripts/ed_territory.py live history "Lu Dis"
```

`live listen` runs the listener without COVAS:NEXT. Leave it running on a PC or server that is always on, and the picture of the galaxy keeps building while nobody plays.

## Trust: two reports before anything counts

Anyone can post to EDDN, so a single report is only a claim. A system's picture counts once a second, different uploader reports the same numbers. Only confirmed pictures are used in briefs, the change report (and so the simulator's observations and automatic campaign results), history and alerts. A lone report that disagrees is kept aside and shown as "one report so far, unconfirmed" in `live status` and `live system`, and never replaces a confirmed picture on its own.

Busy systems are usually confirmed within minutes. Quiet systems may wait longer for a second visitor; until then EDSM is used for them as before.

## Alerts

Spoken (at most one announcement every ten minutes; alerts in between are folded into the next one):

- Control of a target or your home system passes to another faction.
- Our faction or the target faction goes to war, civil war or election anywhere the feed hears it.
- A system our power controls tips into being undermined (undermining passes reinforcement).
- Powerplay control of a target or your home system changes.

Kept for when you ask:

- The target faction gains 2 points or more in a target system ("someone is working for them").
- Our faction loses 2 points or more in a target system.
- Our faction or the target faction gets Expansion or Retreat.

Alerts come from confirmed changes only, and the first confirmed picture of a system never raises one, because there is nothing to compare it with.

## Coverage and limits

- The feed only knows what players fly through. Busy systems update many times a day; quiet systems, including the ones a quiet takeover picks, may go days without a report. Your own journal and your squadron's work log stay the main source for those. Coverage builds up the longer the listener runs.
- Data from the Legacy galaxy, test feeds and reports older than an hour are ignored.
- Influence only changes at the tick, so two reports from the same day usually match.
- Region lookups need the centre system's position, which the feed learns the first time someone reports it.
- `live.db` grows to tens of megabytes once most of the populated galaxy has been heard. History is kept for 90 days and only for the campaign's systems, systems with our or the target faction, and systems of our or the target power.

## Privacy and safety

Listening is read only and anonymous: the advisor sends nothing to EDDN and needs no account. Text in the feed comes from other players' uploaders, so system and faction names are shortened and stripped of markup before they are stored, timestamps are rebuilt from the parsed time, numbers are checked, oversized or over-compressed messages are dropped, and alerts are passed to the assistant labelled as data, the same way teammates' data is.

## Turning it off

Put an empty file named `no_live.txt` in the `EDTerritory` plugin folder and restart COVAS:NEXT. Delete `live.db` to clear everything it stored.
