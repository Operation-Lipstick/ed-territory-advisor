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
- **Missions you carry now** reads every active mission from the journal: what it needs (goods and count, wing progress, what is in your hold, what is still to get), the hand-in station, time left, reward, and whether it helps, hurts or is neutral for the campaign. For goods you have to find, it lists the nearest markets that sell them and fit your landing pad, best whole trip first, with stock, price, data date and threat (market data from Ardent Insight, so check the date). The route is shown as legs, buy then hand in, each with a Plot button; the game takes one destination at a time. Buttons above the list sort your missions by the game's types (All, Combat, Transportation, Freelance, Infiltration, Support, Thargoid) with a count on each. Best missions to take has the same buttons, and a picked type narrows each system's Take line to that type's work. Markets in enemy space or held by the campaign target are labelled Enemy with the reason, and the route avoids them when another market will do.
- **Where to hand in.** Each mission shows where to hand it in. If the mission names no place, it shows where you took it instead: the station, or the settlement and its planet, or the planet, or the system. When the hand-in is somewhere else, a Taken at line shows where you took it.
- **Finding it yourself.** If you forget where a mission goes and the dashboard is closed, the game keeps it on your PC. Open `%USERPROFILE%\Saved Games\Frontier Developments\Elite Dangerous\` (paste it into File Explorer's address bar or Win+R) and search the newest `Journal.<date>.log` files for `MissionAccepted`. Each one names `DestinationSystem` and usually `DestinationStation`. If the station is missing, the `Docked`, `Location` or `ApproachSettlement` line just above it shows where you took the mission. No other file there holds missions. To ask Claude, paste: "My Elite Dangerous journals are in %USERPROFILE%\Saved Games\Frontier Developments\Elite Dangerous\Journal.*.log. Find my active missions (MissionAccepted with no later MissionCompleted, MissionFailed or MissionAbandoned for the same MissionID) and tell me where to hand each one in. If a mission has no DestinationStation, use the last Docked, Location or ApproachSettlement line before it to say where I took it."

### Market

Three sub tabs at the top: Location, Compare two markets and Find a commodity.

- **Location.** Choose a location to view market data: type part of any station's name (every station with a market, nearest to you first), or click the box to pick one you docked at in the last 30 days. It starts on the last station your campaign faction runs (Laconia Reclamation for FFMF). Under the box: the station, where its prices come from and how old they are, and its alignment. Then two lists:
  - **Bring here**: every good the station buys, with the nearest market that sells it and fits your landing pad (fleet carriers left out), that seller's price, stock and alignment, the profit per ton and what one full hold would make. More opens the other sellers in range. Range sets how far to look: 30, 60, 100, 150 or 200 ly; wider finds more goods but takes longer the first time.
  - **Buy here**: every good the station sells, with price and stock.
  - One row of filters works on both: type of goods, sort high to low or low to high (profit for Bring here, price for Buy here), mission goods only, and a text filter for goods or stations.
- **Compare two markets.** Pick station A and station B the same way; each shows once, under its box, with its price source and alignment. Every good either one trades is listed with the price to buy at one, the price the other pays, and the profit per ton. Trade picks the direction; Type, Sort, Mission goods only and Goods with no trade too narrow it. Swap A and B trades them over. The pair is remembered.
- **Find a commodity.** Type a good's name (the box suggests names) to see where to buy it, nearest first, and where to sell it, best price first, around you within the Location range, each with price, stock or demand, data age and alignment, plus what your chosen location pays for it.
- **Mission goods** carry a blue Mission label everywhere; hover it to see which mission, how many it still needs and where it goes.
- **Alignment** on every station: who runs it, with its allegiance and government. Only factions you set yourself get a label: Campaign faction for the faction you back on the Campaign tab (not your own allegiance or Powerplay power), and Campaign target for the target you set; nobody else's install labels a station unless they set it. Anything known against you in that system (wanted, a hostile faction, a rival power or threat) shows as a red Caution line instead. A station the websites do not know takes its faction from your journal if you docked there.
- **Station rates.** Click any station name to open everything it sells and buys, with a filter, and buttons to view it as the location or put it in the comparison as A or B. Esc or Close shuts it.
- **Where prices come from.** A station you have docked at uses the game's own Market.json, saved each time you open its commodities screen (`market_snaps.json`), so it is as fresh as your last visit. Other stations use players' uploads through EDDN, from Ardent Insight, or from Spansh when Ardent has none or an older copy. Every row shows the date. A station nobody with an upload tool has visited has no prices anywhere. Names and categories of goods come from the game, else from EDCD's FDevIDs list (fetched once a week).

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
