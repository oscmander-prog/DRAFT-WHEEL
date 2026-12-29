import os
import sys
import requests

LEAGUE_ID = os.getenv("FPL_DRAFT_LEAGUE_ID", "55369")
BOOKIE_API_URL = os.getenv("BOOKIE_API_URL")  # Add your Apps Script /exec URL as a GitHub Secret
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")

def settle():
    if not BOOKIE_API_URL:
        print("BOOKIE_API_URL not set. Exiting.")
        sys.exit(0)

    # 1. Fetch pending bets from Google Sheet
    sheet_data = requests.get(BOOKIE_API_URL).json()
    pending = [b for b in sheet_data.get("bets", []) if b.get("status") == "PENDING"]
    if not pending:
        print("No pending bets to settle.")
        return

    # 2. Fetch league scores
    league = requests.get(f"https://draft.premierleague.com/api/league/{LEAGUE_ID}/details").json()
    entries = {e["id"]: e["player_first_name"] for e in league["league_entries"]}

    # Build lookup: gw -> { name: points, winners: set, top: set, low: set }
    gw_results = {}
    for m in league.get("matches", []):
        if not m.get("finished"):
            continue
        gw = m["event"]
        e1, e2 = m["league_entry_1"], m["league_entry_2"]
        p1, p2 = m["league_entry_1_points"], m["league_entry_2_points"]
        n1, n2 = entries.get(e1), entries.get(e2)

        info = gw_results.setdefault(gw, {"scores": {}, "winners": set()})
        info["scores"][n1] = p1
        info["scores"][n2] = p2
        if p1 > p2:
            info["winners"].add(n1)
        elif p2 > p1:
            info["winners"].add(n2)

    for gw, info in gw_results.items():
        if not info["scores"]:
            continue
        mx, mn = max(info["scores"].values()), min(info["scores"].values())
        info["top"] = {n for n, sc in info["scores"].items() if sc == mx}
        info["low"] = {n for n, sc in info["scores"].items() if sc == mn}

    # 3. Grade each pending bet
    results_to_save = {}
    lines = []

    for bet in pending:
        gw = int(bet["gameweek"])
        if gw not in gw_results:
            continue  # GW not finished yet

        info = gw_results[gw]
        all_won = True
        for leg in bet.get("legs", []):
            lid = leg.get("id", "")
            label = leg.get("label", "")
        rule = leg.get("rule")
            if rule:
                kind = rule.get("kind")
                mgr = rule.get("manager")
                if kind == "win":
                    won = mgr in info["winners"]
                elif kind == "over":
                    won = info["scores"].get(mgr, -1) > float(rule["line"])
                elif kind == "under":
                    won = info["scores"].get(mgr, 999) < float(rule["line"])
                elif kind == "lose_by":
                    opp = rule.get("opponent")
                    won = (info["scores"].get(opp, 0) - info["scores"].get(mgr, 0)) > float(rule["margin"])
                else:
                    won = False
            elif lid.startswith("top_"):
            if lid.startswith("top_"):
                name = lid.replace("top_", "")
                won = name in info["top"]
            elif lid.startswith("low_"):
                name = lid.replace("low_", "")
                won = name in info["low"]
            elif "to win" in label:
                name = label.split(" to win")[0]
                won = name in info["winners"]
            elif " Over " in label:
                name, line_str = label.split(" Over ")
                won = info["scores"].get(name, -1) > float(line_str)
            elif " Under " in label:
                name, line_str = label.split(" Under ")
                won = info["scores"].get(name, 999) < float(line_str)
            else:
                won = False

            if not won:
                all_won = False
                break

        stake = float(bet["stake"])
        payout = round(float(bet["potential_return"]), 2) if all_won else 0.0
        status = "WON" if all_won else "LOST"
        results_to_save[bet["id"]] = {"status": status, "payout": payout}

        emoji = "✅" if all_won else "❌"
        legs_summary = " • ".join(leg.get("label", "Unknown") for leg in bet.get("legs", []))
        lines.append(
            f"{emoji} **{bet['manager']}** — £{stake:.2f} @ {float(bet['odds']):.2f} → **£{payout:.2f}** ({status})\n"
            f"   *{legs_summary}*"
        )

    if not results_to_save:
        print("No pending bets belong to a finished GW yet.")
        return

    # 4. Save results back to Google Sheet
    requests.post(BOOKIE_API_URL, json={"action": "settle", "results": results_to_save})

    # 5. Fetch updated pot and post to Discord
    updated_pot = requests.get(BOOKIE_API_URL).json().get("current_pot", 0)
    payload = {
        "username": "FPL Draft Bookie",
        "embeds": [{
            "title": "Bet Settlement Summary",
            "description": "\n".join(lines) + f"\n\n**Live Bookie Pot:** £{float(updated_pot):.2f}",
            "color": 0x00FF85,
        }],
    }
    requests.post(DISCORD_WEBHOOK_URL, json=payload).raise_for_status()
    print(f"Settled {len(results_to_save)} bets and posted to Discord!")

if __name__ == "__main__":
    settle()
