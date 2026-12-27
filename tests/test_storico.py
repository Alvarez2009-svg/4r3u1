#!/usr/bin/env python3
"""Verifica sullo storico reale (data/) le modifiche 1, 4, 6, 7, 8, 9, 10 di build() e di index.html.

Uso:  python3 tests/test_storico.py            (da 3 a 7 minuti; non scrive nulla in data/)
Ogni controllo ricalcola il risultato in modo indipendente da build() e lo confronta con il registro prodotto."""
import bisect
import csv
import glob
import hashlib
import json
import os
import sys
import tempfile
import urllib.error
from collections import Counter, defaultdict
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "scraper"), os.path.join(ROOT, "tests")]
import riferimenti as RI  # noqa: E402
import prova_cieca as PC  # noqa: E402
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
    S.completa_mezzanotte(ogg)
    S.ripara_guasti(ogg, inc)
    S.chiudi_giornate(ogg, inc, S.totali_giornalieri(S.leggi_giornaliero()))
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
    finals = S.totali_giornalieri(S.leggi_giornaliero())
    ore_storico = int((now - datetime(2026, 11, 8, tzinfo=S.TZ)).total_seconds() // 3600) + 1
    S.FEED_HOURS, S.FEED_MAX = ore_storico, 10 ** 9
    return S.build(now, finals)


def con_tagli(tagli, giorni=3):
    """build() come se l'ora fosse quella di ogni taglio: i dati successivi non ci sono. {taglio: risultato}"""
    vero, since = S.load, datetime(2000, 1, 1, tzinfo=S.TZ)
    tutti = {k: vero(k, since, keys) for k, keys in
             (("in_corso", S.ADESSO_KEYS), ("oggi", S.OGGI_KEYS + ["soccorsi"]))}
    finals, out = S.totali_giornalieri(S.leggi_giornaliero()), {}
    try:
        for now in tagli:
            S.load = lambda kind, _s, _k, now=now: {
                t: {a: dict(d) for a, d in snap.items()} for t, snap in tutti[kind].items()
                if now - timedelta(days=giorni) <= t <= now and t not in SALTATE}
            o = S.build(now, {k: v for k, v in finals.items() if k[0] < now.date().isoformat()})
            out[now] = {k: v for k, v in o.items() if k in ("latest.json", "feed.json", "coda.json")}
    finally:
        S.load = vero
    return out


SALTATE: set = set()      # letture da ignorare in con_tagli (prova con letture mancanti)


def lettura_saltata():
    """main() con AREU che non risponde: (codice di uscita, secondi al massimo, tentativi, dati toccati, snapshot scritto)."""
    chiamate, pause, prima = [], [], {}
    for cartella, _d, nomi in os.walk(S.DATA_DIR):
        for n in nomi:
            with open(os.path.join(cartella, n), "rb") as fh:
                prima[os.path.join(cartella, n)] = hashlib.sha256(fh.read()).digest()

    def muta(_req, timeout=None):
        chiamate.append(timeout)
        raise urllib.error.URLError(TimeoutError("timed out"))
    vere, argv = (S.urllib.request.urlopen, S.time.sleep), sys.argv
    with tempfile.TemporaryDirectory() as tmp:
        try:
            S.urllib.request.urlopen, S.time.sleep, sys.argv = muta, pause.append, ["scrape.py", "--out", tmp]
            codice = S.main()
        finally:
            S.urllib.request.urlopen, S.time.sleep, sys.argv = vere[0], vere[1], argv
        with open(os.path.join(tmp, "latest.json"), encoding="utf-8") as fh:
            snap = json.load(fh)["snapshot"]
    dopo = {}
    for f in prima:
        with open(f, "rb") as fh:
            dopo[f] = hashlib.sha256(fh.read()).digest()
    return codice, sum(chiamate) + sum(pause), len(chiamate), prima != dopo, snap


def bilanci(ris):
    """(zone controllate, bilanci che non tornano, contatori negativi) su una serie di build()."""
    n, storti, negativi = 0, [], []
    for now, o in ris.items():
        for z in o["latest.json"]["zone"]:
            b = z["schede"]
            if not b:
                continue
            n += 1
            d = b["schede"] + b["senza_mezzo_ieri"] - sum(b[k] for k in (
                "con_mezzo_subito", "coperte_dopo", "senza_invio", "senza_mezzo", "in_carico_altro"))
            if d:
                storti.append((now.isoformat()[:16], z["aat"], d))
            negativi += [(now.isoformat()[:16], z["aat"], k) for k, v in b.items() if isinstance(v, int) and v < 0]
            negativi += [(now.isoformat()[:16], z["aat"], "ore") for x in b["ore"] if x and min(x) < 0]
    return n, storti, negativi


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
        # con piu' schede nella lettura l'esito "con solo" puo' essere di un'altra: quella aperta dopo da un avanzato
        altra = "intervento aperto senza MSB" in esiti and e["sch"] > 1
        if not (timedelta(0) < t - t_msb <= timedelta(minutes=15)) or ("intervento con solo" in esiti and not altra):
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
        if hhmm < giorno_iso[11:16]:            # entrata dopo mezzanotte
            t += timedelta(days=1)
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
        if not f or not f["allineati"] or f["rientri"] is None:
            bad11 += 1; continue
        su = {k: (i1.get(k) or 0) - (i0.get(k) or 0) for k in S.MOTIVI_CONTO}
        nuove = {k: (f["o1"].get(k) or 0) - (f["o0"].get(k) or 0) for k in S.MOTIVI_CONTO}
        # una scheda nuova che l'orario dice ancora senza mezzo non puo' aver aperto lei l'intervento
        esclusa = f["de"] >= 1 and (i1.get("agg") or "") < (f["o1"].get("agg") or "")
        ok_m = [k for k in S.MOTIVI_CONTO if ((f["rientri"] == 0 and e["aat"] != "MILANO") or (i0.get(k) or 0) == 0)
                and su[k] >= 1 and (su[k] > max(nuove[k], 0) or esclusa)]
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
    # (con le prove della modifica 3 spente: qui si misura solo l'effetto delle proposte A-C)
    S.PROVA_ORARIO = S.MOTIVI_MISTI = False
    con_abc = registro(now)
    S.TRACCIA_MOTIVI = False
    base = registro(now)
    S.TRACCIA_MOTIVI = S.PROVA_ORARIO = S.MOTIVI_MISTI = True
    def senza_invio(o):
        return sum(int(r[1].split()[0]) for e in o["feed.json"]["eventi"] for r in e.get("righe", [])
                   if r[0] == "Esito" and ("nessun mezzo in" in r[1] or "nessun mezzo riconosciuto" in r[1]))
    s0, s1 = senza_invio(base), senza_invio(con_abc)
    del base, con_abc
    ver = sum(1 for e, r in righe if "chiusa senza invio (verificato" in r[1])
    check(abs(s1 - s0) <= 0.05 * s0, f"14: 'senza invio' {s0} -> {s1} ({100*(s1-s0)/s0:+.1f}%), di cui verificate {ver}; "
                                     f"entrate certe {len(cert_rows)}")

    # ---------------- 15. mezzanotte, bilancio, letture mancanti
    grezzi = S.load("oggi", datetime(2000, 1, 1, tzinfo=S.TZ), S.OGGI_KEYS + ["soccorsi"])
    vuote = {(t, a) for t, snap in grezzi.items() for a, d in snap.items() if not d["day"]}
    piene = {(t, a) for t, a in vuote if any(v for k, v in grezzi[t][a].items() if k not in ("day", "agg", "soreu"))}
    rimaste = {(t, a) for t, a in vuote if not ogg[t][a]["day"]}
    check(vuote and not piene and not rimaste, f"15: {len(vuote)} righe senza data dopo mezzanotte, tutte con contatori a "
                                               f"zero ({len(piene)} eccezioni) e lette come zeri del giorno nuovo ({len(rimaste)} rimaste)")
    # quante di quelle righe sono solo in ritardo: "in corso" ha gia' un intervento chiamato dopo mezzanotte
    in_corso = S.load("in_corso", datetime(2000, 1, 1, tzinfo=S.TZ), S.ADESSO_KEYS)
    tardi = sum("" < (((in_corso.get(t) or {}).get(a) or {}).get("agg") or "") <= t.strftime("%H:%M") for t, a in vuote)
    check(tardi <= 0.1 * len(vuote), f"15: di queste, {tardi} ({tardi / len(vuote):.0%}) sono in ritardo e non zeri veri")
    # schede e mezzi tra l'ultima lettura e mezzanotte: ogni giornata si chiude sul totale finale di AREU
    fin, chiuse, perse = S.totali_giornalieri(S.leggi_giornaliero()), 0, 0
    ultima = {}
    for t in sorted(ogg):
        for a, d in ogg[t].items():
            if d["day"] and d["totale_missioni"] is not None:
                ultima[(d["day"], a)] = d["totale_missioni"]
    for k, v in ultima.items():
        if k in fin and k[0] < now.date().isoformat():
            chiuse += 1
            perse += fin[k]["totale_missioni"] - v
    check(chiuse and perse <= 0.1 * chiuse, f"15: {chiuse} giornate di zona chiuse sul totale finale, schede perse {perse} (prima ~800)")
    letture = sorted(t for t in inc if (t.hour, t.minute) != (23, 59) and not t.second)
    # un taglio ogni 11 ore (tocca tutte le ore del giorno, mezzanotte compresa) piu' uno alle 00:20 di ogni giorno
    tagli = [letture[bisect.bisect_right(letture, letture[0] + timedelta(hours=27 + 11 * k)) - 1]
             for k in range(int((letture[-1] - letture[0]).total_seconds() // 39600) - 3)]
    tagli += [t for t, t2 in zip(letture, letture[1:]) if t.hour == 0 and t.minute <= 20 < t2.minute][1:]
    ris = con_tagli(sorted(set(tagli)))
    n, storti, negativi = bilanci(ris)
    check(not storti and not negativi, f"15: schede = somma degli esiti in {n} zone-taglio ({len(storti)} no), "
                                       f"contatori negativi {len(negativi)} {storti[:2]}{negativi[:2]}")
    SALTATE.update(t for i, t in enumerate(letture) if i % 7 in (2, 3, 5))      # 3 letture su 7 mancanti
    n, storti, negativi = bilanci(con_tagli([t for t in tagli[::4] if t not in SALTATE]))
    SALTATE.clear()
    check(n and not storti and not negativi, f"15: lo stesso con 3 letture su 7 mancanti ({n} zone-taglio, {len(storti)} no, "
                                             f"{len(negativi)} negativi) {storti[:2]}{negativi[:2]}")

    # ---------------- 16. chi riceve il mezzo in piu': la scheda piu' recente (ricalcolo con l'orario, senza build)
    Z = RI.serie()
    passi = RI.rischio(Z)
    n1, n2 = passi[1], [sum(passi.get(b, (0, 0))[i] for b in range(4, 25)) for i in (0, 1)]
    check(n1[0] / n1[1] > 4 * n2[0] / n2[1],
          f"16: a ogni lettura riceve un mezzo il {RI.perc(*n1)} delle schede comparse alla lettura prima e il "
          f"{RI.perc(*n2)} di quelle in attesa da oltre 15'")
    solo = [r[1] for _e, r in righe if r[0] == "Esito" and "nessun MSB in" in r[1]]
    check(not any("con solo MSA1" in x or "con solo altro mezzo" in x for x in solo)
          and not any("in coppia con l'MSA1" in r[1] for _e, r in righe),
          f"16: una scheda con il solo MSA1 non aspetta un MSB ({len(solo)} righe su altri avanzati)")
    check(S.PIU_RECENTE, "16: senza prove il mezzo in piu' va alla scheda piu' recente")

    # ---------------- 17-19. prove dirette: orario e motivo degli interventi in corso
    acc = RI.confronto_riferimenti(Z)
    ug, tot = sum(v for (x, y), v in acc.items() if x == y), sum(acc.values())
    check(tot > 1000 and ug / tot > 0.995, f"17: orario e motivo, indipendenti, danno lo stesso esito in {ug} schede su {tot}")
    S.TUTTE_LE_SCHEDE = True
    tutte = registro(now)["_schede"]
    S.TUTTE_LE_SCHEDE = False
    rif, esiti = RI.rif_orario(Z), Counter()
    contro = []
    for u in tutte:
        v = rif.get((u["aat"], u["t"], u["tc"][1])) if u.get("tc") and u["tc"][0] == u["tc"][1] else None
        if not v or u["stato"] in ("attesa", "tolta") or (u.get("prova") or "") not in ("orario", "motivo", ""):
            continue
        att = {"senza": "mai"}.get(u["stato"], "subito" if u["ass"] == u["t"] else "dopo") if u["stato"] != "senza" else "mai"
        giusto = att == v[0] and (att == "mai" or u["ass"] == v[2])
        esiti[(att, giusto)] += 1
        if not giusto:
            contro.append((u["aat"], u["t"].isoformat()[:16], att, v[0]))
    n, ko = sum(esiti.values()), len(contro)
    check(n > 20000 and ko <= 0.005 * n, f"18: esiti con prova = ricalcolo dai dati grezzi in {n - ko} schede su {n} {contro[:2]}")
    gen = Counter(u["aat"] == "MILANO" for u in tutte)
    con_p = Counter(u["aat"] == "MILANO" for u in tutte if u.get("prova") in ("orario", "motivo"))
    check(con_p[False] / gen[False] > 0.4, f"18: schede con mezzo provato: fuori Milano {con_p[False] / gen[False]:.0%} di "
                                           f"{gen[False]}, Milano {con_p[True] / gen[True]:.0%} di {gen[True]}")
    # l'orario condiviso da due chiamate di letture diverse non riconosce mai una scheda
    doppi = {(a, y[3]) for a, L in Z.items() for x, y in zip(L, L[1:]) if RI._coppia(x, y) and y[3] and y[3] == x[3]
             and y[1]["soccorsi"] > x[1]["soccorsi"]}
    male = [u for u in tutte if u.get("prova") == "orario" and u["stato"] == "dopo" and S.orario_esatto(u)
            and (u["aat"], u["tc"][1]) in doppi and u["ass"] > min(t for t, *_x, T, _i in Z[u["aat"]] if T == u["tc"][1])
            and u["ass"] > u["t"] + timedelta(minutes=10)]
    check(len(male) <= 5, f"18: {len(doppi)} orari condivisi tra due letture; schede riconosciute solo da quelli: {len(male)}")
    # con le prove spente il programma torna identico a prima
    S.PROVA_ORARIO = S.MOTIVI_MISTI = False
    spente = con_tagli(tagli[-3:])
    S.PROVA_ORARIO = S.MOTIVI_MISTI = True
    check(not any("certo: la sua chiamata" in r[1] for o in spente.values() for e in o["feed.json"]["eventi"]
                  for r in e.get("righe", [])), "19: PROVA_ORARIO = False spegne le prove")

    # ---------------- 20. livelli di sicurezza: prova cieca su quattro motivi (tutti: tests/prova_cieca.py)
    G = PC.giudica(Z, ("caduta", "infortunio", "evento_violento", "intossicazione"))
    for nome, sel in (("tutto", G), ("dal 6/12", [g for g in G if g["t"] >= PC.TAGLIO])):
        grezza, ci = PC.precisione(sel), PC.intervalli(sel)
        for k in ("certo", "assegnata", "senza_0"):
            p, _e, m = grezza[k]
            dich = S.SICUREZZA[k][1] / 100
            # il valore dichiarato deve stare nell'intervallo misurato, senza ripesi
            check(ci[k][0] - 0.02 <= dich <= ci[k][1] + 0.02,
                  f"20: {nome}, classe {k}: giuste {p:.0%} [{ci[k][0]:.0%}-{ci[k][1]:.0%}] n~{m:.0f}, dichiarato {dich:.0%}")
    # "senza mezzo di sicuro per almeno 15 minuti": ricalcolo dai dati grezzi, senza buchi oltre 25 minuti
    bucate = lunghe = 0
    for u in tutte:
        if u["stato"] != "senza" or S.classe_sicurezza(u) != "senza_15":
            continue
        lunghe += 1
        ult, pr, m = u["t"], None, u.get("mot")
        for t, o, i, _To, Ti in (x for x in Z[u["aat"]] if u["t"] <= x[0] <= u["fino"]):
            # tre prove: orario, motivo a zero, motivo che non sale rispetto a una lettura in cui era senza mezzo
            pr_, pr = pr, i
            if i and ((u.get("tc") and (Ti is None or Ti < u["tc"][0]))
                      or (m and (i.get(m) == 0 or (pr_ and i.get(m) <= pr_.get(m))))):
                bucate += t - ult > timedelta(minutes=25)
                ult = t
        bucate += u["fino"] - ult > timedelta(minutes=25)
    check(lunghe and bucate <= 0.02 * lunghe, f"20: {lunghe} schede senza mezzo per almeno 15' di seguito, {bucate} con buchi oltre 25'")
    # probabilita' che un mezzo arrivi dopo x minuti: ricalcolo con l'orario, sole transizioni visibili
    for nome, dal in (("tutto", None), ("dal 6/12", PC.TAGLIO)):
        passi = RI.rischio(Z, dal)
        resta = {0: 1.0}
        for b in range(1, 26):
            k, m = passi.get(b, (0, 0))
            resta[b] = resta[b - 1] * (1 - k / m if m else 1)
        scarti = {x: (round(100 * (1 - resta[25] / resta[x // 5])), p) for x, p in S.ARRIVO if x <= 30}
        check(all(abs(v - p) <= 12 for v, p in scarti.values()),
              f"20: {nome}, mezzo in arrivo dopo x minuti senza (misurato, dichiarato): {scarti}")
    # ---------------- 24. senza invio: intervallo mostrato contro un terzo conto, senza orario e senza mezzi
    q1, q2 = (RI.mai_per_posizione(Z)[k] for k in ("sola o ultima", "non ultima"))
    check(q2[0] / q2[1] > 1.5 * q1[0] / q1[1],
          f"24: l'orario vede solo l'ultima scheda della lettura: restano senza mezzo {RI.perc(*q1)} di quelle sole e "
          f"{RI.perc(*q2)} di quelle non ultime")
    sere = [max(t for t in letture if t.date().isoformat() == g) for g in sorted({t.date().isoformat() for t in letture})[1:]]
    serali = con_tagli([t for t in sere if (t.hour, t.minute) >= (23, 30)])
    for nome, dal in (("tutto", None), ("dal 6/12", PC.TAGLIO)):
        som = Counter()
        for t, o in serali.items():
            for z in o["latest.json"]["zone"]:
                b = z["schede"]
                if b and b["aperti_stima"] and z["aat"] != "MILANO" and (not dal or t >= dal):
                    som.update({"schede": b["schede"], "attesa": b["senza_mezzo"] - b["senza_mezzo_ieri"],
                                "contate": b["senza_invio"], "aperti": b["aperti_stima"]})
        lo, hi = (100 * x / som["schede"] for x in S.intervallo_senza(som["schede"], som["attesa"], som["contate"], som["aperti"]))
        rif_ = RI.quota_da_durate(Z, dal)
        for gruppo, (v, a_, b_) in rif_.items():
            check(lo <= v <= hi, f"24: {nome}, fuori Milano: mostrato {lo:.1f}-{hi:.1f}% (contate {100 * som['contate'] / som['schede']:.1f}%), "
                                 f"dalle durate per motivo, {gruppo}: {v:.1f}% [{a_:.1f}-{b_:.1f}]")
    # ---------------- 21. coda.json e contatori: stesse schede del bilancio
    male = 0
    for o in ris.values():
        per = Counter((r["aat"], r["esito"]) for r in o["coda.json"]["schede"] if r["esito"] == "attesa")
        for z in o["latest.json"]["zone"]:
            if not z["schede"]:
                continue
            b, s_ = z["schede"], z["schede"]["sicurezza"]
            male += len(b["coda"]) != b["senza_mezzo"] or per[(z["aat"], "attesa")] != b["senza_mezzo"]
            male += sum(v for k, v in s_.items() if k.startswith("senza_")) != b["senza_invio"]
    check(not male, f"21: coda.json, coda per zona e livelli coincidono con il bilancio ({male} differenze)")
    senza_liv = [r[1] for o in ris.values() for e in o["feed.json"]["eventi"] for r in e.get("righe", [])
                 if r[0] == "Esito" and any(x in r[1] for x in (" partito ", "nessun mezzo", "presa in carico"))
                 and "intervento con solo" not in r[1] and not any(x in r[1] for x in ("certo", "probabile", "non verificabile"))]
    check(not senza_liv, f"21: ogni esito dice quanto e' sicuro ({len(senza_liv)} senza livello) {senza_liv[:1]}")

    # ---------------- 23. AREU non risponde: lettura saltata senza errore
    codice, secondi, tentativi, toccati, snap = lettura_saltata()
    ultima_l = max(S.load("in_corso", datetime(2000, 1, 1, tzinfo=S.TZ), ["missioni"])).isoformat(timespec="minutes")
    check(codice == 0 and tentativi >= 2 and secondi <= 45 and not toccati and snap[:16] == ultima_l[:16],
          f"23: AREU muta: uscita {codice}, {tentativi} tentativi in {secondi} s al massimo, storico invariato "
          f"{not toccati}, sito fermo alla lettura delle {snap[11:16]}")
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

    # ---------------- 22. pagina: coda e livelli
    check(all(x in html for x in ('id="codaBox"', "function renderCoda", "non verificabile", "senza_invio_max", "4 su 10")),
          "22: la pagina mostra la coda e i livelli di sicurezza")

    print("\n" + ("TUTTO OK" if not ERRORI else f"{len(ERRORI)} ERRORI"))
    return 1 if ERRORI else 0


if __name__ == "__main__":
    sys.exit(main())