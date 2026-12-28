import os
import random
import sys
import requests
from google import genai
from google.genai import types

# --- YOUR 6 TEAM IDs ---
TEAM_IDS = [291270, 320667, 291268, 291269, 291267, 291266]

DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
LAST_GW_FILE = "last_gw.txt"

FALLBACK_ROASTS = [
    "Pack your bags, the wheel has spoken.",
    "Time to hit the waivers and pray.",
    "Brutal luck. Good luck explaining this to the fans.",
    "Absolute scenes in the dressing room.",
    "Another victim claimed by the Wheel of Doom.",
]

# Initialise Gemini client if an API key is set
ai_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

def get_player_map():
    static_data = requests.get("https://draft.premierleague.com/api/bootstrap-static").json()
    teams_map = {t["id"]: t["name"] for t in static_data["teams"]}
    positions_map = {
        et["id"]: et["singular_name_short"] for et in static_data["element_types"]
    }

    players = {}
    for p in static_data["elements"]:
        players[p["id"]] = {
            "name": p["web_name"],
            "position": positions_map.get(p["element_type"], ""),
            "club": teams_map.get(p["team"], "Premier League"),
            "points": p.get("total_points", 0),
            "form": p.get("form", "0.0"),
        }
    return players

def get_current_gw():
    game_data = requests.get("https://draft.premierleague.com/api/game").json()
    return game_data["current_event"], game_data.get("current_event_finished", False)

def should_run(current_gw, is_finished):
    # Allow the manual "Run workflow" button to force a spin anytime
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return True

    if not is_finished:
        print(f"GW{current_gw} is not finished yet. Skipping.")
        return False

    if os.path.exists(LAST_GW_FILE):
        with open(LAST_GW_FILE, "r") as f:
            last_spun = f.read().strip()
            if last_spun == str(current_gw):
                print(f"Already spun for GW{current_gw}. Skipping.")
                return False

    return True

def mark_gw_done(current_gw):
    with open(LAST_GW_FILE, "w") as f:
        f.write(str(current_gw))

def get_team_info(team_id):
    data = requests.get(f"https://draft.premierleague.com/api/entry/{team_id}/public").json()
    entry = data["entry"]
    team_name = entry["name"]
    manager_name = f"{entry['player_first_name']} {entry['player_last_name']}"
    return team_name, manager_name

def generate_roast(manager_name, team_name, player_info, current_gw):
    if not ai_client:
        return random.choice(FALLBACK_ROASTS)

    prompt = (
        f"You are a cheeky British football pundit running an FPL Draft 'Wheel of Doom' in a Discord group chat. "
        f"In Gameweek {current_gw}, manager {manager_name} (team name: '{team_name}') just spun the wheel and "
        f"was forced to drop {player_info['name']} ({player_info['position']}, {player_info['club']}), "
        f"who has {player_info['points']} total points and {player_info
