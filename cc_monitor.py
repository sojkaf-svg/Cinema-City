#!/usr/bin/env python3
"""
Sleduje, kdy Cinema City CZ zveřejní program pro programový týden začínající TARGET_DATE.

Nastaveno na týden čt 24. 12. 2026 – st 30. 12. 2026.

Detekce je RELATIVNÍ: při prvním běhu se uloží výchozí počet představení v každém kině
(baseline – obsahuje už vypsané předprodeje). Program je „venku“, když aspoň polovina kin
má o MIN_NEW a víc představení navíc. Absolutní práh by tu selhal: na 24.–25. 12. mohou
být kvůli předprodeji velkých premiér vypsaná představení už dopředu a Štědrý den
může mít zkrácený provoz.

=> Skript MUSÍ poprvé běžet dřív, než program vyjde (ideálně hned teď).

Sleduje se čtvrtek + pátek (24. a 25. 12.), bere se vyšší počet z obou dnů.

Pouze standardní knihovna, Python 3.9+.
Proměnné prostředí (volitelné):
  TARGET_DATE   – čtvrtek, kterým týden začíná (výchozí 2026-12-24; prázdné = nejbližší čtvrtek)
  CHECK_OFFSETS – které dny od TARGET_DATE kontrolovat (výchozí "0,1" = čt + pá)
  MIN_NEW       – kolik představení navíc oproti baseline znamená zveřejnění (výchozí 10)
  NTFY_TOPIC    – téma na ntfy.sh pro push notifikaci
  LOG_FILE, STATE_FILE – cesty k souborům
"""
import csv
import datetime as dt
import json
import os
import sys
import urllib.request

API = "https://www.cinemacity.cz/cz/data-api-service/v1/quickbook/10101"
TARGET_DATE = os.getenv("TARGET_DATE", "2026-12-24")
CHECK_OFFSETS = [int(x) for x in os.getenv("CHECK_OFFSETS", "0,1").split(",")]
MIN_NEW = int(os.getenv("MIN_NEW", "10"))
LOG_FILE = os.getenv("LOG_FILE", "cc_log.csv")
STATE_FILE = os.getenv("STATE_FILE", "cc_state.json")
NTFY_TOPIC = os.getenv("NTFY_TOPIC")


def now_prague():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("Europe/Prague"))
    except Exception:  # např. Windows bez balíčku tzdata -> lokální čas systému
        return dt.datetime.now().astimezone()


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (cc-program-monitor)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def body(data):
    return data.get("body", data) if isinstance(data, dict) else data


def next_thursday(today):
    days = (3 - today.weekday()) % 7 or 7
    return today + dt.timedelta(days=days)


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def notify(text):
    if not NTFY_TOPIC:
        return
    try:
        req = urllib.request.Request(f"https://ntfy.sh/{NTFY_TOPIC}", data=text.encode("utf-8"))
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        print("Notifikace selhala:", e)


def main():
    now = now_prague()
    target = dt.date.fromisoformat(TARGET_DATE) if TARGET_DATE else next_thursday(now.date())
    if now.date() >= target:
        print(f"Cílový den {target} už nastal, není co sledovat.")
        return
    days = [(target + dt.timedelta(days=o)).isoformat() for o in CHECK_OFFSETS]
    key = target.isoformat()

    until = (now.date() + dt.timedelta(days=365)).isoformat()
    cinemas = body(get_json(f"{API}/cinemas/with-event/until/{until}?attr=&lang=cs_CZ"))
    if isinstance(cinemas, dict):
        cinemas = cinemas.get("cinemas", [])

    # počet představení v kině = maximum přes sledované dny
    counts = {}
    for c in cinemas:
        best = -1
        for d in days:
            url = f"{API}/film-events/in-cinema/{c['id']}/at-date/{d}?attr=&lang=cs_CZ"
            try:
                best = max(best, len(body(get_json(url)).get("events", [])))
            except Exception as e:
                print(f"Chyba u kina {c['id']} ({d}): {e}")
        counts[str(c["id"])] = best

    state = load_state()
    week = state.setdefault(key, {})
    ts = now.isoformat(timespec="minutes")

    if "baseline" not in week:
        week["baseline"] = {k: v for k, v in counts.items() if v >= 0}
        week["baseline_at"] = ts
        print("Uložena baseline:", week["baseline"])

    base = week["baseline"]
    for k, v in counts.items():  # kino, které při prvním běhu selhalo, doplnit
        if k not in base and v >= 0:
            base[k] = v

    valid = {k: v for k, v in counts.items() if v >= 0}
    jumped = sum(1 for k, v in valid.items() if v - base.get(k, v) >= MIN_NEW)
    is_out = bool(valid) and jumped >= len(valid) / 2
    total = sum(valid.values())

    new_file = not os.path.exists(LOG_FILE)
    with open(LOG_FILE, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["checked_at", "target_week", "total_events", "baseline_total",
                        "cinemas_jumped", "cinemas_ok", "program_out"])
        w.writerow([ts, key, total, sum(base.values()), jumped, len(valid), int(is_out)])

    if not is_out:
        week["last_negative"] = ts
    elif "first_seen" not in week:
        week["first_seen"] = ts
        window = f"mezi {week.get('last_negative', '?')} a {ts}"
        week["published_window"] = window
        if "last_negative" not in week:
            window += " (POZOR: skok už při prvním běhu nelze odlišit – baseline mohla zahrnovat program)"
        notify(f"Cinema City: program od {key} je venku ({window}).")
    save_state(state)

    print(f"{ts} | týden {key} ({', '.join(days)}) | představení {total} "
          f"(baseline {sum(base.values())}) | kina se skokem {jumped}/{len(valid)} | venku: {is_out}")


if __name__ == "__main__":
    sys.exit(main())
