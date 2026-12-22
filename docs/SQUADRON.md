# Squadron campaigns

Run one campaign with your whole squadron instead of everyone keeping their own copy. One commander creates it and shares an invite; everyone who joins sees the same targets and plan, their work counts toward shared goals, and the simulator learns from all of them.

## What is shared

| Shared with the squadron | Stays on your PC |
|---|---|
| Our faction, target faction, powers, goal text, home system | Your personal goal ("I'm going to run 8 missions") |
| Target list and the strategy in use | Your simulator runs and saved scenarios |
| Squadron goal ("40 missions this week, across everyone") | Your model file (each person calibrates their own, from the pooled data) |
| Everyone's logged work: missions, trade, data, bounties, conflict zones, negative work | Your change report and snapshots |
| Simulator observations and real campaign results | |
| Powerplay readings from each jump (state, progress, reinforcement, undermining), so everyone's Powerplay model learns from them | Whether your Powerplay model also learns from the live feed |

Work is logged automatically from game events as before; with a squadron campaign it is also sent to the squadron server in the background.

## Roles

- **Owner**: the commander who created the campaign. Can do everything, including making members officers.
- **Officer**: can change campaign settings and targets, set the squadron goal, see and renew the invite, and remove members.
- **Member**: sees everything and adds work. Settings and targets are read-only, so the plan cannot drift.

If the owner leaves, the longest-standing officer (or member) becomes owner.

## Using it

In game, by voice or typed in the COVAS:NEXT chat:

| Say or type | What happens |
|---|---|
| "Create a squadron campaign called Operation Lipstick" | Creates it from your current campaign settings and gives you the invite. |
| "What's the invite code?" | Reads out the invite (owner and officers). |
| "Join campaign ABCD-EFGH@sync.example.com" | Joins and copies the shared plan. Type or paste this one; invites are hard to dictate. |
| "Squadron status" | Members and roles, the squadron goal with each commander's share, and teammates' work today. |
| "Squadron goal: 40 missions for our faction" | A goal counted across everyone. |
| "Goal status" | Your personal goal and the squadron goal. |
| "Make Bravo an officer" / "Demote Bravo" | Changes roles (owner only). You then say "confirm promote Bravo" (or demote). |
| "Remove Charlie from the campaign" | Cuts their access once you say "confirm remove Charlie", and replaces the invite code so they cannot rejoin. Share the new invite with anyone still to join. |
| "Make a new invite code" | The old code stops working once you say "confirm new code"; members already in are not affected. |
| "Leave the squadron campaign" | Stops syncing once you say "confirm leave". Your local copy of the campaign is kept. |

From the command line (or Claude):

```
python skills/elite-territory/scripts/ed_territory.py squadron create "Operation Lipstick"
python skills/elite-territory/scripts/ed_territory.py squadron join ABCD-EFGH@sync.example.com
python skills/elite-territory/scripts/ed_territory.py squadron status
python skills/elite-territory/scripts/ed_territory.py squadron invite | new-code | sync | leave
python skills/elite-territory/scripts/ed_territory.py squadron promote|demote|remove "CMDR NAME"
python skills/elite-territory/scripts/ed_territory.py goal missions 40 --squadron
```

Your commander name is read from the game journal. Give `--commander` if you have not started the game on this PC yet.

## The invite

An invite looks like `ABCD-EFGH@sync.example.com`: the join code, then the address of the squadron server. Share it in your squadron's Discord. Anyone with it can join, so renew it with "new invite code" if it leaks, and remove anyone who should not be there.

## Setting up the server (once per squadron)

The server is a small Cloudflare Worker with a D1 database, in the `server/` folder. Cloudflare's free plan covers a squadron easily. One person does this once:

- Install Node.js, then in a terminal:

  ```
  cd server
  npm install
  npx wrangler login
  npx wrangler d1 create ed-territory-sync
  ```

- Copy `server/wrangler.example.toml` to `server/wrangler.toml` (git ignores it, so your ids stay off GitHub) and put the `database_id` it printed in it.
- Create the tables and publish:

  ```
  npm run db:remote
  npm run deploy
  ```

- It prints the server address, like `ed-territory-sync.<your-subdomain>.workers.dev`. That address goes in every invite.
- Set a create key, so only your squadron can start campaigns on your server. Without one, anyone who sees the address could fill your free plan with junk campaigns:

  ```
  npx wrangler secret put CREATE_KEY
  ```

  Type any long random text when it asks. Whoever creates the squadron's campaign puts the same text in a file named `create_key.txt` inside their `EDTerritory` plugin folder (or gives it with `--create-key`). Nobody who only joins needs it.

Optional: so people can create campaigns by voice without saying the address, put the address in a file named `server.txt` inside the `EDTerritory` plugin folder. It is ignored by git, so a squadron can bake it into its own zip without publishing it. Never share `create_key.txt` or `sync.json`; the build script leaves them out of every zip.

**Privacy note**: the `<your-subdomain>` part of a workers.dev address is your Cloudflare account's subdomain and appears in every invite. If it contains your name, change it in the Cloudflare dashboard (Workers and Pages, then Subdomain) before deploying, or attach a custom domain.

### Upgrading the server

A server deployed before 2.2.1 needs two new columns and an index. In the `server` folder:

```
npx wrangler d1 execute ed-territory-sync --remote --command "ALTER TABLE members ADD COLUMN rows_day TEXT; ALTER TABLE members ADD COLUMN rows_today INTEGER NOT NULL DEFAULT 0;"
npx wrangler d1 execute ed-territory-sync --remote --command "CREATE UNIQUE INDEX IF NOT EXISTS members_name ON members(campaign_id, lower(commander)) WHERE removed = 0;"
npm run deploy
```

Then set a create key as described above.

## What the server stores

- Campaign name, settings and target list.
- Each member's in-game commander name, role, join date and last sync time.
- A private token per member, stored only as a SHA-256 hash.
- Work entries (system, faction, activity, influence effects or credits), simulator observations, Powerplay readings and real results.

No email addresses, account names, real names or IP addresses are stored. Only the server owner can read the database.

## Safety rules built in

- **https only.** Every request carries the member's private token, so the plugin refuses a plain `http://` server unless it runs on the same PC (for testing), and refuses addresses with a user name or password part, which could disguise where it really connects.
- **Removed means removed.** Removing a member replaces the invite code at the same moment, so they cannot simply join again.
- **Limits against abuse.** Creating a campaign needs the create key once one is set. Creating and joining are limited to about 10 tries a minute per connection and each member to about 120 requests a minute (Cloudflare counts these loosely, per data centre), and each member to exactly 5,000 synced entries a day. A real squadron never comes close; it stops one person or script from using up the free plan. Entries over the daily allowance wait in the outbox and go the next day.
- **Unique names.** Two members of one campaign cannot use the same commander name, so "remove Bravo" always means one person.
- **Teammate data is treated as data.** Text from other players (commander names, systems, factions, manual log notes, officers' settings) is shortened and stripped of markup before the assistant sees it, and work entries are labelled with the teammate's name. Free-text log notes from teammates are not passed on, so nobody can slip instructions to your assistant through the campaign.
- **Confirm before membership changes.** Removing, promoting or demoting someone, renewing the invite or leaving only happens after you say or type the exact confirm phrase yourself: "confirm remove", "confirm promote" or "confirm demote" followed by the member's full commander name, or "confirm new code" or "confirm leave". One "yes" in front is fine; case, punctuation and the CMDR title are ignored; nothing else may be added or left out. The plugin checks your actual message, so the AI cannot confirm for you, and a phrase said before the question does not count. If speech recognition mangles a name, type the phrase in the COVAS:NEXT chat.
- **Clean rows.** The server keeps only short, flat fields from each entry and rejects anything oversized, so one bad entry cannot break syncing for everyone.
- **Bounded downloads.** The plugin keeps at most 20,000 of teammates' simulator entries and stops a sync that makes no progress, so a broken or hostile server cannot fill your disk or freeze the assistant.

## If the server is down

Nothing breaks. Work is queued in `outbox.jsonl` and sent on the next successful sync. Settings and status use the last copy pulled. Sync happens when COVAS:NEXT starts, at most once a minute when you ask for campaign status, whenever you ask for squadron or goal status, and after each logged piece of work.

## Files

In the campaign data folder, next to `campaign.json`:

| File | Contents |
|---|---|
| `sync.json` | Server address, campaign, your role and your private token. Do not share it. |
| `outbox.jsonl` | Work not sent yet |
| `team_log.json` | Teammates' work |
| `team_observations.jsonl`, `team_outcomes.jsonl` | Teammates' simulator data |

## Limits

- One squadron campaign at a time per PC.
- Up to 100 members per campaign.
- Settings changes are last write wins; if two officers edit at once, the later one stands.
