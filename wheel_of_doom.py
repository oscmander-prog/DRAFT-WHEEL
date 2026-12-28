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
        f"who has {player_info['points']} total points and {player_info['form']} form this season.\n\n"
        f"Write ONE short, funny, punchy roast (max 2 sentences) mocking their luck or teasing them about losing this specific player. "
        f"Do not use quotes, hashtags, or emojis. Just return the roast."
    )

    try:
        response = ai_client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.9),
        )
        return response.text.strip()
    except Exception as e:
        print(f"Gemini API error for {manager_name}: {e}")
        return random.choice(FALLBACK_ROASTS)

def spin_and_send():
    current_gw, is_finished = get_current_gw()
    if not should_run(current_gw, is_finished):
        sys.exit(0)

    players_map = get_player_map()
    fields = []

    for team_id in TEAM_IDS:
        team_name, manager_name = get_team_info(team_id)

        picks_url = f"https://draft.premierleague.com/api/entry/{team_id}/event/{current_gw}"
        picks_data = requests.get(picks_url).json()
        squad_ids = [pick["element"] for pick in picks_data["picks"]]

        if not squad_ids:
            continue

        eliminated_id = random.choice(squad_ids)
        player_info = players_map.get(
            eliminated_id,
            {"name": f"Player #{eliminated_id}", "position": "", "club": "Unknown", "points": 0, "form": "0.0"},
        )
        label = f"{player_info['name']} ({player_info['position']})" if player_info["position"] else player_info["name"]
        roast = generate_roast(manager_name, team_name, player_info, current_gw)

        fields.append({
            "name": f"💀 {team_name} ({manager_name})",
            "value": f"**Eliminated:** `{label}`\n*{roast}*",
            "inline": False
        })

    payload = {
        "username": "FPL Wheel of Doom",
        "embeds": [
            {
                "title": f"🎡 Gameweek {current_gw} — The Wheel Has Spoken!",
                "description": "Every manager must waive or trade out their selected player before the next deadline.",
                "color": 0xE90052,
                "fields": fields
            }
        ]
    }

    response = requests.post(DISCORD_WEBHOOK_URL, json=payload)
    response.raise_for_status()
    mark_gw_done(current_gw)
    print(f"Successfully sent GW{current_gw} results to Discord!")

if __name__ == "__main__":
    spin_and_send()
