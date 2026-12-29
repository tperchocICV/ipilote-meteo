"""Années antérieures à la collecte courante, tirées des archives quotidiennes libres de Météo-France.

passe/DD.json.gz      séries depuis 2000 des postes encore en service : pluie, minimale, maximale, en dixièmes
normales/DD.json.gz   moyennes 1991-2020 de chaque jour de l'année, poste par poste

Une normale demande 24 années sur 30, chacune complète à 95 % (règle des 80 % d'années de l'OMM). Rien n'est estimé.
Ces fichiers ne bougent pas : ils se refont une fois par an, ou quand la version change.
"""
import csv, gzip, io
from datetime import date, timedelta

VERSION, DEBUT, REF = 1, 2000, (1991, 2020)
VARS = ('RR', 'TN', 'TX')
JOURS = [(date(2000, 1, 1) + timedelta(k)).strftime('%m%d') for k in range(366)]
RANG = {j: k for k, j in enumerate(JOURS)}


def lire_archive(b, ouverts, fin, nombre, ident, S):
    """Range les valeurs par poste, année et jour. Une ligne illisible est passée."""
    with gzip.open(io.BytesIO(b), 'rt', encoding='utf-8', errors='replace') as f:
        r = csv.reader(f, delimiter=';'); h = {k.strip().upper(): i for i, k in enumerate(next(r))}
        if not {'NUM_POSTE', 'AAAAMMJJ', 'RR'} <= set(h): return False
        kp, kd, cols, mini = h['NUM_POSTE'], h['AAAAMMJJ'], [(n, h[v]) for n, v in enumerate(VARS) if v in h], min(DEBUT, REF[0])
        for l in r:
            try: d = l[kd].strip(); a = int(d[:4]); k = RANG[d[4:8]]
            except (IndexError, ValueError, KeyError): continue
            if a < mini or a > fin: continue
            i = ident(l[kp])
            if i not in ouverts: continue
            for n, c in cols:
                x = nombre(l[c]) if c < len(l) else None
                if x is not None: S.setdefault(i, {}).setdefault(a, [[None] * 366 for _ in VARS])[n][k] = round(10 * x)
    return True


def bissextile(a): return a % 4 == 0 and (a % 100 != 0 or a % 400 == 0)


def complete(T, a):
    n = 366 if bissextile(a) else 365; return sum(v is not None for v in T) >= .95 * n


def normales(Y):
    """Moyennes par jour de l'année. Degrés-jours base 10 et jours à plus de 35 °C demandent les deux extrêmes."""
    A, o = [a for a in Y if REF[0] <= a <= REF[1]], {}
    def moy(ans, f):
        R = []
        for k in range(366):
            V = [x for a in ans if (x := f(Y[a], k)) is not None]; R.append(round(sum(V) / len(V), 2) if V else None)
        return R
    rr = [a for a in A if complete(Y[a][0], a)]
    if len(rr) >= 24: o['rr'] = moy(rr, lambda y, k: None if y[0][k] is None else y[0][k] / 10); o['ans_rr'] = len(rr)
    t = [a for a in A if complete(Y[a][1], a) and complete(Y[a][2], a)]
    if len(t) >= 24:
        o['tn'] = moy(t, lambda y, k: None if y[1][k] is None else y[1][k] / 10); o['tx'] = moy(t, lambda y, k: None if y[2][k] is None else y[2][k] / 10)
        o['dj'] = moy(t, lambda y, k: None if y[1][k] is None or y[2][k] is None else max(0, (y[1][k] + y[2][k]) / 20 - 10))
        o['c35'] = moy(t, lambda y, k: None if y[2][k] is None else float(y[2][k] > 350)); o['ans_t'] = len(t)
    return o


def suite(Y, n, a0, a1):
    """Une seule liste de a0 à a1, 29 février compris les années bissextiles ; rien si la mesure n'existe pas."""
    L = []
    for a in range(a0, a1 + 1):
        T = Y[a][n] if a in Y else [None] * 366; L += T if bissextile(a) else T[:59] + T[60:]
    return L if any(v is not None for v in L) else None


def construire(dept, P, fin, archives, nombre, ident):
    """P : postes en service. archives : contenus des fichiers, du plus ancien au plus récent. Rend (passe, normales) ou None."""
    S, vu = {}, False
    for b in archives: vu = lire_archive(b, P, fin, nombre, ident, S) or vu
    if not vu or not S: return None
    a1, pas, nor = max(a for Y in S.values() for a in Y), {}, {}
    for i, Y in sorted(S.items()):
        ident_ = {k: P[i][k] for k in ('nom', 'lat', 'lon', 'alt')}; R = [a for a in Y if a >= DEBUT]
        if R:
            a0 = min(R); s = {v.lower(): L for n, v in enumerate(VARS) if (L := suite(Y, n, a0, a1))}
            if s: pas[i] = {**ident_, 'a0': a0, **s}
        n = normales(Y)
        if n: nor[i] = {**ident_, **n}
    return {'v': VERSION, 'dept': dept, 'a1': a1, 'postes': pas}, {'v': VERSION, 'dept': dept, 'periode': list(REF), 'postes': nor}
