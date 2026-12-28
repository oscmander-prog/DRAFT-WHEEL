import math
import os
import sys
import requests

# --- CONFIGURATION ---
LEAGUE_ID = os.getenv("FPL_DRAFT_LEAGUE_ID", "55369")  # Replace with your number from league_set
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
LAST_PREDICTED_FILE = "last_predicted_gw.txt"

def normal_cdf(x):
    """Cumulative distribution function for a standard normal distribution."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))

def get_game_status():
    game = requests.get("https://draft.premierleague.com/api/game").json()
    return (
        game["current_event"],
        game.get("current_event_finished", False),
        game.get("waivers_processed", False),
    )

def should_run(current_gw, is_finished, waivers_processed):
    # Manual "Run workflow" button always runs immediately
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return True

    # Only run when the Gameweek has started (not finished) and waivers are done
    if is_finished:
        print(f"GW{current_gw} is already finished. Waiting for next GW to start.")
        return False

    if not waivers_processed:
        print(f"GW{current_gw} waivers not processed yet. Waiting.")
        return False

    if os.path.exists(LAST_PREDICTED_FILE):
        with open(LAST_PREDICTED_FILE, "r") as f:
            if f.read().strip() == str(current_gw):
                print(f"Already posted predictions for GW{current_gw}.")
                return False
    return True

def mark_done(current_gw):
    with open(LAST_PREDICTED_FILE, "w") as f:
        f.write(str(current_gw))

def predict_matchups():
    current_gw, is_finished, waivers_processed = get_game_status()
    if not should_run(current_gw, is_finished, waivers_processed):
        sys.exit(0)

    # 1. Fetch player stats (form & PPG)
    static_data = requests.get("https://draft.premierleague.com/api/bootstrap-static").json()
    player_stats = {
        p["id"]: {
            "form": float(p.get("form") or 0.0),
            "ppg": float(p.get("points_per_game") or 0.0),
        }
        for p in static_data["elements"]
    }

    # 2. Fetch league details (standings, teams, and all H2H fixtures/results)
    league = requests.get(f"https://draft.premierleague.com/api/league/{LEAGUE_ID}/details").json()
    entries = {
        e["id"]: f"{e['player_first_name']} {e['player_last_name']}"
        for e in league["league_entries"]
    }
    entry_to_team_id = {e["id"]: e["entry_id"] for e in league["league_entries"]}

    # Standings data (table rank & total points for)
    standings = {s["league_entry"]: s for s in league.get("standings", [])}
    num_teams = max(len(entries), 1)

    # Historical matches for recent form (last 4 played GWs)
    all_matches = league.get("matches", [])
    recent_scores = {eid: [] for eid in entries}
    for m in all_matches:
        if m.get("finished"):
            e1, e2 = m["league_entry_1"], m["league_entry_2"]
            recent_scores[e1].append(m["league_entry_1_points"])
            recent_scores[e2].append(m["league_entry_2_points"])

    def project_score(league_entry_id):
        team_id = entry_to_team_id.get(league_entry_id)
        if not team_id:
            return 40.0

        # A. Current squad projection (starting 11 weighted heavier than bench)
        picks_url = f"https://draft.premierleague.com/api/entry/{team_id}/event/{current_gw}"
        picks_data = requests.get(picks_url).json()
        picks = picks_data.get("picks", [])
        squad_proj = 0.0
        for p in picks:
            st = player_stats.get(p["element"], {"form": 2.0, "ppg": 2.0})
            player_expected = (st["form"] * 0.65) + (st["ppg"] * 0.35)
            # Positions 1-11 are starters; 12-15 are bench
            weight = 1.0 if p.get("position", 12) <= 11 else 0.1
            squad_proj += player_expected * weight

        # B. Season average score from standings
        st_row = standings.get(league_entry_id, {})
        played = max(len(recent_scores.get(league_entry_id, [])), 1)
        season_avg = st_row.get("points_for", 40.0 * played) / played

        # C. Recent 4-GW scoring form
        last_4 = recent_scores.get(league_entry_id, [])[-4:]
        form_avg = sum(last_4) / len(last_4) if last_4 else season_avg

        # D. Small table position adjustment (-1.5 to +1.5 pts)
        rank = st_row.get("rank", num_teams / 2)
        rank_adj = ((num_teams - rank) / num_teams - 0.5) * 3.0

        return (squad_proj * 0.60) + (season_avg * 0.25) + (form_avg * 0.15) + rank_adj

    # 3. Build minimal Discord fields for this Gameweek's fixtures
    gw_matches = [m for m in all_matches if m["event"] == current_gw]
    if not gw_matches:
        print(f"No fixtures found for GW{current_gw}.")
        sys.exit(0)

    lines = []
    # Standard deviation of FPL weekly score differences (~14 pts)
    std_diff = 14.0

    for m in gw_matches:
        e1, e2 = m["league_entry_1"], m["league_entry_2"]
        name1, name2 = entries.get(e1, "TBD"), entries.get(e2, "TBD")

        proj1 = project_score(e1)
        proj2 = project_score(e2)

        score1, score2 = round(proj1), round(proj2)

        # Win probabilities via normal distribution on point difference
        win_prob1 = normal_cdf((proj1 - proj2) / std_diff)
        win_prob2 = 1.0 - win_prob1

        # Convert to decimal odds (clamped to avoid absurd values)
        odds1 = max(1.01, round(1.0 / max(win_prob1, 0.01), 2))
        odds2 = max(1.01, round(1.0 / max(win_prob2, 0.01), 2))

        lines.append(
            f"**{name1}** {score1} - {score2} **{name2}**\n"
            f"`{odds1:.2f}`  |  `{odds2:.2f}`"
        )

    payload = {
        "username": "FPL H2H Predictor",
        "embeds": [
            {
                "title": f"GW{current_gw} Predictions",
                "description": "\n\n".join(lines),
                "color": 0x00FF85,
            }
        ],
    }

    resp = requests.post(DISCORD_WEBHOOK_URL, json=payload)
    resp.raise_for_status()
    mark_done(current_gw)
    print(f"Posted GW{current_gw} H2H predictions!")

if __name__ == "__main__":
    predict_matchups()
