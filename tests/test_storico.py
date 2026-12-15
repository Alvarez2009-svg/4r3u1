#!/usr/bin/env python3
"""Verifica sullo storico reale (data/) le modifiche 1, 4, 6, 7, 8, 9, 10 di build() e di index.html.

Uso:  python3 tests/test_storico.py            (circa 1 minuto; non scrive nulla in data/)
Ogni controllo ricalcola il risultato in modo indipendente da build() e lo confronta con il registro prodotto."""
import bisect
import csv
import glob
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scraper"))
import scrape as S  # noqa: E402

ERRORI = []


def check(cond, msg):
    print(("ok   " if cond else "ERR  ") + msg)
    if not cond:
        ERRORI.append(msg)


def carica():
    since = datetime(2000, 1, 1, tzinfo=S.TZ)
    inc = S.load("in_corso", since, S.ADESSO_KEYS)
    ogg = S.load("oggi", since, S.OGGI_KEYS + ["soccorsi"])
    S.ripara_guasti(ogg, inc)
    for t, snap in inc.items():
        for a, o in (ogg.get(t) or {}).items():
            snap.setdefault(a, {**{k: 0 for k in S.ADESSO_KEYS}, "day": o["day"], "agg": "", "soreu": o["soreu"]})
    return inc, ogg


def flussi(inc, ogg):
    """Coppie di letture coerenti (stessa regola di flusso(), senza la correzione 'anticipo')."""
    ts = sorted(set(inc) | set(ogg))
    for t0, t1 in zip(ts, ts[1:]):
        if (t1 - t0).total_seconds() / 60 > S.REGOLARE_MIN:
            continue
        for a in sorted(ogg.get(t1, {})):
            o0, o1, i0, i1 = ogg.get(t0, {}).get(a), ogg[t1][a], inc.get(t0, {}).get(a), inc.get(t1, {}).get(a)
            if not (o0 and o1 and i0 and i1) or not o0.get("day") or o0["day"] != o1["day"]:
                continue
            if None in (o0["missioni"], o1["missioni"], o0["totale_missioni"], o1["totale_missioni"]):
                continue
            al = (i0.get("agg") or "") <= (o0.get("agg") or "~") and (i1.get("agg") or "") <= (o1.get("agg") or "~")
            dm = o1["missioni"] - o0["missioni"]
            r = dm - (i1["missioni"] - i0["missioni"]) if al else None
            yield dict(a=a, t0=t0, t1=t1, o0=o0, o1=o1, i0=i0, i1=i1, stesso=True, allineati=al and (r or 0) >= 0,
                       rientri=r if al and r is not None and r >= 0 else None, dm=dm,
                       de=o1["totale_missioni"] - o0["totale_missioni"],
                       tipi={k: (o1.get(k) or 0) - (o0.get(k) or 0) for k in S.TIPI_MEZZO},
                       rosso=None if o1.get("rosso") is None or o0.get("rosso") is None else o1["rosso"] - o0["rosso"])


def registro(now):
    finals = {}
    with open(os.path.join(S.DATA_DIR, "giornaliero.csv"), newline="", encoding="utf-8") as fh:
        for rec in csv.DictReader(fh):
            finals[(rec["data"], rec["aat"])] = {f: S.to_int(rec.get(f)) for f in S.OGGI_KEYS}
    ore_storico = int((now - datetime(2026, 11, 8, tzinfo=S.TZ)).total_seconds() // 3600) + 1
    S.FEED_HOURS, S.FEED_MAX = ore_storico, 10 ** 9
    return S.build(now, finals)


def main():
    inc, ogg = carica()
    now = max(inc)
    F = list(flussi(inc, ogg))

    # ---------------- 1. aperture dai vincoli
    n = esatte_prima = esatte_dopo = 0
    viol = []
    for f in F:
        if f["dm"] <= 0 or not f["allineati"] or f["rientri"] is None:
            continue
        n += 1
        i0, i1 = f["i0"], f["i1"]
        pul = f["rientri"] == 0 and i0["totale_missioni"] <= i0["missioni"]
        A = None if pul or f["a"] == "MILANO" else S.aperture_da_vincoli(f)
        esatte_prima += pul
        esatte_dopo += pul or A is not None
        if A is None:
            continue
        dI = i1["totale_missioni"] - i0["totale_missioni"]
        salite = sum(max(0, (i1.get(k) or 0) - (i0.get(k) or 0)) for k in S.MOTIVI_CONTO)
        if not (0 <= A <= f["dm"] and A >= salite and 0 <= A - dI <= f["rientri"]
                and i0["totale_missioni"] <= i0["missioni"] and i1["totale_missioni"] <= i1["missioni"]
                and not (A == 0 and (i1.get("agg") or "") > (i0.get("agg") or ""))):
            viol.append((f["a"], f["t1"]))
    check(not viol, f"1: aperture dai vincoli sempre dentro i limiti e mai con interventi senza mezzo ({len(viol)} eccezioni)")
    check(esatte_dopo / n >= esatte_prima / n + 0.15,
          f"1: letture con aperture note {esatte_prima / n:.1%} -> {esatte_dopo / n:.1%} (n={n}, Milano escluso dai vincoli)")
    # i vincoli non devono valere quando gli interventi superano i mezzi (ipotesi violata)
    finto = {**F[0], "allineati": True, "rientri": 1, "dm": 1,
             "i0": {**F[0]["i0"], "missioni": 2, "totale_missioni": 3}, "i1": {**F[0]["i1"], "missioni": 2, "totale_missioni": 3}}
    check(S.aperture_da_vincoli(finto) is None, "1: nessun risultato con interventi > mezzi")

    out = registro(now)
    righe = [(e, r) for e in out["feed.json"]["eventi"] for r in e.get("righe", [])]

    # ---------------- 4. chiamata non comparsa: ricalcolo indipendente
    tsi = sorted(inc)
    attese = set()
    for f in F:
        o0, o1 = f["o0"], f["o1"]
        if not f["allineati"] or f["de"] != 1 or f["tipi"]["msb"] < 1:
            continue
        if o0.get("soccorsi") is None or o1.get("soccorsi") is None or o1["soccorsi"] - o0["soccorsi"] != 1:
            continue
        T = o1.get("agg") or ""
        if not ("00:30" <= T <= "23:40") or now < f["t1"] + timedelta(minutes=10):
            continue
        j = bisect.bisect_left(tsi, f["t1"])
        ok = False
        while j < len(tsi) and tsi[j] <= f["t1"] + timedelta(minutes=10):
            if ((inc[tsi[j]].get(f["a"]) or {}).get("agg") or "") >= T:
                ok = True
                break
            j += 1
        if not ok:
            attese.add((f["a"], f["t1"].isoformat(timespec="minutes")))
    trovate = {(e["aat"], e["t"]) for e, r in righe if "non compare tra gli interventi" in r[1]}
    check(trovate == attese, f"4: chiamate non comparse nel registro = ricalcolo indipendente ({len(trovate)} / {len(attese)})")

    # ---------------- 6. avanzato ambiguo: mai in attesa di MSB, sempre dopo un MSB entro 15'
    amb = [(e, r) for e, r in righe if "per la scheda nuova o per l'intervento delle" in r[1]]
    bad = 0
    for e, r in amb:
        t = datetime.fromisoformat(e["t"])
        hhmm = r[1].split("per l'intervento delle ")[1][:5]
        t_msb = t.replace(hour=int(hhmm[:2]), minute=int(hhmm[3:]))
        if t_msb > t:
            t_msb -= timedelta(days=1)
        esiti = " ".join(x[1] for x in e["righe"] if x[0] == "Esito")
        if not (timedelta(0) < t - t_msb <= timedelta(minutes=15)) or "intervento con solo" in esiti:
            bad += 1
    check(amb and not bad, f"6: {len(amb)} righe ambigue, nessuna contata come 'solo avanzato' ({bad} errori)")

    # ---------------- 7. doppie possibili solo per i motivi nuovi e fuori Milano
    poss = [e for e, r in righe if "chiamata doppia per lo stesso evento (possibile)" in r[1]]
    check(all(e["aat"] != "MILANO" for e in poss), f"7: {len(poss)} doppie 'possibili', nessuna a Milano")

    # ---------------- 8. rosso corretto: sempre dopo una partenza in rosso entro 15' nella stessa zona
    rossi = defaultdict(list)
    for f in F:
        if (f["rosso"] or 0) > 0:
            rossi[f["a"]].append(f["t1"])
    corr = [e for e, r in righe if "corretto entro pochi minuti" in r[1]]
    bad = 0
    for e in corr:
        t, L = datetime.fromisoformat(e["t"]), rossi[e["aat"]]
        i = bisect.bisect_left(L, t)
        bad += not (i > 0 and t - L[i - 1] <= timedelta(minutes=15))
    check(corr and not bad, f"8: {len(corr)} rossi corretti, tutti entro 15' da una partenza in rosso ({bad} errori)")
    raff = [e for e in out["feed.json"]["eventi"] if e.get("cat") == "rossi"]
    check(all(e["t"] for e in raff), f"8: raffiche ancora segnalate subito ({len(raff)}), "
                                      f"{sum('declassat' in e['tit'] for e in raff)} riviste dopo")


    # ---------------- 11-14. ricostruzione per motivo (proposte A, B, C)
    Fi = {(f["a"], f["t1"]): f for f in F}
    def lettura(a, giorno_iso, hhmm):
        t = datetime.fromisoformat(giorno_iso[:10] + "T" + hhmm + giorno_iso[16:])
        for d in (0, 1):
            f = Fi.get((a, t + timedelta(days=d)))
            if f: return f
        return None
    cert_rows = [(e, r) for e, r in righe if "(certo: un intervento di" in r[1]]
    bad11 = bad12 = 0; n12 = 0
    for e, r in cert_rows:
        hhmm = r[1].split("entrata alle ")[1][:5]
        f = lettura(e["aat"], e["t"], hhmm)
        i0, i1 = (f or {}).get("i0") or {}, (f or {}).get("i1") or {}
        if not f or e["aat"] == "MILANO" or not f["allineati"] or f["rientri"] is None:
            bad11 += 1; continue
        su = {k: (i1.get(k) or 0) - (i0.get(k) or 0) for k in S.MOTIVI_CONTO}
        nuove = {k: (f["o1"].get(k) or 0) - (f["o0"].get(k) or 0) for k in S.MOTIVI_CONTO}
        ok_m = [k for k in S.MOTIVI_CONTO if (f["rientri"] == 0 or (i0.get(k) or 0) == 0) and su[k] > max(nuove[k], 0)]
        if not ok_m: bad11 += 1
        if "mezzo non identificabile" not in r[1]:
            n12 += 1
            col = {c: (f["o1"].get(c) or 0) - (f["o0"].get(c) or 0) for c, _, _ in S.COLORI}
            if not (sum(1 for v in f["tipi"].values() if v > 0) == 1 and sum(1 for v in col.values() if v > 0) == 1
                    and all(v >= 0 for v in col.values())):
                bad12 += 1
    check(cert_rows and not bad11, f"11: {len(cert_rows)} schede entrate 'certe': in ogni lettura un motivo sale tra gli in corso "
                                   f"più delle sue schede nuove, con aperture certe ({bad11} errori)")
    check(not bad12, f"12: {n12} con mezzo e codice certi: un solo tipo e un solo colore partiti, nessun colore sceso ({bad12} errori)")
    sc = [(e, r) for e, r in righe if "verificato con l'orario" in r[1]]
    bad13 = 0
    for e, r in sc:
        f = Fi.get((e["aat"], datetime.fromisoformat(e["t"])))
        import re
        t_ch = re.search(r"la scheda di .*? delle (\d\d:\d\d) è entrata", r[1]).group(1)
        if not f or not ((f["o0"].get("agg") or "") < t_ch <= (f["i1"].get("agg") or "") and (f["rientri"] or 0) > 0):
            bad13 += 1
    check(sc and not bad13, f"13: {len(sc)} scambi: orario 'oggi' prima < chiamata <= orario 'in corso', mezzi rientrati ({bad13} errori)")
    # 14. effetto sui contatori: stessa ricostruzione senza le proposte A-C
    S.TRACCIA_MOTIVI = False
    base = registro(now)
    S.TRACCIA_MOTIVI = True
    def senza_invio(o):
        return sum(1 for e in o["feed.json"]["eventi"] for r in e.get("righe", []) if r[0] == "Esito" and "nessun mezzo in" in r[1])
    s0, s1 = senza_invio(base), senza_invio(out)
    ver = sum(1 for e, r in righe if "chiusa senza invio (verificato" in r[1])
    check(abs(s1 - s0) <= 0.05 * s0, f"14: 'senza invio' {s0} -> {s1} ({100*(s1-s0)/s0:+.1f}%), di cui verificate {ver}; "
                                     f"entrate certe {len(cert_rows)}")

    # ---------------- 9. identita' del formato: nessun falso allarme sullo storico
    falsi = Counter()
    for kind in ("in_corso", "oggi"):
        per_lettura = defaultdict(int)
        for p in sorted(glob.glob(os.path.join(S.DATA_DIR, kind, "*.csv"))):
            with open(p, newline="", encoding="utf-8") as fh:
                for rec in csv.DictReader(fh):
                    r = {k: S.to_int(rec.get(k)) for k in S.NUM_FIELDS}
                    if r["missioni"] is None or r["totale_missioni"] is None:
                        continue
                    if sum(r[k] or 0 for k in S.MOTIVI_CONTO) != r["totale_missioni"]:
                        falsi[kind + " motivi"] += 1
                    if (sum(r[c] or 0 for c, _, _ in S.COLORI) != r["missioni"]
                            or sum(r[k] or 0 for k in S.TIPI_MEZZO) != r["missioni"]):
                        per_lettura[rec["snapshot"]] += 1
        falsi[kind + " mezzi"] = sum(1 for v in per_lettura.values() if v >= S.ZONE_IDENTITA_MEZZI)
    check(not any(falsi.values()), f"9: nessun avviso di formato sullo storico ({dict(falsi)})")

    # ---------------- 10. testo della pagina
    html = open(os.path.join(ROOT, "docs", "index.html"), encoding="utf-8").read()
    check("non compresi nei mezzi in missione" in html and "i mezzi 118 sono compresi" in html,
          "10: testo dei servizi in corso aggiornato")

    print("\n" + ("TUTTO OK" if not ERRORI else f"{len(ERRORI)} ERRORI"))
    return 1 if ERRORI else 0


if __name__ == "__main__":
    sys.exit(main())