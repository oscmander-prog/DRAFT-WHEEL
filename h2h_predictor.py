import math
import json
import os
import random
import sys
import requests

# --- CONFIGURATION ---
LEAGUE_ID = os.getenv("FPL_DRAFT_LEAGUE_ID", "55369")
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
LAST_PREDICTED_FILE = "last_predicted_gw.txt"

FDR_MULTIPLIERS = {
    1: 1.20,
    2: 1.12,
    3: 1.00,
    4: 0.90,
    5: 0.80,
}

def normal_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))

def to_odds(prob):
    return max(1.01, round(1.0 / max(prob, 0.01), 2))

def get_game_status():
    game = requests.get("https://draft.premierleague.com/api/game").json()
    return (
        game["current_event"],
        game.get("current_event_finished", False),
        game.get("waivers_processed", False),
    )

def should_run(current_gw, is_finished, waivers_processed):
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return True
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

def get_fixture_multipliers(current_gw):
    try:
        fixtures = requests.get(
            f"https://fantasy.premierleague.com/api/fixtures/?event={current_gw}"
        ).json()
    except Exception:
        return {}
    if not isinstance(fixtures, list):
        return {}
    multipliers = {}
    for fx in fixtures:
        team_h, team_a = fx.get("team_h"), fx.get("team_a")
        h_diff, a_diff = fx.get("team_h_difficulty", 3), fx.get("team_a_difficulty", 3)
        if team_h is not None:
            multipliers[team_h] = multipliers.get(team_h, 0.0) + FDR_MULTIPLIERS.get(h_diff, 1.0)
        if team_a is not None:
            multipliers[team_a] = multipliers.get(team_a, 0.0) + FDR_MULTIPLIERS.get(a_diff, 1.0)
    return multipliers

def get_availability_factor(player):
    status = player.get("status", "a")
    chance = player.get("chance_of_playing_this_round")
    if chance is None:
        chance = player.get("chance_of_playing_next_round")
    if status in ("i", "s", "u", "n"):
        return float(chance) / 100.0 if chance is not None else 0.0
    if chance is not None:
        return float(chance) / 100.0
    return 1.0

def calculate_player_base_score(p):
    form = float(p.get("form") or 0.0)
    ppg = float(p.get("points_per_game") or 0.0)
    minutes = float(p.get("minutes") or 0.0)
    element_type = p.get("element_type", 3)
    nineties = max(minutes / 90.0, 1.0)
    ict_per_90 = float(p.get("ict_index") or 0.0) / nineties
    ict_scaled = min(ict_per_90 * 0.55, 8.0)

    if element_type in (1, 2):
        xgc_per_90 = float(p.get("expected_goals_conceded") or 1.4) / nineties
        cs_bonus = max(0.0, 2.2 - xgc_per_90) * 1.6
        xgi_per_90 = float(p.get("expected_goal_involvements") or 0.0) / nineties
        underlying = min(cs_bonus + (xgi_per_90 * 4.0), 8.0)
    else:
        xgi_per_90 = float(p.get("expected_goal_involvements") or 0.0) / nineties
        goal_mult = 5.0 if element_type == 3 else 4.0
        underlying = min(xgi_per_90 * goal_mult, 9.0)

    return (form * 0.45) + (ppg * 0.25) + (ict_scaled * 0.20) + (underlying * 0.10)

def predict_matchups():
    current_gw, is_finished, waivers_processed = get_game_status()
    if not should_run(current_gw, is_finished, waivers_processed):
        sys.exit(0)

    static_data = requests.get("https://draft.premierleague.com/api/bootstrap-static").json()

    # Find the exact deadline timestamp for current_gw
    gw_deadline = None
    events_obj = static_data.get("events", {})
    events_list = events_obj.get("data", []) if isinstance(events_obj, dict) else events_obj
    for ev in events_list:
        if ev.get("id") == current_gw:
            gw_deadline = ev.get("deadline_time")  # e.g. "2026-12-26T11:00:00Z"
            break

    player_stats = {
        p["id"]: {
            "base_expected": calculate_player_base_score(p),
            "team": p.get("team"),
            "availability": get_availability_factor(p),
        }
        for p in static_data["elements"]
    }

    fx_mults = get_fixture_multipliers(current_gw)
    league = requests.get(f"https://draft.premierleague.com/api/league/{LEAGUE_ID}/details").json()
    entries = {
        e["id"]: e["player_first_name"]
        for e in league["league_entries"]
    }
    entry_to_team_id = {e["id"]: e["entry_id"] for e in league["league_entries"]}
    standings = {s["league_entry"]: s for s in league.get("standings", [])}
    num_teams = max(len(entries), 1)

    all_matches = league.get("matches", [])
    recent_scores = {eid: [] for eid in entries}
    score_diffs = []

    for m in all_matches:
        if m.get("finished"):
            e1, e2 = m["league_entry_1"], m["league_entry_2"]
            p1, p2 = m["league_entry_1_points"], m["league_entry_2_points"]
            if e1 in recent_scores and e2 in recent_scores:
                recent_scores[e1].append(p1)
                recent_scores[e2].append(p2)
                score_diffs.append(p1 - p2)

    if len(score_diffs) >= 5:
        mean_diff = sum(score_diffs) / len(score_diffs)
        var_diff = sum((d - mean_diff) ** 2 for d in score_diffs) / len(score_diffs)
        std_diff = max(8.0, math.sqrt(var_diff))
    else:
        std_diff = 14.0

    team_std = std_diff / math.sqrt(2.0)

    def project_score(league_entry_id):
        team_id = entry_to_team_id.get(league_entry_id)
        if not team_id:
            return 40.0

        picks_url = f"https://draft.premierleague.com/api/entry/{team_id}/event/{current_gw}"
        picks_data = requests.get(picks_url).json()
        picks = sorted(picks_data.get("picks", []), key=lambda x: x.get("position", 15))

        starters_proj = []
        bench_proj = []
        missing_starter_prob = 0.0

        for p in picks:
            st = player_stats.get(
                p["element"],
                {"base_expected": 2.5, "team": None, "availability": 1.0},
            )
            fx_factor = fx_mults.get(st["team"], 0.0) if (fx_mults and st["team"] is not None) else 1.0
            avail = st["availability"]
            player_expected = st["base_expected"] * fx_factor * avail

            if p.get("position", 12) <= 11:
                starters_proj.append(player_expected)
                missing_starter_prob += 1.0 if fx_factor == 0.0 else (1.0 - avail)
            else:
                bench_proj.append(player_expected)

        squad_proj = sum(starters_proj)
        sub_budget = missing_starter_prob
        for b_exp in bench_proj:
            if sub_budget <= 0:
                break
            use = min(1.0, sub_budget)
            squad_proj += b_exp * use
            sub_budget -= use

        st_row = standings.get(league_entry_id, {})
        played = max(len(recent_scores.get(league_entry_id, [])), 1)
        season_avg = st_row.get("points_for", 40.0 * played) / played
        last_4 = recent_scores.get(league_entry_id, [])[-4:]
        form_avg = sum(last_4) / len(last_4) if last_4 else season_avg
        rank = st_row.get("rank", num_teams / 2)
        rank_adj = ((num_teams - rank) / num_teams - 0.5) * 1.5

        return (squad_proj * 0.80) + (season_avg * 0.10) + (form_avg * 0.10) + rank_adj

    def get_ou_line(proj):
        return round(proj) + 0.5 if proj >= round(proj) else round(proj) - 0.5

    gw_matches = [m for m in all_matches if m["event"] == current_gw]
    if not gw_matches:
        print(f"No fixtures found for GW{current_gw}.")
        sys.exit(0)

    proj_map = {eid: project_score(eid) for eid in entries}
    lines = []

    for m in gw_matches:
        e1, e2 = m["league_entry_1"], m["league_entry_2"]
        name1, name2 = entries.get(e1, "TBD"), entries.get(e2, "TBD")
        proj1, proj2 = proj_map[e1], proj_map[e2]
        score1, score2 = round(proj1), round(proj2)

        # 1. Match odds
        win_prob1 = normal_cdf((proj1 - proj2) / std_diff)
        odds1, odds2 = to_odds(win_prob1), to_odds(1.0 - win_prob1)

        # 2. Individual Over / Under lines (nearest .5)
        ou1 = get_ou_line(proj1)
        u_prob1 = normal_cdf((ou1 - proj1) / team_std)
        o_odds1, u_odds1 = to_odds(1.0 - u_prob1), to_odds(u_prob1)

        ou2 = get_ou_line(proj2)
        u_prob2 = normal_cdf((ou2 - proj2) / team_std)
        o_odds2, u_odds2 = to_odds(1.0 - u_prob2), to_odds(u_prob2)

        lines.append(
            f"**{name1}** {score1} - {score2} **{name2}**\n"
            f"Match odds: `{odds1:.2f}` | `{odds2:.2f}`\n"
            f"{name1} O/U {ou1:.1f}: `{o_odds1:.2f}` | `{u_odds1:.2f}`\n"
            f"{name2} O/U {ou2:.1f}: `{o_odds2:.2f}` | `{u_odds2:.2f}`"
        )

    # 3. Top & Lowest Scorer of the Week Odds (5,000 sims with realistic variance)
    top_counts = {eid: 0 for eid in entries}
    low_counts = {eid: 0 for eid in entries}
    sims = 5000
    sim_std = max(team_std * 1.25, 11.5)  # Wider weekly spread keeps underdog odds realistic

    for _ in range(sims):
        sim_scores = {eid: random.gauss(proj_map[eid], sim_std) for eid in entries}
        best_eid = max(sim_scores, key=sim_scores.get)
        worst_eid = min(sim_scores, key=sim_scores.get)
        top_counts[best_eid] += 1
        low_counts[worst_eid] += 1

    # Blend 85% simulated probability + 15% uniform floor so longshots stay sensible
    uniform_prob = 1.0 / max(len(entries), 1)
    top_probs = {eid: (top_counts[eid] / sims) * 0.85 + (uniform_prob * 0.15) for eid in entries}
    low_probs = {eid: (low_counts[eid] / sims) * 0.85 + (uniform_prob * 0.15) for eid in entries}

    top_order = sorted(entries.keys(), key=lambda eid: top_probs[eid], reverse=True)
    top_lines = [f"{entries[eid]} `{to_odds(top_probs[eid]):.2f}`" for eid in top_order]

    low_order = sorted(entries.keys(), key=lambda eid: low_probs[eid], reverse=True)
    low_lines = [f"{entries[eid]} `{to_odds(low_probs[eid]):.2f}`" for eid in low_order]

    payload = {
        "username": "FPL H2H Predictor",
        "embeds": [
            {
                "title": f"GW{current_gw} Odds Board",
                "description": "\n\n".join(lines),
                "color": 0x00FF85,
                "fields": [
                    {
                        "name": "Top Scorer of GW",
                        "value": "  •  ".join(top_lines),
                        "inline": False,
                    },
                    {
                        "name": "Lowest Scorer of GW",
                        "value": "  •  ".join(low_lines),
                        "inline": False,
                    },
                ],
            }
        ],
    }
    export_data = {
        "gameweek": current_gw,
        "deadline_time": gw_deadline,
        "house_edge": 0.05,
        "max_weekly_stake": 5.0,
        "managers": list(entries.values()),
        "fixtures": [],
        "top_scorer": [
            {"name": entries[eid], "fair_odds": to_odds(top_probs[eid])}
            for eid in top_order
        ],
        "lowest_scorer": [
            {"name": entries[eid], "fair_odds": to_odds(low_probs[eid])}
            for eid in low_order
        ],
    }

    for m in gw_matches:
        e1, e2 = m["league_entry_1"], m["league_entry_2"]
        name1, name2 = entries.get(e1, "TBD"), entries.get(e2, "TBD")
        proj1, proj2 = proj_map[e1], proj_map[e2]

        win_prob1 = normal_cdf((proj1 - proj2) / std_diff)
        ou1, ou2 = get_ou_line(proj1), get_ou_line(proj2)
        u_prob1 = normal_cdf((ou1 - proj1) / team_std)
        u_prob2 = normal_cdf((ou2 - proj2) / team_std)

        export_data["fixtures"].append({
            "id": f"gw{current_gw}_m{m['event']}_{e1}_{e2}",
            "home": name1,
            "away": name2,
            "proj_home": round(proj1),
            "proj_away": round(proj2),
            "match_odds": {
                "home": to_odds(win_prob1),
                "away": to_odds(1.0 - win_prob1),
            },
            "ou": {
                "home": {"line": ou1, "over": to_odds(1.0 - u_prob1), "under": to_odds(u_prob1)},
                "away": {"line": ou2, "over": to_odds(1.0 - u_prob2), "under": to_odds(u_prob2)},
            },
        })
   import random
    # Seed by GW so re-running the script in the same GW gives the same special
    rng = random.Random(current_gw * 100 + 55369)

    special_mode = rng.choice(["boost", "unique"])
    weekly_special = None

    if special_mode == "boost" and export_data["fixtures"]:
        # Pick the shortest-priced Moneyline favorite (classic Superboost)
        candidates = []
        for fx in export_data["fixtures"]:
            candidates.append((fx["match_odds"]["home"], fx["home"], fx["away"], f"{fx['id']}_home"))
            candidates.append((fx["match_odds"]["away"], fx["away"], fx["home"], f"{fx['id']}_away"))
        candidates.sort(key=lambda x: x[0])
        fair_odd, fav_name, opp_name, ref_id = candidates[0]

        # Boost by +30% (e.g. 1.35 -> 1.76) so it beats the market
        boosted_odd = round(max(fair_odd + 0.20, fair_odd * 1.30), 2)

        weekly_special = {
            "id": f"special_gw{current_gw}_boost",
            "type": "SUPERBOOST",
            "title": "Weekly Superboost",
            "label": f"{fav_name} to beat {opp_name} (Boosted)",
            "btnLabel": f"{fav_name} to win",
            "market": f"GW{current_gw} Superboost",
            "old_odds": fair_odd,
            "odds": boosted_odd,
            "is_boost": True,
            # Structured metadata so settle_bets.py grades it automatically
            "rule": {"kind": "win", "manager": fav_name}
        }
    else:
        # Pick a funny unique prop
        prop_type = rng.choice(["under_low", "over_high", "margin"])

        if prop_type == "under_low":
            eid = low_order[0]
            name = entries[eid]
            proj = proj_map[eid]
            line = float(max(19.5, round(proj - 16) - 0.5))  # e.g. 21.5 or 19.5
            prob = normal_cdf((line - proj) / team_std)
            fair_odd = to_odds(max(prob, 0.02))
            weekly_special = {
                "id": f"special_gw{current_gw}_under_low",
                "type": "UNIQUE SPECIAL",
                "title": "Disasterclass Special",
                "label": f"{name} to score Under {line} pts",
                "btnLabel": f"Under {line} pts",
                "market": f"GW{current_gw} Special",
                "odds": fair_odd,
                "is_boost": False,
                "rule": {"kind": "under", "manager": name, "line": line}
            }
        elif prop_type == "over_high":
            eid = top_order[0]
            name = entries[eid]
            proj = proj_map[eid]
            line = float(max(69.5, round(proj + 20) + 0.5))  # e.g. 72.5 or 79.5
            prob = 1.0 - normal_cdf((line - proj) / team_std)
            fair_odd = to_odds(max(prob, 0.02))
            weekly_special = {
                "id": f"special_gw{current_gw}_over_high",
                "type": "UNIQUE SPECIAL",
                "title": "Haul Alert Special",
                "label": f"{name} to score Over {line} pts",
                "btnLabel": f"Over {line} pts",
                "market": f"GW{current_gw} Special",
                "odds": fair_odd,
                "is_boost": False,
                "rule": {"kind": "over", "manager": name, "line": line}
            }
        else:
            # Demolition: biggest favorite to lose/win by Z+ points
            fx_sorted = sorted(
                export_data["fixtures"],
                key=lambda fx: abs(fx["proj_home"] - fx["proj_away"]),
                reverse=True
            )
            fx = fx_sorted[0]
            if fx["proj_home"] >= fx["proj_away"]:
                fav, dog = fx["home"], fx["away"]
                diff = fx["proj_home"] - fx["proj_away"]
            else:
                fav, dog = fx["away"], fx["home"]
                diff = fx["proj_away"] - fx["proj_home"]
            margin = float(max(14.5, round(diff + 12) + 0.5))  # e.g. 22.5
            prob = 1.0 - normal_cdf((margin - diff) / std_diff)
            fair_odd = to_odds(max(prob, 0.02))
            weekly_special = {
                "id": f"special_gw{current_gw}_margin",
                "type": "UNIQUE SPECIAL",
                "title": "Demolition Special",
                "label": f"{dog} to lose by over {margin} pts",
                "btnLabel": f"Lose by >{margin}",
                "market": f"GW{current_gw} Special",
                "odds": fair_odd,
                "is_boost": False,
                "rule": {"kind": "lose_by", "manager": dog, "opponent": fav, "margin": margin}
            }

    export_data["weekly_special"] = weekly_special


    with open("gw_odds.json", "w") as f:
        json.dump(export_data, f, indent=2)
    resp = requests.post(DISCORD_WEBHOOK_URL, json=payload)
    resp.raise_for_status()
    mark_done(current_gw)
    print(f"Posted GW{current_gw} H2H odds board!")

if __name__ == "__main__":
    predict_matchups()
