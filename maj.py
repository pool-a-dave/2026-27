#!/usr/bin/env python3
"""Va chercher les stats LNH de la saison en cours et ecrit stats.json."""
import datetime, json, os, re, urllib.request
from concurrent.futures import ThreadPoolExecutor

# Source : api-web.nhle.com. L'ancienne (api.nhle.com/stats/rest) refuse les requetes par saison
# depuis le 17 decembre 2026 (erreur 400 "Unsupported request (SEASON)").
WEB = "https://api-web.nhle.com/v1/"

def saison():
    d = datetime.date.today()
    debut = d.year if d.month >= 9 else d.year - 1
    return "{}{}".format(debut, debut + 1)

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "pool-hockey/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))

def en_parallele(f, xs):
    xs = list(xs)
    with ThreadPoolExecutor(8) as ex:
        return dict(zip(xs, ex.map(f, xs)))

# Les 32 equipes {sigle: id} : le calendrier d'une equipe contient toutes les autres.
def equipes_lnh(s):
    return {g[c]["abbrev"]: g[c]["id"] for g in get(WEB + "club-schedule-season/MTL/" + s)["games"]
            if g.get("gameType") == 2 for c in ("homeTeam", "awayTeam")}

# Stats de saison par joueur : somme de ses stats avec chaque equipe (un joueur echange dans la LNH en a deux).
JOUEUR = ("gamesPlayed", "goals", "assists")
GARDIEN = ("gamesPlayed", "wins", "losses", "overtimeLosses", "shutouts", "goals", "assists")
def additionne(clubs, genre, champs):
    out = {}
    for club in clubs:
        for p in club[genre]:
            avant = out.get(str(p["playerId"]), [0] * len(champs))
            out[str(p["playerId"])] = [a + (p.get(c) or 0) for a, c in zip(avant, champs)]
    return out

# Stats d'un joueur jusqu'a une date incluse, a partir de son journal de matchs.
def jusqua(journal, cat, fin):
    g = [m for m in journal if m["gameDate"] <= fin]
    somme = lambda c: sum(m.get(c) or 0 for m in g)
    if cat != "G":
        return [len(g), somme("goals"), somme("assists")]
    dec = [m.get("decision") for m in g]
    return [len(g), dec.count("W"), dec.count("L"), dec.count("O"), somme("shutouts"), somme("goals"), somme("assists")]

s = saison()
IDS = equipes_lnh(s)
clubs = en_parallele(lambda t: get(WEB + "club-stats/{}/{}/2".format(t, s)), IDS).values()
sk, go = additionne(clubs, "skaters", JOUEUR), additionne(clubs, "goalies", GARDIEN)
te = {str(IDS[t["teamAbbrev"]["default"]]): [t["gamesPlayed"], t["wins"], t["losses"], t["otLosses"] or 0, t["points"]]
      for t in get(WEB + "standings/now")["standings"]}
if not sk or not go or len(te) != len(IDS):
    raise SystemExit("Reponse LNH incomplete, stats.json garde tel quel")
snap = {
    "fetched_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    "season": s,
    "skaters": sk,
    "goalies": go,
    "teams": te,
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
        for pid in (e["sort"]["id"], e["entre"]["id"]):
            cle = "{}@{}".format(pid, e["date"])
            if cle not in cache:
                cache[cle] = jusqua(get(WEB + "player/{}/game-log/{}/2".format(pid, s)).get("gameLog", []), e["cat"], veille)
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
    tri = {i: t for t, i in IDS.items()}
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
