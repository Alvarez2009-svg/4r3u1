#!/usr/bin/env python3
"""Risposte giuste ricavate dai dati grezzi, senza usare build(): servono a controllare gli esiti del registro.

Due riferimenti indipendenti tra loro:
  ORARIO  una scheda e una chiamata nuove -> la scheda ha l'orario di "oggi".aggiornato_alle. Se l'orario di "in corso"
          (chiamata piu' recente tra gli interventi aperti) e' precedente, la scheda non ha un mezzo; se e' uguale, ce l'ha.
  MOTIVO  scheda di un motivo che non ha interventi in corso ne' altre schede nei 90 minuti prima: ha un mezzo dalla
          prima lettura in cui quel motivo compare tra gli interventi in corso.
Dove si possono confrontare danno la stessa risposta (vedi confronto_riferimenti)."""
import csv
import glob
import math
import os
import random
from collections import Counter, defaultdict
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
MIN = timedelta(minutes=1)
MOTIVI = ["medico_acuto", "caduta", "evento_violento", "incidente_stradale", "incidente_acqua", "incidente_montano",
          "incidente_speleo", "infortunio", "intossicazione", "animali", "calamita_naturale", "evento_massa",
          "soccorso_persona", "non_noto", "altri_motivi"]
CIECHI = ("caduta", "evento_violento", "intossicazione", "infortunio", "soccorso_persona", "incidente_stradale")


def wilson(k, n):
    """Intervallo di confidenza al 95% di una proporzione."""
    if not n:
        return 0.0, 1.0
    z, p = 1.96, k / n
    d = 1 + z * z / n
    c, h = (p + z * z / 2 / n) / d, z * math.sqrt(p * (1 - p) / n + z * z / 4 / n / n) / d
    return max(0.0, c - h), min(1.0, c + h)


def perc(k, n):
    lo, hi = wilson(k, n)
    return f"{100 * k / max(n, 1):.0f}% [{100 * lo:.0f}-{100 * hi:.0f}] n={n}"


def _num(v):
    return int(v) if v not in (None, "") else None


def _leggi(tipo):
    out = defaultdict(dict)
    for p in sorted(glob.glob(os.path.join(DATA, tipo, "*.csv"))):
        with open(p, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                t = datetime.fromisoformat(r["snapshot"])
                d = {k: _num(r.get(k)) for k in ["missioni", "totale_missioni", "soccorsi", "msb"] + MOTIVI}
                d["day"], d["agg"] = r["day_data"], r["aggiornato_alle"]
                out[t][r["aat"]] = d
    return out


def ora(hhmm, t):
    if not hhmm:
        return None
    x = t.replace(hour=int(hhmm[:2]), minute=int(hhmm[3:5]), second=0)
    return x - timedelta(days=1) if x > t + 3 * MIN else x


def serie():
    """{zona: [(lettura, oggi, in corso, orario oggi, orario in corso)]}; una zona assente da "in corso" vale zero."""
    inc, ogg = _leggi("in_corso"), _leggi("oggi")
    zone, out = sorted({a for s in inc.values() for a in s}), {}
    for a in zone:
        righe = []
        for t in sorted(set(inc) | set(ogg)):
            o, i = ogg.get(t, {}).get(a), inc.get(t, {}).get(a)
            if i is None and o is not None and t in inc:
                i = {**{k: 0 for k in o if k not in ("day", "agg")}, "day": o["day"], "agg": ""}
            righe.append((t, o, i, ora(o["agg"], t) if o else None, ora(i["agg"], t) if i else None))
        out[a] = righe
    return out


def _coppia(x, y):
    o0, o1 = x[1], y[1]
    return bool(o0 and o1 and x[2] and y[2] and o0["day"] and o0["day"] == o1["day"] and y[0] - x[0] <= 15 * MIN
                and None not in (o0["soccorsi"], o1["soccorsi"], o0["totale_missioni"], o1["totale_missioni"]))


def rif_orario(Z, ore=3, buco=25):
    """{(zona, lettura, orario di chiamata): (esito, ultima lettura senza, prima lettura con)}; esito: "subito", "dopo",
    "mai" (certamente senza mezzo per almeno 30') o None se un intervento piu' recente la nasconde troppo a lungo."""
    out = {}
    for a, L in Z.items():
        for k in range(1, len(L)):
            if not _coppia(L[k - 1], L[k]):
                continue
            o0, o1, T0, T1 = L[k - 1][1], L[k][1], L[k - 1][3], L[k][3]
            if o1["soccorsi"] - o0["soccorsi"] != 1 or o1["totale_missioni"] - o0["totale_missioni"] != 1:
                continue
            if not T1 or (T0 and T1 <= T0):
                continue
            dopo = L[k + 1] if k + 1 < len(L) else None
            if dopo and dopo[3] == T1 and dopo[1] and (dopo[1]["soccorsi"] or 0) > o1["soccorsi"]:
                continue                                  # un'altra chiamata nello stesso minuto
            t1, senza, esito = L[k][0], None, None
            for t, o, i, _, Ti in L[k:]:
                if t > t1 + timedelta(hours=ore):
                    break
                if i is None:
                    continue
                if Ti == T1:
                    esito = ("subito" if t == t1 else "dopo", senza, t)
                    break
                if Ti is None or Ti < T1:
                    if senza and t - senza > buco * MIN:
                        break
                    senza = t
            if not esito and senza and senza - t1 >= 30 * MIN:
                esito = ("mai", senza, None)
            out[(a, t1, T1)] = esito
    return out


def rischio(Z, dal=None):
    """{passo di 5': (schede che ricevono un mezzo, schede certamente senza mezzo alla lettura prima)}, dalla lettura in cui
    la scheda compare. Solo passaggi visibili: una scheda nascosta esce dal conto senza dire come e' finita. Fuori Milano."""
    out = defaultdict(lambda: [0, 0])
    pos = {a: {x[0]: i for i, x in enumerate(L)} for a, L in Z.items()}
    for (a, t1, T) in rif_orario(Z):
        if a == "MILANO" or (dal and t1 < dal):
            continue
        L, i = Z[a], pos[a][t1]
        while i + 1 < len(L) and L[i + 1][0] - t1 <= 125 * MIN:
            p, q = L[i], L[i + 1]
            if p[2] is None or q[2] is None or (p[4] and p[4] >= T) or (q[4] and q[4] > T):
                break
            c = out[int((q[0] - t1) / MIN + 2) // 5]
            c[1] += 1
            c[0] += q[4] == T
            if q[4] == T:
                break
            i += 1
    return dict(out)


def rif_motivo(Z, motivi=CIECHI, prima=90, minimo=45):
    """[(zona, lettura, motivo, schede nuove, chiamate nuove, esito, ultima senza, prima con)]"""
    out = []
    for a, L in Z.items():
        ultima = {}
        for k in range(1, len(L)):
            t1 = L[k][0]
            if not _coppia(L[k - 1], L[k]):
                ultima.update({m: t1 for m in motivi})
                continue
            o0, i0, o1 = L[k - 1][1], L[k - 1][2], L[k][1]
            for m in motivi:
                d = (o1[m] or 0) - (o0[m] or 0)
                if not d:
                    continue
                pr, ultima[m] = ultima.get(m, t1), t1
                if d != 1 or t1 - pr < prima * MIN or (i0[m] or 0):
                    continue
                senza, con = None, None
                for t, o, i, _, _ in L[k:]:
                    if t > t1 + 90 * MIN or i is None or o is None or o["day"] != o1["day"] or (o[m] or 0) != (o1[m] or 0):
                        break
                    if i[m]:
                        con = t
                        break
                    senza = t
                esito = "subito" if con == t1 else "dopo" if con else "mai" if senza and senza - t1 >= minimo * MIN else None
                if esito:
                    out.append((a, t1, m, o1["totale_missioni"] - o0["totale_missioni"], o1["soccorsi"] - o0["soccorsi"],
                                esito, senza, con))
    return out


def durata_media(E):
    """Durata media da [(minuti, 1 se finito / 0 se perso di vista)] (Kaplan-Meier)."""
    E, vivi, prima, media, i = sorted(E), 1.0, 0.0, 0.0, 0
    while i < len(E):
        t, a_rischio, finiti = E[i][0], len(E) - i, 0
        media += vivi * (t - prima)
        prima = t
        while i < len(E) and E[i][0] == t:
            finiti += E[i][1]
            i += 1
        vivi *= 1 - finiti / a_rischio
    return media


def quota_da_durate(Z, dal=None, prove=100):
    """% di schede mai aperte fuori Milano, senza orario e senza mezzi: per ogni motivo, interventi aperti = tempo totale
    di interventi in corso / durata media di un intervento (misurata quando il motivo ne ha uno solo).
    Restituisce {"tutti" o "senza malori": (stima, minimo, massimo al 95%)}, ricampionando i giorni."""
    dur, tempo, schede = (defaultdict(lambda: defaultdict(list)), defaultdict(lambda: defaultdict(float)),
                          defaultdict(Counter))
    for a, L in Z.items():
        if a == "MILANO":
            continue
        inizio = {}
        for x, y in zip(L, L[1:]):
            buco = not (x[2] and y[2]) or y[0] - x[0] > 15 * MIN
            for m in MOTIVI:
                if buco:
                    if m in inizio:
                        t = inizio.pop(m)
                        dur[m][t.date()].append(((x[0] - t) / MIN, 0))
                    continue
                i0, i1 = x[2][m] or 0, y[2][m] or 0
                if m not in inizio:
                    if i0 == 0 and i1 == 1:
                        inizio[m] = y[0]
                elif i1 != 1:
                    t = inizio.pop(m)
                    dur[m][t.date()].append(((y[0] - t) / MIN, int(i1 == 0)))
            if _coppia(x, y):
                g = y[0].date()
                for m in MOTIVI:
                    tempo[m][g] += (y[0] - x[0]) / MIN * ((x[2][m] or 0) + (y[2][m] or 0)) / 2
                    schede[m][g] += (y[1][m] or 0) - (x[1][m] or 0)
    usati = [m for m in MOTIVI if sum(schede[m].values()) >= 900]
    giorni = sorted({g for m in usati for g in tempo[m]})
    conta = [g for g in giorni if not dal or g >= dal.date()]

    def stima(gd, gt, motivi):
        n = sum(schede[m][g] for m in motivi for g in gt)
        ap = sum(sum(tempo[m][g] for g in gt) / durata_media([e for g in gd for e in dur[m].get(g, ())]) for m in motivi)
        return 100 * (1 - ap / n)
    rnd, out = random.Random(3), {}
    for nome, mm in (("tutti", usati), ("senza malori", [m for m in usati if m != "medico_acuto"])):
        v = sorted(stima([rnd.choice(giorni) for _ in giorni], [rnd.choice(conta) for _ in conta], mm) for _ in range(prove))
        out[nome] = (stima(giorni, conta, mm), v[prove * 25 // 1000], v[-1 - prove * 25 // 1000])
    return out


def mai_per_posizione(Z):
    """Schede senza mezzo alla prima lettura che non lo ricevono mai (motivi rari, fuori Milano):
    {"sola o ultima": (quota, n), "non ultima": (quota, n)}. L'orario riconosce solo le prime."""
    per = {(a, x[0]): x for a, L in Z.items() for x in L}
    c = {"sola o ultima": [0, 0], "non ultima": [0, 0]}
    for a, t1, _m, de, ds, esito, _s, _c in rif_motivo(Z):
        x = per[(a, t1)]
        if a == "MILANO" or esito == "subito" or ds != de or not x[3]:
            continue
        if de == 1:
            k = "sola o ultima"
        elif x[4] == x[3]:           # l'ultima chiamata ha gia' un mezzo e questa scheda no: non e' l'ultima
            k = "non ultima"
        else:
            continue
        c[k][1] += 1
        c[k][0] += esito == "mai"
    return c


def confronto_riferimenti(Z):
    """Accordo tra i due riferimenti dove rispondono entrambi (una sola scheda nuova, fuori Milano)."""
    O, c = rif_orario(Z), Counter()
    per = {(a, t): v for (a, t, _T), v in O.items() if v and a != "MILANO"}
    for a, t1, m, de, ds, esito, senza, con in rif_motivo(Z):
        v = per.get((a, t1))
        if de == 1 and v:
            c[(v[0], esito)] += 1
    return c
