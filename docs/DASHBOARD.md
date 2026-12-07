# Dashboard

A window on your own PC that shows everything the advisor knows, lets you set up campaigns with forms instead of speech, plays the simulator out day by day, and has a command line and microphone that talk straight to your ship assistant.

It is part of the COVAS:NEXT plugin. Nothing extra to install.

## Opening it

- In game, say or type **"open the dashboard"**. It opens in its own window (Microsoft Edge or Chrome in app mode, so no tabs or address bar).
- Without COVAS:NEXT, run:

```
python skills/elite-territory/scripts/ed_territory.py dashboard
```

That also listens to the galaxy feed while it runs. Add `--no-live` to skip the feed, or `--no-open` to only print the address.

The window works while COVAS:NEXT runs. Close it any time; say "open the dashboard" again to bring it back.

## What is on it

Screenshots below use made-up demo data (factions, commanders and alerts). The galaxy feed and system scan show real public game data.

The top bar shows where you are, the station you are docked at, the last BGS tick, how many systems the galaxy feed heard today, and whether the dashboard is linked to COVAS:NEXT. The comms panel on the right stays open on every section: what you said or typed, what the assistant answered, galaxy feed alerts, and the results of dashboard commands.

### Campaign

![Campaign section](images/dashboard-campaign.jpg)

- Our and target faction and power, home system, the goal in words, and the strategy in use. Save sends shared fields to the squadron when you are in one.
- Target systems in flight order. Up and Down change the order, Remove drops one, Scan opens it in the System section. The next target (the first one that is not where you are) is marked.
- Goals: your own goal and the squadron goal with progress, a form to start one (count, activity, faction, system, whole squadron or just you) and Stop. This week's Powerplay merits sit underneath.
- In a squadron campaign only the owner and officers can edit; members see the section read only.

### Missions

- The best missions to take for your campaigns, nearest first among work of the same value. It joins your active plans, targets, goals and power with each system's factions and states.
- Each row: the system and how far it is, why it matters, which faction to work for, which mission types to take (they follow that faction's state: an election wants courier, delivery, data and trade; a war wants combat), whose missions to skip, stations you have docked at, and today's count for an active plan.
- Buttons: Plot route (or Safe route), Show on map, Brief.
- **Safe routes** toggle: the same setting as on the map. When it is on, Safe route opens the map with a route that tries to avoid enemy factions and powers. A warning says what it means: more jumps, and no guarantee of safety.
- **Never work for** lists the factions whose missions only help the other side.
- **Missions you carry now** marks each open mission as helping, hurting or neutral.

### System

![System section](images/dashboard-system.jpg)

- Scan any system, or leave the box blank for where you are.
- The source and age of the data, the controlling faction, population and Powerplay state.
- Every faction with government, allegiance, state (and pending states) and an influence bar. Ours, the target and the controller are tagged.
- Recommended quiet moves, notes such as factions near retreat or expansion, faction pairs close enough to fight, and the Powerplay picture.
- An influence history chart when the galaxy feed has heard the system several times.
- "Simulate this system" carries the name over to the Simulator and runs it.

### Galaxy feed

![Galaxy feed section](images/dashboard-feed.jpg)

- How many systems the feed knows and has heard in the last day, and when the last message arrived.
- Alerts from the last three days: control changes, our or the target faction going to war, election or civil war, Expansion and Retreat, influence swings, and our power's systems tipping into undermining.
- Look up where a faction is present, a power's systems with undermining against reinforcement (shown above), or who holds what around a system.
- Everything here comes from other players' uploaders and is marked unverified.

### Simulator

![Simulator section](images/dashboard-simulator.jpg)

- Set the system, the goal (take control or remove the target), how many commanders, hours a day, work per hour, days and runs, then Run simulation. Refresh data fetches the system again from EDSM.
- Leave work per hour blank to use the rate measured from your logged play; the box shows it once there is enough (3 hours). The line above the ranking says whether the rate was measured and where the station data came from.
- The factions table lets you try "what if": change any faction's starting influence, or which faction is ours and which is the target, and run again. It also lists each faction's stations with the services they offer (market, cartographics, genomics) and its active and pending states.
- Notes under the ranking explain what shaped the result, such as a running election, a faction whose stations cannot take trade or data, or a measured work rate.
- Strategies ranked best first, with success chance, median days to the goal, footprint (how visible the campaign is) a day, average conflicts, and your real results with that strategy when you have any.

### Simulator replay

![Simulator replay](images/dashboard-replay.jpg)

- Click a strategy to watch one sample run of it day by day. Play, pause, drag the slider to any day, and pick the speed. New run rolls the dice again for every strategy.
- Influence lines move as the days pass; ours is orange and the target red. Conflict days are shaded and a control change is marked on the chart.
- The line under the chart shows who controls the system, which faction we are backing, the score of every running war or election, and how much the day's work counts when states change it.
- The event list follows along: conflicts pending, starting and ending, states starting and ending, expansions, control changing hands, factions retreating, and the day the goal was reached.
- What the simulator has learned so far is shown at the bottom.

### Powerplay

![Powerplay section](images/dashboard-powerplay.jpg)

- Set the system (blank for where you are), the goal (or Pick for me), commanders, hours a day, merits per hour (blank for your measured rate), weeks and runs, then Run Powerplay weeks.
- Where it stands: the state, controlling power, control progress, this week's reinforcement and undermining, how far into the week the reading is and how many earlier weeks were seen. The line above says where the reading came from; a reading from the live feed is marked as unverified.
- Outlook: the chance of the goal within the weeks chosen, the median number of weeks, what the squadron adds a week, what other players add a week, and the merits still needed this week.
- One sample run is drawn week by week, with state changes marked, and listed in a table under the chart.
![Powerplay learning setting](images/dashboard-powerplay-learning.jpg)

- What the model learns from: a checkbox to also learn from the live galaxy feed, with a warning beside it. The feed trains the model much faster, but anyone can send reports to it, so it is off by default and the model learns from your own and your teammates' jumps. The line under it says how many reading pairs came from each source.

### Squadron

![Squadron section](images/dashboard-squadron.jpg)

- The shared campaign's name, your role, and the invite with Copy and New code (the old code stops working).
- The squadron goal with each commander's share.
- Members and roles. Owners and officers get Promote, Demote and Remove; each asks you to confirm first.
- Sync now sends anything waiting and fetches teammates' work. Leave asks first and keeps your own campaign file.
- When you are not in a squadron campaign, this section offers Join (paste an invite) and Create.

### Work log

![Work log section](images/dashboard-worklog.jpg)

- Everything logged for the campaign, yours and teammates', newest first, with the BGS tick each entry belongs to. Type in the filter to narrow it by system, faction, commander or kind.
- Log work by hand for things the game does not record.
- What changed: runs the change report against EDSM on demand and shows it here.

## Commands and voice

Type in the box at the bottom of the comms panel, or press the microphone button (or Ctrl+Space) and speak.

- **Plain text goes to COVAS:NEXT** exactly as if you had typed it in its own chat. The assistant answers in comms and out loud, and can use every action it has, including ship controls: "request docking", "deploy landing gear", "plot a route to the next target".
- **Text starting with / runs an advisor command right here**, without the AI: `/brief Gongali`, `/sim`, `/changes`, `/live faction Our Faction`, `/region Lu Dis 30`, `/targets`, `/target add Gongali`, `/next`, `/goal start 20 missions`, `/goal`, `/campaign`, `/squadron`, `/learnings`, `/playbook elections`. `/help` lists them all.
- When COVAS:NEXT is not running, everything you type runs as an advisor command.

The microphone uses the browser's own speech recognition, which in Edge and Chrome sends the audio to Microsoft or Google to turn it into text. If you would rather not, keep using COVAS:NEXT's own voice input; everything you say there shows up in the comms panel too.

## Privacy and safety

- The dashboard runs only on `127.0.0.1`, so nothing else on your network can reach it.
- Every request needs a secret key kept in `dash_token.txt` in your campaign data folder. The window gets it in its address when it opens and then removes it from the address bar. Other websites open in your browser cannot read the dashboard or send it commands.
- The page loads nothing from the internet: no outside scripts, styles or fonts.
- Text from the game, the galaxy feed and teammates is always shown as plain text, never run as page code.
- Changing the shared campaign follows the same rules as by voice: only the squadron owner or an officer can, and removing members or leaving asks you to confirm first.
- Simulator runs from the dashboard are not saved to the simulator history unless you run them from the assistant or the command line, so trying "what if" numbers does not change what the simulator learns.

## Settings

- Different port: put a number (for example `47800`) in `dash_port.txt` in the campaign data folder. If the port is taken the next free one is used.
- New key: delete `dash_token.txt` and restart COVAS:NEXT. Old windows stop working; open the dashboard again.
- Turn it off: put an empty file named `no_dashboard.txt` in the `EDTerritory` plugin folder and restart COVAS:NEXT.
