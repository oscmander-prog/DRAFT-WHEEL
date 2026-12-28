import os
import sys
import requests

# --- CONFIGURATION ---
LEAGUE_ID = os.getenv("FPL_DRAFT_LEAGUE_ID", "55369")  # Replace with your league ID
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
LAST_H2H_MATRIX_FILE = "last_h2h_matrix_gw.txt"

def get_current_gw():
    game = requests.get("https://draft.premierleague.com/api/game").json()
    return game["current_event"], game.get("current_event_finished", False)

def should_run(current_gw, is_finished):
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return True

    if not is_finished:
        print(f"GW{current_gw} not finished yet. Skipping.")
        return False

    if os.path.exists(LAST_H2H_MATRIX_FILE):
        with open(LAST_H2H_MATRIX_FILE, "r") as f:
            if f.read().strip() == str(current_gw):
                print(f"Already posted H2H Matrix for GW{current_gw}. Skipping.")
                return False
    return True

def mark_done(current_gw):
    with open(LAST_H2H_MATRIX_FILE, "w") as f:
        f.write(str(current_gw))

def run_h2h_matrix():
    current_gw, is_finished = get_current_gw()
    if not should_run(current_gw, is_finished):
        sys.exit(0)

    league = requests.get(f"https://draft.premierleague.com/api/league/{LEAGUE_ID}/details").json()
    entries = {
        e["id"]: e["player_first_name"]  # Uses first names to keep Discord table compact
        for e in league["league_entries"]
    }
    team_ids = sorted(entries.keys(), key=lambda eid: entries[eid])

    # Initialize W-D-L grid: record[a][b] = [wins, draws, losses]
    record = {
        a: {b: [0, 0, 0] for b in team_ids}
        for a in team_ids
    }

    for m in league.get("matches", []):
        if not m.get("finished"):
            continue
        e1, e2 = m["league_entry_1"], m["league_entry_2"]
        p1, p2 = m["league_entry_1_points"], m["league_entry_2_points"]

        if e1 not in entries or e2 not in entries:
            continue

        if p1 > p2:
            record[e1][e2][0] += 1
            record[e2][e1][2] += 1
        elif p2 > p1:
            record[e2][e1][0] += 1
            record[e1][e2][2] += 1
        else:
            record[e1][e2][1] += 1
            record[e2][e1][1] += 1

    # Format as compact per-manager breakdown (reads cleanly on mobile & desktop)
    fields = []
    for a in team_ids:
        lines = []
        for b in team_ids:
            if a == b:
                continue
            w, d, l = record[a][b]
            lines.append(f"vs {entries[b]:<10} `{w}-{d}-{l}`")
        fields.append({
            "name": f"**{entries[a]}**",
            "value": "\n".join(lines),
            "inline": True,
        })

    payload = {
        "username": "FPL H2H Records",
        "embeds": [
            {
                "title": f"GW{current_gw} Head-to-Head Records (W-D-L)",
                "color": 0x00FF85,
                "fields": fields,
            }
        ],
    }

    resp = requests.post(DISCORD_WEBHOOK_URL, json=payload)
    resp.raise_for_status()
    mark_done(current_gw)
    print(f"Posted GW{current_gw} H2H Matrix!")

if __name__ == "__main__":
    run_h2h_matrix()
