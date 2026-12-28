import os
import sys
import requests

# --- CONFIGURATION ---
LEAGUE_ID = os.getenv("FPL_DRAFT_LEAGUE_ID", "55369")  # Replace with your league ID
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
LAST_LUCK_FILE = "last_luck_gw.txt"

def get_current_gw():
    game = requests.get("https://draft.premierleague.com/api/game").json()
    return game["current_event"], game.get("current_event_finished", False)

def should_run(current_gw, is_finished):
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return True

    if not is_finished:
        print(f"GW{current_gw} not finished yet. Skipping.")
        return False

    if os.path.exists(LAST_LUCK_FILE):
        with open(LAST_LUCK_FILE, "r") as f:
            if f.read().strip() == str(current_gw):
                print(f"Already posted Luck Table for GW{current_gw}. Skipping.")
                return False
    return True

def mark_done(current_gw):
    with open(LAST_LUCK_FILE, "w") as f:
        f.write(str(current_gw))

def run_luck_table():
    current_gw, is_finished = get_current_gw()
    if not should_run(current_gw, is_finished):
        sys.exit(0)

    league = requests.get(f"https://draft.premierleague.com/api/league/{LEAGUE_ID}/details").json()
    entries = {
        e["id"]: f"{e['player_first_name']} {e['player_last_name']}"
        for e in league["league_entries"]
    }
    team_ids = list(entries.keys())
    num_opponents = max(len(team_ids) - 1, 1)

    # Actual standings points
    standings = {s["league_entry"]: s for s in league.get("standings", [])}
    actual_pts = {eid: standings.get(eid, {}).get("total", 0) for eid in team_ids}

    # Organize finished matches by Gameweek
    gw_scores = {}
    opp_scores = {eid: [] for eid in team_ids}

    for m in league.get("matches", []):
        if not m.get("finished"):
            continue
        gw = m["event"]
        e1, e2 = m["league_entry_1"], m["league_entry_2"]
        p1, p2 = m["league_entry_1_points"], m["league_entry_2_points"]

        if e1 not in entries or e2 not in entries:
            continue

        gw_scores.setdefault(gw, {})[e1] = p1
        gw_scores.setdefault(gw, {})[e2] = p2

        opp_scores[e1].append(p2)
        opp_scores[e2].append(p1)

    if not gw_scores:
        print("No finished Gameweeks found.")
        sys.exit(0)

    # Calculate All-Play Expected Points (xPts)
    expected_pts = {eid: 0.0 for eid in team_ids}
    all_play_wins = {eid: 0 for eid in team_ids}
    all_play_draws = {eid: 0 for eid in team_ids}
    all_play_losses = {eid: 0 for eid in team_ids}

    for gw, scores in gw_scores.items():
        for eid, my_score in scores.items():
            week_xpts = 0.0
            opps_this_week = 0
            for oid, opp_score in scores.items():
                if oid == eid:
                    continue
                opps_this_week += 1
                if my_score > opp_score:
                    week_xpts += 3.0
                    all_play_wins[eid] += 1
                elif my_score == opp_score:
                    week_xpts += 1.0
                    all_play_draws[eid] += 1
                else:
                    all_play_losses[eid] += 1
            if opps_this_week > 0:
                expected_pts[eid] += week_xpts / opps_this_week

    # Sort by Luck (Actual - Expected), descending (Luckiest at top, Most Robbed at bottom)
    display_order = sorted(
        team_ids,
        key=lambda eid: (actual_pts[eid] - expected_pts[eid]),
        reverse=True,
    )

    lines = [
        "```",
        f"{'Manager':<14} {'Pts':>3} {'xPts':>5} {'Luck':>6} {'Opp':>5}",
        "-" * 37,
    ]
    for eid in display_order:
        name = entries[eid][:13]
        pts = actual_pts[eid]
        xpts = expected_pts[eid]
        luck = pts - xpts
        avg_opp = sum(opp_scores[eid]) / len(opp_scores[eid]) if opp_scores[eid] else 0.0
        lines.append(f"{name:<14} {pts:>3} {xpts:5.1f} {luck:+6.1f} {avg_opp:5.1f}")
    lines.append("```")

    luckiest = entries[display_order[0]]
    robbed = entries[display_order[-1]]
    hardest_eid = max(team_ids, key=lambda eid: sum(opp_scores[eid]) / len(opp_scores[eid]) if opp_scores[eid] else 0)
    hardest = entries[hardest_eid]

    payload = {
        "username": "FPL Luck Tracker",
        "embeds": [
            {
                "title": f"GW{current_gw} Fixture Luck & Difficulty",
                "description": "\n".join(lines),
                "color": 0x37003C,
                "footer": {
                    "text": f"Luckiest: {luckiest} | Most Robbed: {robbed} | Hardest Opp: {hardest}"
                },
            }
        ],
    }

    resp = requests.post(DISCORD_WEBHOOK_URL, json=payload)
    resp.raise_for_status()
    mark_done(current_gw)
    print(f"Posted GW{current_gw} Luck Table!")

if __name__ == "__main__":
    run_luck_table()
