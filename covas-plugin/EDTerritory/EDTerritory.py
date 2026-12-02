"""COVAS:NEXT plugin: Elite Dangerous territory advisor.

Every feature is a tool the assistant calls on a voice or text request, with
any LLM provider COVAS:NEXT supports (OpenAI included). In-game actions reuse
COVAS:NEXT's own controls (for example plotToTarget for routes); this plugin
never presses keys itself and never repeats gameplay on its own.

All analysis lives in ed_territory_core.py.
"""

import os
import sys
from typing import Any, override

from pydantic import BaseModel, Field

from lib.PluginHelper import PluginHelper
from lib.Logger import log
from lib.PluginBase import PluginBase, PluginManifest
from lib.Event import GameEvent, PluginEvent

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if PLUGIN_DIR not in sys.path:
    sys.path.insert(0, PLUGIN_DIR)

import ed_territory_core as core  # noqa: E402

GOAL_EVENT = "territory_goal_progress"


# ---------------------------------------------------------------- arguments ---

class NoArgs(BaseModel):
    pass


class SystemArgs(BaseModel):
    system_name: str = Field(
        default="",
        description="Star system name. Leave empty for the system the commander is in now.",
    )


class RegionArgs(BaseModel):
    center_system: str = Field(description="System at the centre of the scan.")
    radius_ly: float = Field(default=20, description="Scan radius in light years, 1 to 100.")
    faction_name: str = Field(default="", description="Optional faction to list holdings for.")


class CampaignArgs(BaseModel):
    our_faction: str = Field(default="", description="Minor faction we are building up.")
    target_faction: str = Field(default="", description="Minor faction we want to displace.")
    our_power: str = Field(default="", description="Powerplay power we are pledged to.")
    target_power: str = Field(default="", description="Powerplay power we are working against.")
    goal: str = Field(default="", description="Short goal, e.g. 'take the Col 285 sector quietly'.")
    home_system: str = Field(default="", description="Our base system.")


class LogArgs(BaseModel):
    system_name: str = Field(description="System where the work was done.")
    faction_name: str = Field(description="Faction the work helped or hurt.")
    activity: str = Field(description="What was done, e.g. '6 missions', '40M trade profit'.")
    note: str = Field(default="", description="Optional note.")


class TopicArgs(BaseModel):
    topic: str = Field(
        default="",
        description=("Playbook topic: layers, influence basics, raise influence, quiet pressure, "
                     "conflicts, states, elections, dilution, regional campaign, powerplay, "
                     "undermining, opsec. Empty lists topics."),
    )


class TargetsArgs(BaseModel):
    action: str = Field(default="list", description="list, add, remove or clear.")
    system_name: str = Field(default="", description="System to add or remove.")


class GoalArgs(BaseModel):
    activity: str = Field(description="missions, trade, data, organic or bounties.")
    count: int = Field(description="How many to complete, e.g. 8.")
    faction_name: str = Field(default="", description="Only count work for this faction. Empty uses our faction.")
    system_name: str = Field(default="", description="Only count work in this system. Empty counts anywhere.")


# ------------------------------------------------------------------- plugin ---

def _state(projected_states: Any, key: str) -> dict:
    try:
        st = (projected_states or {}).get(key)
    except AttributeError:
        return {}
    if st is None:
        return {}
    if hasattr(st, "model_dump"):
        return st.model_dump()
    return st if isinstance(st, dict) else {}


class EDTerritory(PluginBase):
    def __init__(self, plugin_manifest: PluginManifest):
        super().__init__(plugin_manifest)
        self.settings_config = None
        self.data_dir = None
        self.helper: PluginHelper | None = None
        self.station = None
        self.station_faction = None

    @override
    def on_chat_start(self, helper: PluginHelper):
        self.helper = helper
        # Fixed path so the Claude skill (scripts/ed_territory.py) shares the same campaign file.
        appdata = os.environ.get("APPDATA") or os.path.dirname(os.path.dirname(PLUGIN_DIR))
        self.data_dir = os.path.join(appdata, "com.covas-next.ui", "plugin_data", "EDTerritory")

        reg = helper.register_action
        reg("territory_system_brief",
            "Faction influence, conflicts, states, Powerplay status and recommended low-visibility moves "
            "for a star system. Use for any question about taking over, flipping or destabilising a system.",
            SystemArgs, self.system_brief, "global")
        reg("territory_region_scan",
            "Scan populated systems around a centre system and list who controls them, "
            "optionally the systems a given faction holds. Use for sector or regional planning.",
            RegionArgs, self.region_scan, "global")
        reg("territory_set_campaign",
            "Save or update the takeover campaign: our faction, target faction, powers, goal, home system.",
            CampaignArgs, self.set_campaign, "global")
        reg("territory_get_campaign",
            "Read the saved takeover campaign, target list, tracked goal and latest logged work.",
            NoArgs, self.get_campaign, "global")
        reg("territory_log_op",
            "Manually log work done for or against a faction. Missions, trade, data and bounty "
            "handins are logged automatically, so only use this for other work.",
            LogArgs, self.log_op, "global")
        reg("territory_playbook",
            "Get BGS and Powerplay tactics for quiet takeovers on a topic.",
            TopicArgs, self.playbook, "global")
        reg("territory_targets",
            "Manage the ordered list of campaign target systems: list, add, remove or clear.",
            TargetsArgs, self.targets, "global")
        reg("territory_next_target",
            "Get the next campaign target system. After it returns a system, call plotToTarget with "
            "that system to plot the route, unless the commander only asked which one is next.",
            NoArgs, self.next_target, "global")
        reg("territory_station_advice",
            "While docked or arriving at a station: whose station it is, whether to sell data or trade "
            "here, and which factions' missions to take or skip on the mission board for the campaign.",
            NoArgs, self.station_advice, "global")
        reg("territory_mission_review",
            "Review the commander's active missions against the campaign: which help our faction, "
            "which help the target.",
            NoArgs, self.mission_review, "global")
        reg("territory_track_goal",
            "Start counting a repeatable activity the commander will do themselves, e.g. 8 missions "
            "for our faction. Progress is counted automatically from game events and announced.",
            GoalArgs, self.track_goal, "global")
        reg("territory_goal_status",
            "How far the commander is through the tracked goal.",
            NoArgs, self.goal_status, "global")

        helper.register_sideeffect(self.on_event)
        helper.register_event(GOAL_EVENT, lambda e: True, self.goal_prompt)
        helper.register_status_generator(self.status)
        log("debug", f"Actions registered for {self.plugin_manifest.name}")

    @override
    def on_chat_stop(self, helper: PluginHelper):
        self.helper = None

    # ----------------------------------------------------------- reactions ---

    def on_event(self, event, states) -> None:
        if not isinstance(event, GameEvent) or getattr(event, "historic", False):
            return
        ev = event.content or {}
        name = ev.get("event")
        if name == "Docked":
            self.station = ev.get("StationName")
            self.station_faction = (ev.get("StationFaction") or {}).get("Name")
            return
        if name == "Undocked":
            self.station = None
            self.station_faction = None
            return
        system = _state(states, "Location").get("StarSystem")
        moved = core.record_game_event(ev, system, self.station_faction, self.data_dir)
        if not moved or not self.helper:
            return
        half = moved["count"] // 2
        if moved["finished"] or (moved["count"] >= 6 and moved["done"] == half):
            self.helper.dispatch_event(PluginEvent(plugin_event_name=GOAL_EVENT, plugin_event_content=moved))

    def goal_prompt(self, event) -> str:
        m = event.plugin_event_content or {}
        if m.get("finished"):
            return (f"The commander just finished their tracked goal: {m.get('count')} {m.get('activity')}. "
                    "Tell them briefly and suggest the next step for the campaign.")
        return (f"The commander is halfway through their tracked goal: {m.get('done')} of "
                f"{m.get('count')} {m.get('activity')}. Mention it in one short sentence.")

    def status(self, states) -> list[tuple[str, Any]]:
        camp = core.load_campaign(self.data_dir)
        if not (camp.get("our_faction") or camp.get("target_faction")):
            return []
        line = f"our faction {camp.get('our_faction') or '?'}, target {camp.get('target_faction') or '?'}"
        if camp.get("targets"):
            line += f", target systems {', '.join(camp['targets'][:5])}"
        if camp.get("goal_run"):
            line += f". {core.goal_status(self.data_dir)}"
        return [("Territory campaign", line)]

    # ------------------------------------------------------------- actions ---

    def system_brief(self, args: SystemArgs, projected_states) -> str:
        try:
            data = core.get_system(args.system_name.strip() or None)
        except Exception as e:
            return f"Could not load system data: {e}"
        if not data:
            return "No data for that system. Check the spelling, or jump there so the journal has it."
        camp = core.load_campaign(self.data_dir)
        result = core.analyze(data, camp)
        pp = core.powerplay_brief(result.get("powerplay"), camp)
        return core.format_brief(result, pp, voice=True)

    def region_scan(self, args: RegionArgs, projected_states) -> str:
        camp = core.load_campaign(self.data_dir)
        faction = args.faction_name.strip() or camp.get("target_faction")
        try:
            scan = core.region_scan(args.center_system, args.radius_ly, faction)
        except Exception as e:
            return f"Region scan failed: {e}"
        return core.format_region(scan)

    def set_campaign(self, args: CampaignArgs, projected_states) -> str:
        camp = core.update_campaign(self.data_dir, **args.model_dump())
        return "Campaign saved: " + ", ".join(
            f"{k} {v}" for k, v in camp.items() if isinstance(v, str) and v)

    def get_campaign(self, args: NoArgs, projected_states) -> str:
        camp = core.load_campaign(self.data_dir)
        head = ", ".join(f"{k} {v}" for k, v in camp.items() if isinstance(v, str) and v)
        recent = camp.get("log", [])[-8:]
        ops = "\n".join(f"  {o['time']} {o['system']}: {o['activity']} for {o['faction']}" for o in recent)
        return (f"Campaign: {head or 'not set'}\n"
                f"Targets: {', '.join(camp.get('targets', [])) or 'none'}\n"
                f"Goal: {core.goal_status(self.data_dir)}\n"
                f"Recent work:\n{ops or '  none'}")

    def log_op(self, args: LogArgs, projected_states) -> str:
        core.log_op(args.system_name, args.faction_name, args.activity, args.note, self.data_dir)
        return f"Logged {args.activity} for {args.faction_name} in {args.system_name}."

    def playbook(self, args: TopicArgs, projected_states) -> str:
        return core.playbook(args.topic or None)

    def targets(self, args: TargetsArgs, projected_states) -> str:
        return core.targets(args.action, args.system_name.strip(), self.data_dir)

    def next_target(self, args: NoArgs, projected_states) -> str:
        here = _state(projected_states, "Location").get("StarSystem")
        nxt = core.next_target(here, self.data_dir)
        if not nxt:
            return "No target systems saved. Add some with territory_targets."
        return f"Next target system: {nxt}. To plot the route, call plotToTarget with system '{nxt}'."

    def station_advice(self, args: NoArgs, projected_states) -> str:
        loc = _state(projected_states, "Location")
        camp = core.load_campaign(self.data_dir)
        sysdata = None
        try:
            sysdata = core.get_system(loc.get("StarSystem") or None)
        except Exception:
            pass
        station = self.station or loc.get("Station")
        if not station and not loc.get("Docked"):
            return "Not docked. Ask again once docked, or ask for a system brief."
        faction = self.station_faction
        if not faction:  # docked before COVAS:NEXT started: read the last Docked event
            last = core.last_event({"Docked", "Undocked"}) or {}
            if last.get("event") == "Docked":
                station = station or last.get("StationName")
                faction = (last.get("StationFaction") or {}).get("Name")
        return "\n".join(core.station_advice(station, faction, sysdata, camp))

    def mission_review(self, args: NoArgs, projected_states) -> str:
        active = _state(projected_states, "Missions").get("Active") or []
        camp = core.load_campaign(self.data_dir)
        return "\n".join(core.mission_review(active, camp))

    def track_goal(self, args: GoalArgs, projected_states) -> str:
        return core.set_goal(args.activity, args.count, args.faction_name.strip(),
                             args.system_name.strip(), self.data_dir)

    def goal_status(self, args: NoArgs, projected_states) -> str:
        return core.goal_status(self.data_dir)
