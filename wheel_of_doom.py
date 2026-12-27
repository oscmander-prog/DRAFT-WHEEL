import os
import random
import requests

# --- YOUR 6 TEAM IDs ---
TEAM_IDS = [291270, 320667, 291268, 291269, 291267, 291266]

DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "YOUR_WEBHOOK_URL_HERE")

ROASTS = [
    "Pack your bags, the wheel has spoken.",
    "Time to hit the waivers and pray.",
    "Brutal luck. Good luck explaining this to the fans.",
    "Absolute scenes in the dressing room.",
    "Another victim claimed by the Wheel of Doom.",
    "Thank you for your service. Enjoy the waiver wire.",
]

def get_player_map():
    static_data = requests.get("https://draft.premierleague.com/api/bootstrap-static").json()
    return {
        p["id"]: f"{p['web_name']} ({static_data['element_types'][p['element_type'] - 1]['singular_name_short']})"
        for p in static_data["elements"]
    }

def get_current_gw():
    game_data = requests.get("https://draft.premierleague.com/api/game").json()
    # Automatically grabs the current (most recent active) Gameweek
    return game_data["current_event"]

def get_team_info(team_id):
    data = requests.get(f"https://draft.premierleague.com/api/entry/{team_id}/public").json()
    entry = data["entry"]
    team_name = entry["name"]
    manager_name = f"{entry['player_first_name']} {entry['player_last_name']}"
    return team_name, manager_name

def spin_and_send():
    players_map = get_player_map()
    current_gw = get_current_gw()
    fields = []

    for team_id in TEAM_IDS:
        team_name, manager_name = get_team_info(team_id)

        # Pull the 15-man squad for the most recent Gameweek
        picks_url = f"https://draft.premierleague.com/api/entry/{team_id}/event/{current_gw}"
        picks_data = requests.get(picks_url).json()
        squad_ids = [pick["element"] for pick in picks_data["picks"]]

        if not squad_ids:
            continue

        # Spin the wheel (random selection)
        eliminated_id = random.choice(squad_ids)
        eliminated_player = players_map.get(eliminated_id, f"Player #{eliminated_id}")
        roast = random.choice(ROASTS)

        fields.append({
            "name": f"💀 {team_name} ({manager_name})",
            "value": f"**Eliminated:** `{eliminated_player}`\n*{roast}*",
            "inline": False
        })

    payload = {
        "username": "FPL Wheel of Doom",
        "embeds": [
            {
                "title": f"🎡 Gameweek {current_gw} — The Wheel Has Spoken!",
                "description": "Every manager must waive or trade out their selected player before the next deadline.",
                "color": 0xE90052,  # Premier League hot pink
                "fields": fields
            }
        ]
    }

    response = requests.post(DISCORD_WEBHOOK_URL, json=payload)
    response.raise_for_status()
    print(f"Successfully sent GW{current_gw} results to Discord!")

if __name__ == "__main__":
    spin_and_send()
