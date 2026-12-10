#!/usr/bin/env python3
"""Va chercher les stats LNH de la saison en cours et ecrit stats.json."""
import datetime, json, os, re, urllib.request
from concurrent.futures import ThreadPoolExecutor

API = ("https://api.nhle.com/stats/rest/en/{}/summary?start={}&limit=100"
       "&sort=%5B%7B%22property%22:%22playerId%22,%22direction%22:%22ASC%22%7D%5D"
       "&cayenneExp=seasonId={}%20and%20gameTypeId=2")
API_EQ = "https://api.nhle.com/stats/rest/en/team/summary?limit=100&cayenneExp=seasonId={}%20and%20gameTypeId=2"

def saison():
    d = datetime.date.today()
    debut = d.year if d.month >= 9 else d.year - 1
    return "{}{}".format(debut, debut + 1)

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "pool-hockey/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))

def tous(kind, s):
    out, start = [], 0
    while True:
        rep = get(API.format(kind, start, s))
        out += rep["data"]
        start += len(rep["data"])
        if not rep["data"] or start >= rep.get("total", 0):
            return out

s = saison()
sk, go, te = tous("skater", s), tous("goalie", s), get(API_EQ.format(s))["data"]
if not sk or not te:
    raise SystemExit("Reponse LNH vide, stats.json garde tel quel")
snap = {
    "fetched_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    "season": s,
    "skaters": {str(p["playerId"]): [p["gamesPlayed"], p["goals"], p["assists"]] for p in sk},
    "goalies": {str(p["playerId"]): [p["gamesPlayed"], p["wins"], p["losses"], p["otLosses"] or 0,
                                      p["shutouts"], p["goals"], p["assists"]] for p in go},
    "teams": {str(t["teamId"]): [t["gamesPlayed"], t["wins"], t["losses"], t["otLosses"] or 0, t["points"]] for t in te},
}
ici = os.path.dirname(os.path.abspath(__file__))

# Absences : dernier match de chaque joueur du pool et matchs joues par son equipe depuis.
def absences():
    html = open(os.path.join(ici, "index.html"), encoding="utf-8").read()
    pool = json.loads(re.search(r"window\.POOL = (.*?);\s*/\*FIN_DONNEES", html, re.S).group(1))
    ids = [p["id"] for p in pool["roster"] if p["cat"] in ("F", "D", "G")]
    ids += [e["entre"]["id"] for e in snap.get("echanges", [])]
    web = "https://api-web.nhle.com/v1/"
    with ThreadPoolExecutor(8) as ex:
        fiches = dict(zip(ids, ex.map(lambda i: get(web + "player/{}/landing".format(i)), ids)))
    equipes = {f.get("currentTeamAbbrev") for f in fiches.values() if f.get("currentTeamAbbrev")}
    with ThreadPoolExecutor(8) as ex:
        cal = dict(zip(equipes, ex.map(lambda t: get(web + "club-schedule-season/{}/{}".format(t, s))["games"], equipes)))
    fini = {t: sorted(g["gameDate"] for g in gs if g.get("gameType") == 2 and g.get("gameState") in ("FINAL", "OFF"))
            for t, gs in cal.items()}
    # Les matchs d'aujourd'hui (heure de l'Est) ne comptent pas encore : les fiches des joueurs
    # sont mises a jour plus lentement que le calendrier.
    hier = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=5)).date().isoformat()
    fini = {t: [d for d in ds if d < hier] for t, ds in fini.items()}
    out = {}
    for i, f in fiches.items():
        t = f.get("currentTeamAbbrev")
        if t not in fini:
            continue
        joues = sorted(g["gameDate"] for g in f.get("last5Games", []) if g.get("gameTypeId", 2) == 2)
        dernier = joues[-1] if joues else None
        manques = sum(1 for d in fini[t] if dernier is None or d > dernier)
        out[str(i)] = [dernier, manques, t]
    return out

# Echanges : stats de chaque joueur echange arretees a la veille de la date de l'echange.
# Le joueur qui sort garde ces points; celui qui entre part de zero a cette date.
def bases():
    chemin_e = os.path.join(ici, "echanges.json")
    if not os.path.exists(chemin_e):
        return [], {}
    echanges = json.load(open(chemin_e, encoding="utf-8"))
    chemin_b = os.path.join(ici, "bases.json")
    cache = json.load(open(chemin_b, encoding="utf-8")) if os.path.exists(chemin_b) else {}
    for e in echanges:
        veille = (datetime.date.fromisoformat(e["date"]) - datetime.timedelta(days=1)).isoformat()
        genre = "goalie" if e["cat"] == "G" else "skater"
        for pid in (e["sort"]["id"], e["entre"]["id"]):
            cle = "{}@{}".format(pid, e["date"])
            if cle in cache:
                continue
            url = ("https://api.nhle.com/stats/rest/en/{}/summary?limit=5&cayenneExp=seasonId={}%20and%20gameTypeId=2"
                   "%20and%20gameDate%3C%3D%22{}%22%20and%20playerId={}").format(genre, s, veille, pid)
            d = get(url)["data"]
            if genre == "skater":
                cache[cle] = [d[0]["gamesPlayed"], d[0]["goals"], d[0]["assists"]] if d else [0, 0, 0]
            else:
                p = d[0] if d else {}
                cache[cle] = [p.get("gamesPlayed", 0), p.get("wins", 0), p.get("losses", 0), p.get("otLosses") or 0,
                              p.get("shutouts", 0), p.get("goals", 0), p.get("assists", 0)]
    with open(chemin_b, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=1, sort_keys=True)
    return echanges, cache

snap["echanges"], snap["bases"] = bases()

# Historique : total cumulatif de chaque pooler, jour par jour depuis le debut de la saison,
# a partir des feuilles de match de chaque joueur et des resultats de chaque equipe.
# Composantes cumulees : [buts, passes, victoires, def. prol., blanchissages, buts G, passes G, pts equipe]
def historique():
    html = open(os.path.join(ici, "index.html"), encoding="utf-8").read()
    roster = json.loads(re.search(r"window\.POOL = (.*?);\s*/\*FIN_DONNEES", html, re.S).group(1))["roster"]
    echanges = snap.get("echanges", [])
    # periode de validite de chaque joueur dans chaque pooler : [debut, fin[
    lignes = [dict(p, debut="0000", fin="9999") for p in roster]
    for e in echanges:
        for l in lignes:
            if l["pooler"] == e["pooler"] and l["id"] == e["sort"]["id"] and l["fin"] == "9999":
                l["fin"] = e["date"]
        lignes.append({"pooler": e["pooler"], "cat": e["cat"], "id": e["entre"]["id"], "debut": e["date"], "fin": "9999"})
    web = "https://api-web.nhle.com/v1/"
    joueurs = sorted({l["id"] for l in lignes if l["cat"] != "T"})
    with ThreadPoolExecutor(8) as ex:
        logs = dict(zip(joueurs, ex.map(lambda i: get(web + "player/{}/game-log/{}/2".format(i, s)).get("gameLog", []), joueurs)))
    tri = {t["id"]: t["triCode"] for t in get("https://api.nhle.com/stats/rest/en/team")["data"]}
    equipes = sorted({tri[l["id"]] for l in lignes if l["cat"] == "T"})
    with ThreadPoolExecutor(8) as ex:
        cal = dict(zip(equipes, ex.map(lambda t: get(web + "club-schedule-season/{}/{}".format(t, s))["games"], equipes)))
    jour = {}  # (pooler, date) -> composantes du jour
    def ajoute(pooler, date, i, v):
        jour.setdefault((pooler, date), [0] * 8)[i] += v
    for l in lignes:
        dans = lambda d: l["debut"] <= d < l["fin"]
        if l["cat"] in ("F", "D"):
            for g in logs[l["id"]]:
                if dans(g["gameDate"]):
                    ajoute(l["pooler"], g["gameDate"], 0, g.get("goals", 0)); ajoute(l["pooler"], g["gameDate"], 1, g.get("assists", 0))
        elif l["cat"] == "G":
            for g in logs[l["id"]]:
                if dans(g["gameDate"]):
                    d, p = g.get("decision"), l["pooler"]
                    ajoute(p, g["gameDate"], 2, 1 if d == "W" else 0); ajoute(p, g["gameDate"], 3, 1 if d == "O" else 0)
                    ajoute(p, g["gameDate"], 4, g.get("shutouts", 0)); ajoute(p, g["gameDate"], 5, g.get("goals", 0)); ajoute(p, g["gameDate"], 6, g.get("assists", 0))
        else:
            ab = tri[l["id"]]
            for g in cal[ab]:
                if g.get("gameType") != 2 or g.get("gameState") not in ("OFF", "FINAL") or not dans(g["gameDate"]):
                    continue
                moi, eux = (g["homeTeam"], g["awayTeam"]) if g["homeTeam"]["abbrev"] == ab else (g["awayTeam"], g["homeTeam"])
                pts = 2 if moi["score"] > eux["score"] else (1 if g.get("gameOutcome", {}).get("lastPeriodType") in ("OT", "SO") else 0)
                ajoute(l["pooler"], g["gameDate"], 7, pts)
    dates = sorted({d for (_, d) in jour})
    poolers = sorted({l["pooler"] for l in lignes})
    serie = {p: [] for p in poolers}
    for p in poolers:
        cum = [0] * 8
        for d in dates:
            cum = [a + b for a, b in zip(cum, jour.get((p, d), [0] * 8))]
            serie[p].append(cum)
    return {"dates": dates, "poolers": serie}

try:
    snap["historique"] = historique()
except Exception as e:
    print("Historique non disponible:", e)

try:
    snap["absences"] = absences()
except Exception as e:
    print("Absences non disponibles:", e)
with open(os.path.join(ici, "stats.json"), "w", encoding="utf-8") as f:
    json.dump(snap, f, separators=(",", ":"))
print("stats.json: {} joueurs, {} gardiens, {} equipes".format(len(sk), len(go), len(te)))
