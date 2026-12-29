import io
import json
import math
import os
import random
import sys
import requests
from PIL import Image, ImageDraw, ImageFont
from google import genai
from google.genai import types

# --- YOUR 6 TEAM IDs ---
TEAM_IDS = [291270, 320667, 291268, 291269, 291267, 291266]

# Players who are permanently immune from the Wheel of Doom
EXCLUDED_NAMES = {"dasilva"}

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

WHEEL_COLORS = [
    "#e90052", "#37003c", "#00ff85", "#04f5ff", "#ff2882",
    "#ffb703", "#8338ec", "#ff006e", "#3a86ff", "#fb5607",
]

# Initialise Gemini client if an API key is set
ai_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None


def get_bootstrap_and_players():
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
    return static_data, players


def get_current_gw_status(static_data):
    game_data = requests.get("https://draft.premierleague.com/api/game").json()
    current_gw = game_data["current_event"]
    is_finished = game_data.get("current_event_finished", False)

    # Cross-check bootstrap-static events.data in case /api/game lags behind
    events_obj = static_data.get("events", {})
    events_list = events_obj.get("data", []) if isinstance(events_obj, dict) else events_obj
    for ev in events_list:
        if ev.get("id") == current_gw and ev.get("finished"):
            is_finished = True
            break

    return current_gw, is_finished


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


def _load_font(size):
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def build_wheel_gif(labels, winner_idx, title):
    """Generates a smooth spinning wheel GIF that decelerates onto winner_idx."""
    size = 420
    cx, cy = size // 2, size // 2 + 12
    radius = 165
    n = len(labels)
    slice_angle = 360.0 / n

    font_title = _load_font(18)
    font_label = _load_font(12)
    font_result = _load_font(16)

    # Calculate final rotation so the center of winner_idx lands at the top pointer (270 deg)
    winner_center = (winner_idx + 0.5) * slice_angle
    target_angle = (270.0 - winner_center) % 360.0
    total_rotation = 360.0 * 4 + target_angle  # 4 full dramatic spins

    num_frames = 36
    pause_frames = 14
    frames = []

    def draw_frame(angle_offset, show_winner=False):
        img = Image.new("RGB", (size, size), "#0f0714")
        draw = ImageDraw.Draw(img)

        # Title at top
        draw.text((size // 2, 18), title, fill="#00ff85", font=font_title, anchor="mm")

        # Wheel slices
        bbox = [cx - radius, cy - radius, cx + radius, cy + radius]
        for i, name in enumerate(labels):
            start = angle_offset + i * slice_angle
            end = start + slice_angle
            color = WHEEL_COLORS[i % len(WHEEL_COLORS)]
            if show_winner and i == winner_idx:
                color = "#00ff85"
            draw.pieslice(bbox, start=start, end=end, fill=color, outline="#0f0714", width=2)

            # Player label positioned along slice bisector
            mid_rad = math.radians(start + slice_angle / 2.0)
            tx = cx + math.cos(mid_rad) * (radius * 0.63)
            ty = cy + math.sin(mid_rad) * (radius * 0.63)
            short_name = name[:10]
            draw.text((tx, ty), short_name, fill="#ffffff" if color != "#00ff85" else "#0f0714", font=font_label, anchor="mm")

        # Center hub
        draw.ellipse([cx - 22, cy - 22, cx + 22, cy + 22], fill="#0f0714", outline="#ffffff", width=3)

        # Top pointer triangle
        draw.polygon([(cx - 12, cy - radius - 10), (cx + 12, cy - radius - 10), (cx, cy - radius + 12)], fill="#ffb703")

        if show_winner:
            draw.rectangle([20, size - 36, size - 20, size - 6], fill="#1b0f24", outline="#00ff85", width=2)
            draw.text((size // 2, size - 21), f"ELIMINATED: {labels[winner_idx]}", fill="#00ff85", font=font_result, anchor="mm")

        return img

    # Ease-out cubic deceleration so the wheel slows right down before stopping
    for f in range(num_frames):
        t = f / (num_frames - 1)
        eased = 1.0 - (1.0 - t) ** 3
        frames.append(draw_frame(total_rotation * eased, show_winner=False))

    winner_frame = draw_frame(total_rotation, show_winner=True)
    for _ in range(pause_frames):
        frames.append(winner_frame)

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=65,
        loop=0,
    )
    buf.seek(0)
    return buf


def spin_and_send():
    static_data, players_map = get_bootstrap_and_players()
    current_gw, is_finished = get_current_gw_status(static_data)
    if not should_run(current_gw, is_finished):
        sys.exit(0)

    fields = []
    gif_files = {}

    for idx, team_id in enumerate(TEAM_IDS):
        team_name, manager_name = get_team_info(team_id)

        picks_url = f"https://draft.premierleague.com/api/entry/{team_id}/event/{current_gw}"
        picks_data = requests.get(picks_url).json()
        raw_squad_ids = [pick["element"] for pick in picks_data["picks"]]

        # Exclude Dasilva (and any other immune player) before spinning
        eligible_ids = [
            pid for pid in raw_squad_ids
            if players_map.get(pid, {}).get("name", "").lower() not in EXCLUDED_NAMES
        ]

        if not eligible_ids:
            continue

        winner_pos = random.randrange(len(eligible_ids))
        eliminated_id = eligible_ids[winner_pos]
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

        # Generate spinning wheel GIF for this manager
        wheel_labels = [players_map.get(pid, {}).get("name", f"#{pid}") for pid in eligible_ids]
        gif_buf = build_wheel_gif(wheel_labels, winner_pos, f"{manager_name} — GW{current_gw}")
        gif_files[f"file{idx}"] = (f"wheel_{team_id}.gif", gif_buf, "image/gif")

    payload = {
        "username": "FPL Wheel of Doom",
        "embeds": [
            {
                "title": f"🎡 Gameweek {current_gw} — The Wheel Has Spoken!",
                "description": "Every manager must waive or trade out their selected player before the next deadline. *(Dasilva is permanently immune.)*",
                "color": 0xE90052,
                "fields": fields,
            }
        ],
    }

    # Send the summary embed + all spinning wheel GIFs in one Discord post
    multipart = {"payload_json": (None, json.dumps(payload), "application/json")}
    multipart.update(gif_files)

    response = requests.post(DISCORD_WEBHOOK_URL, files=multipart)
    response.raise_for_status()
    mark_gw_done(current_gw)
    print(f"Successfully sent GW{current_gw} results and wheel GIFs to Discord!")


if __name__ == "__main__":
    spin_and_send()
