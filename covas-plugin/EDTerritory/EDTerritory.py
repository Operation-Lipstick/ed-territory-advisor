"""COVAS:NEXT plugin: Elite Dangerous territory advisor.

Gives the assistant (any LLM provider, including OpenAI) tools to read
faction influence, spot conflicts, scan regions, track a takeover campaign
and pull tactics from the playbook. All logic lives in ed_territory_core.py.
"""

import os
import sys
from typing import override

from pydantic import BaseModel, Field

from lib.PluginHelper import PluginHelper
from lib.Logger import log
from lib.PluginBase import PluginBase, PluginManifest

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if PLUGIN_DIR not in sys.path:
    sys.path.insert(0, PLUGIN_DIR)

import ed_territory_core as core  # noqa: E402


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
    activity: str = Field(description="What was done, e.g. '6 missions', '40M trade profit', 'exo data 120M'.")
    note: str = Field(default="", description="Optional note.")


class TopicArgs(BaseModel):
    topic: str = Field(
        default="",
        description=("Playbook topic: layers, influence basics, raise influence, quiet pressure, "
                     "conflicts, states, elections, dilution, regional campaign, powerplay, "
                     "undermining, opsec. Empty lists topics."),
    )


class EDTerritory(PluginBase):
    def __init__(self, plugin_manifest: PluginManifest):
        super().__init__(plugin_manifest)
        self.settings_config = None
        self.data_dir = None

    @override
    def on_chat_start(self, helper: PluginHelper):
        # Fixed path so the Claude skill (scripts/ed_territory.py) shares the same campaign file.
        appdata = os.environ.get("APPDATA") or os.path.dirname(os.path.dirname(PLUGIN_DIR))
        self.data_dir = os.path.join(appdata, "com.covas-next.ui", "plugin_data", "EDTerritory")

        helper.register_action(
            "territory_system_brief",
            "Faction influence, conflicts, states, Powerplay status and recommended low-visibility moves "
            "for a star system. Use for any question about taking over, flipping or destabilising a system.",
            SystemArgs, self.system_brief, "global")
        helper.register_action(
            "territory_region_scan",
            "Scan populated systems around a centre system and list who controls them, "
            "optionally the systems a given faction holds. Use for sector or regional planning.",
            RegionArgs, self.region_scan, "global")
        helper.register_action(
            "territory_set_campaign",
            "Save or update the commander's takeover campaign: our faction, target faction, powers, goal, home system.",
            CampaignArgs, self.set_campaign, "global")
        helper.register_action(
            "territory_get_campaign",
            "Read the saved takeover campaign and the latest logged operations.",
            NoArgs, self.get_campaign, "global")
        helper.register_action(
            "territory_log_op",
            "Log work the commander just did for or against a faction, to track the campaign.",
            LogArgs, self.log_op, "global")
        helper.register_action(
            "territory_playbook",
            "Get BGS and Powerplay tactics for quiet takeovers on a topic.",
            TopicArgs, self.playbook, "global")
        log("debug", f"Actions registered for {self.plugin_manifest.name}")

    @override
    def on_chat_stop(self, helper: PluginHelper):
        pass

    # actions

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
            f"{k} {v}" for k, v in camp.items() if k not in ("log", "targets") and v)

    def get_campaign(self, args: NoArgs, projected_states) -> str:
        camp = core.load_campaign(self.data_dir)
        head = ", ".join(f"{k} {v}" for k, v in camp.items() if k not in ("log", "targets") and v)
        recent = camp.get("log", [])[-8:]
        ops = "\n".join(f"  {o['time']} {o['system']}: {o['activity']} for {o['faction']}" for o in recent)
        return f"Campaign: {head or 'not set'}\nRecent ops:\n{ops or '  none'}"

    def log_op(self, args: LogArgs, projected_states) -> str:
        core.log_op(args.system_name, args.faction_name, args.activity, args.note, self.data_dir)
        return f"Logged {args.activity} for {args.faction_name} in {args.system_name}."

    def playbook(self, args: TopicArgs, projected_states) -> str:
        return core.playbook(args.topic or None)
