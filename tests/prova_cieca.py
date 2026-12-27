#!/usr/bin/env python3
"""Prova cieca degli esiti: quanto e' giusto il registro quando non ha la prova del motivo?

Per ogni motivo raro (cadute, violenti, intossicazioni...) i dati dati al programma vengono modificati: quel motivo
diventa "malore" in entrambi i blocchi, come se la centrale non lo distinguesse. Il programma ragiona come fa con i
malori (due schede su tre); la risposta giusta viene dal motivo vero (riferimenti.py), che il programma non ha visto.
Le schede nascoste da interventi piu' recenti e il traffico sono quelli reali.

Nelle letture con piu' schede non si sa quale riga del registro sia la scheda giudicata: ogni riga possibile conta in
proporzione (massima verosimiglianza, EM). Le schede giudicate capitano in momenti un po' piu' tranquilli della media e
restano senza invio meno spesso (sono le prime del loro motivo, quindi mai chiamate doppie): il ripeso corregge zona,
traffico, schede nella lettura e quota di senza invio.

Uso:  python3 tests/prova_cieca.py [motivo ...]      (~30 s per motivo; senza argomenti tutti e sei, ~4 minuti)"""
import bisect
import os
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta

QUI = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [QUI, os.path.join(os.path.dirname(QUI), "scraper")]
import riferimenti as RI  # noqa: E402
import scrape as S  # noqa: E402

TAGLIO = datetime(2026, 12, 6, tzinfo=S.TZ)     # prima: settimane usate per costruire le regole; dopo: solo controllo
GRANDI = ("BERGAMO", "BRESCIA", "MONZA", "PAVIA", "VARESE")
QUOTA_SENZA, QUOTA_DOPO = 0.11, 0.23            # fuori Milano, tutte le schede (riferimenti.quota_da_durate)


def esegui(motivo=None):
    """build() sullo storico completo, con un motivo reso indistinguibile dai malori. Restituisce le schede."""
    load0, ore0, max0 = S.load, S.FEED_HOURS, S.FEED_MAX

    def load(kind, since, keys):
        d = load0(kind, since, keys)
        if motivo:
            for snap in d.values():
                for r in snap.values():
                    if r.get(motivo) and r.get("medico_acuto") is not None:
                        r["medico_acuto"] += r[motivo]
                        r[motivo] = 0
        return d
    finals = S.totali_giornalieri(S.leggi_giornaliero())
    now = max(load0("in_corso", datetime(2000, 1, 1, tzinfo=S.TZ), ["missioni"]))
    try:
        S.load, S.TUTTE_LE_SCHEDE, S.FEED_MAX = load, True, 10 ** 9
        S.FEED_HOURS = int((now - datetime(2026, 11, 8, tzinfo=S.TZ)).total_seconds() // 3600) + 1
        return S.build(now, finals)["_schede"]
    finally:
        S.load, S.TUTTE_LE_SCHEDE, S.FEED_HOURS, S.FEED_MAX = load0, False, ore0, max0


def confronta(u, esito, con):
    """"giusto", "altra lettura" (assegnata davvero, ma in un'altra lettura) oppure "era ..." con l'esito vero."""
    prev = {"senza": "mai", "carico": "subito" if u.get("ass") == u["t"] else "dopo"}.get(u["stato"], u["stato"])
    if prev != esito:
        return "era " + esito
    return "giusto" if esito != "dopo" or u["ass"] == con else "altra lettura"


def classe(u):
    cl = S.classe_sicurezza(u)
    return "subito (stima)" if cl == "assegnata" and u["stato"] == "subito" else cl


def giudica(Z, motivi=RI.CIECHI):
    """[{zona, lettura, schede nella lettura, esito vero, righe possibili [(classe, confronto)]}], fuori Milano."""
    vere, out = RI.rif_motivo(Z, motivi), []
    for m in motivi:
        per = defaultdict(list)
        for u in esegui(m):
            per[(u["aat"], u["t"])].append(u)
        for a, t1, m_, de, _ds, esito, _senza, con in vere:
            us = per.get((a, t1), [])
            if m_ != m or a == "MILANO" or len(us) != de:
                continue
            poss = [u for u in us if (u.get("mot") in ("medico_acuto", None) or u.get("mot_forse"))
                    and u["stato"] not in ("attesa", "tolta")]
            if poss:
                out.append({"a": a, "t": t1, "de": de, "vero": esito,
                            "righe": [(classe(u), confronta(u, esito, con)) for u in poss]})
    return out


def precisione(G, pesi=None, giri=150):
    """{classe: (quota giusta, quota nella lettura esatta, numero di schede)}"""
    pesi, P, tot = pesi or [1.0] * len(G), defaultdict(lambda: 0.2), {}
    for _ in range(giri):
        num, tot = defaultdict(float), defaultdict(float)
        for g, w in zip(G, pesi):
            p = [P[x] for x in g["righe"]]
            s = sum(p) or 1
            for x, q in zip(g["righe"], p):
                num[x] += w * q / s
                tot[x[0]] += w * q / s
        P = defaultdict(float, {x: v / tot[x[0]] for x, v in num.items()})
    n = Counter()
    for g in G:
        s = sum(P[x] for x in g["righe"]) or 1
        for x in g["righe"]:
            n[x[0]] += P[x] / s
    return {c: (P[(c, "giusto")] + P[(c, "altra lettura")], P[(c, "giusto")], n[c]) for c in tot}


def intervalli(G, pesi=None, prove=40):
    """Intervallo di confidenza al 95% per classe (ricampionamento)."""
    rnd, pesi, v = random.Random(5), pesi or [1.0] * len(G), defaultdict(list)
    for _ in range(prove):
        ix = [rnd.randrange(len(G)) for _ in G]
        for c, (p, _e, _n) in precisione([G[i] for i in ix], [pesi[i] for i in ix], 30).items():
            v[c].append(p)
    return {c: (sorted(x)[len(x) // 40], sorted(x)[-1 - len(x) // 40]) for c, x in v.items()}


def ripeso(G, Z):
    """Pesi che riportano il campione alle schede normali: zona, traffico, schede nella lettura, quota per esito."""
    arrivi, lettura = defaultdict(list), Counter()
    for a, L in Z.items():
        if a == "MILANO":
            continue
        for x, y in zip(L, L[1:]):
            d = (y[1]["totale_missioni"] or 0) - (x[1]["totale_missioni"] or 0) if RI._coppia(x, y) else 0
            if d > 0:
                arrivi[a] += [y[0]] * d
                lettura[(a, y[0])] = d

    def strato(a, t, de):
        L = arrivi[a]
        n = bisect.bisect_right(L, t + timedelta(minutes=30)) - bisect.bisect_left(L, t - timedelta(minutes=30))
        return a in GRANDI, min(3, n // 6), min(de, 3)
    pop = Counter()
    for (a, t), d in lettura.items():
        pop[strato(a, t, d)] += d
    camp = Counter(strato(g["a"], g["t"], g["de"]) for g in G)
    w = [pop[strato(g["a"], g["t"], g["de"])] / camp[strato(g["a"], g["t"], g["de"])] for g in G]
    q = {e: sum(x for x, g in zip(w, G) if g["vero"] == e) / sum(w) for e in ("subito", "dopo", "mai")}
    vero = {"mai": QUOTA_SENZA, "dopo": QUOTA_DOPO, "subito": 1 - QUOTA_SENZA - QUOTA_DOPO}
    return [x * vero[g["vero"]] / q[g["vero"]] for x, g in zip(w, G)]


if __name__ == "__main__":
    Z = RI.serie()
    G = giudica(Z, tuple(sys.argv[1:]) or RI.CIECHI)
    for nome, sel in (("tutto", G), ("una scheda nella lettura", [g for g in G if g["de"] == 1]),
                      ("piu' schede nella lettura", [g for g in G if g["de"] > 1]),
                      ("dal 6/12 (solo controllo)", [g for g in G if g["t"] >= TAGLIO])):
        ci, rip = intervalli(sel), precisione(sel, ripeso(sel, Z)) if nome == "tutto" else {}
        print(f"\n== {nome}: {len(sel)} schede giudicate")
        for c, (p, e, n) in sorted(precisione(sel).items()):
            dich = S.SICUREZZA.get(c, ("", None))[1]
            print(f"   {c:15} giuste {100 * p:3.0f}% [{100 * ci[c][0]:.0f}-{100 * ci[c][1]:.0f}] n~{n:.0f}"
                  + (f"  lettura esatta {100 * e:.0f}%" if c == "assegnata" else "")
                  + (f"  ripesato {100 * rip[c][0]:.0f}%" if c in rip else "") + (f"  dichiarato {dich}%" if dich else ""))
