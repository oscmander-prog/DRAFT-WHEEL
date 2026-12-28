import math
import os
import random
import sys
import requests

# --- CONFIGURATION ---
LEAGUE_ID = os.getenv("FPL_DRAFT_LEAGUE_ID", "12345")  # Replace with your league ID
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
LAST_MC_FILE = "last_mc_gw.txt"
NUM_SIMULATIONS = 10000

def get_current_gw():
    game = requests.get("https://draft.premierleague.com/api/game").json()
    return game["current_event"], game.get("current_event_finished", False)

def should_run(current_gw, is_finished):
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return True

    if not is_finished:
        print(f"GW{current_gw} not finished yet. Skipping.")
        return False

    if os.path.exists(LAST_MC_FILE):
        with open(LAST_MC_FILE, "r") as f:
            if f.read().strip() == str(current_gw):
                print(f"Already ran Monte Carlo for GW{current_gw}. Skipping.")
                return False
    return True

def mark_done(current_gw):
    with open(LAST_MC_FILE, "w") as f:
        f.write(str(current_gw))

def run_monte_carlo():
    current_gw, is_finished = get_current_gw()
    if not should_run(current_gw, is_finished):
        sys.exit(0)

    league = requests.get(f"https://draft.premierleague.com/api/league/{LEAGUE_ID}/details").json()
    entries = {
        e["id"]: f"{e['player_first_name']} {e['player_last_name']}"
        for e in league["league_entries"]
    }
    team_ids = list(entries.keys())

    # Current standings baseline
    standings = {s["league_entry"]: s for s in league.get("standings", [])}
    base_pts = {eid: standings.get(eid, {}).get("total", 0) for eid in team_ids}
    base_pf = {eid: standings.get(eid, {}).get("points_for", 0) for eid in team_ids}

    # Split completed vs remaining fixtures
    all_matches = league.get("matches", [])
    scores_by_team = {eid: [] for eid in team_ids}
    remaining_fixtures = []

    for m in all_matches:
        e1, e2 = m["league_entry_1"], m["league_entry_2"]
        if e1 not in entries or e2 not in entries:
            continue
        if m.get("finished"):
            scores_by_team[e1].append(m["league_entry_1_points"])
            scores_by_team[e2].append(m["league_entry_2_points"])
        else:
            remaining_fixtures.append((e1, e2))

    # Calculate each team's scoring mean & standard deviation
    all_scores = [s for lst in scores_by_team.values() for s in lst]
    league_mean = sum(all_scores) / len(all_scores) if all_scores else 42.0
    league_std = (
        math.sqrt(sum((x - league_mean) ** 2 for x in all_scores) / len(all_scores))
        if len(all_scores) > 1
        else 11.0
    )

    team_stats = {}
    for eid in team_ids:
        sc = scores_by_team[eid]
        if len(sc) >= 3:
            mean = sum(sc) / len(sc)
            var = sum((x - mean) ** 2 for x in sc) / len(sc)
            # Blend slightly with league std to avoid wild overfitting early on
            std = (math.sqrt(var) * 0.7) + (league_std * 0.3)
        elif sc:
            mean = (sum(sc) / len(sc)) * 0.7 + league_mean * 0.3
            std = league_std
        else:
            mean, std = league_mean, league_std
        team_stats[eid] = (mean, max(std, 6.0))

    # Track simulation outcomes
    first_place = {eid: 0 for eid in team_ids}
    top_3 = {eid: 0 for eid in team_ids}
    last_place = {eid: 0 for eid in team_ids}
    sum_final_pts = {eid: 0 for eid in team_ids}

    for _ in range(NUM_SIMULATIONS):
        sim_pts = base_pts.copy()
        sim_pf = base_pf.copy()

        for e1, e2 in remaining_fixtures:
            m1, s1 = team_stats[e1]
            m2, s2 = team_stats[e2]
            # Round simulated gameweek scores like real FPL points
            sc1 = max(0, round(random.gauss(m1, s1)))
            sc2 = max(0, round(random.gauss(m2, s2)))

            sim_pf[e1] += sc1
            sim_pf[e2] += sc2

            if sc1 > sc2:
                sim_pts[e1] += 3
            elif sc2 > sc1:
                sim_pts[e2] += 3
            else:
                sim_pts[e1] += 1
                sim_pts[e2] += 1

        # Sort by League Points, then Total Points For (official FPL Draft tiebreaker)
        ranked = sorted(team_ids, key=lambda eid: (sim_pts[eid], sim_pf[eid]), reverse=True)

        first_place[ranked[0]] += 1
        last_place[ranked[-1]] += 1
        for eid in ranked[:3]:
            top_3[eid] += 1
        for eid in team_ids:
            sum_final_pts[eid] += sim_pts[eid]

    # Sort output by Title %, then projected points
    display_order = sorted(
        team_ids,
        key=lambda eid: (first_place[eid], sum_final_pts[eid]),
        reverse=True,
    )

    lines = ["```", f"{'Manager':<16} {'Title':>6} {'Top3':>6} {'Last':>6} {'xPts':>5}"]
    lines.append("-" * 43)
    for eid in display_order:
        name = entries[eid][:15]
        t_pct = (first_place[eid] / NUM_SIMULATIONS) * 100
        t3_pct = (top_3[eid] / NUM_SIMULATIONS) * 100
        l_pct = (last_place[eid] / NUM_SIMULATIONS) * 100
        xpts = sum_final_pts[eid] / NUM_SIMULATIONS
        lines.append(f"{name:<16} {t_pct:5.1f}% {t3_pct:5.1f}% {l_pct:5.1f}% {xpts:5.1f}")
    lines.append("```")

    payload = {
        "username": "FPL Monte Carlo",
        "embeds": [
            {
                "title": f"GW{current_gw} Season Odds ({NUM_SIMULATIONS:,} sims)",
                "description": "\n".join(lines),
                "color": 0x04F5FF,  # Premier League cyan
                "footer": {"text": f"{len(remaining_fixtures)} fixtures remaining"},
            }
        ],
    }

    resp = requests.post(DISCORD_WEBHOOK_URL, json=payload)
    resp.raise_for_status()
    mark_done(current_gw)
    print(f"Posted GW{current_gw} Monte Carlo odds!")

if __name__ == "__main__":
    run_monte_carlo()
