#!/usr/bin/env python3
"""Collecte météo ICV : une exécution = une mise à jour complète des fichiers publiés.

Sources, par ordre de confiance :
  1. QUOT  fichiers quotidiens libres de Météo-France (contrôlés, environ 2 jours de retard)
  2. DPClim  historique quotidien des postes absents de QUOT, dont les SPC (clé)
  3. DPPaquetObs  relevés horaires des 24 dernières heures, SPC compris (clé)
  4. HOR   fichiers horaires libres, pour les jours que QUOT n'a pas encore

Les jours tirés des sources 3 et 4 portent « p »: 1 (provisoire). QUOT les remplace dès qu'il les publie.
Journée de pluie : 06 h UTC le jour J à 06 h UTC le lendemain, comme Météo-France. Une pluie n'est donnée que
si les 24 heures sont là : une heure manquante laisse la valeur vide, jamais 0.

Python 3 sans dépendance. Sans clé, seules les sources 1 et 4 servent.
"""
import csv, gzip, io, json, os, sys, time, math, urllib.request, urllib.parse, urllib.error
from datetime import date, datetime, timedelta, timezone
import passe

ICI = os.path.dirname(os.path.abspath(__file__))
CONF = json.load(open(os.path.join(ICI, 'reglages.json'), encoding='utf-8'))
DEPTS = CONF['departements']
SORTIE = os.environ.get('COLLECTE_SORTIE', os.path.join(ICI, 'public'))
LIBRE = os.environ.get('COLLECTE_LIBRE', 'https://meteofrance.s3.sbg.io.cloud.ovh.net/data/synchro_ftp/BASE')
API = os.environ.get('COLLECTE_API', 'https://public-api.meteofrance.fr/public')
CLE = os.environ.get('METEOFRANCE_API_KEY', '').strip()
MAINTENANT = datetime.fromisoformat(os.environ['COLLECTE_HEURE']) if os.environ.get('COLLECTE_HEURE') else datetime.now(timezone.utc).replace(tzinfo=None)
MESURES = ('RR', 'TN', 'TX', 'TM', 'UN', 'UX', 'FFM', 'GLOT')
CADENCE = float(os.environ.get('COLLECTE_CADENCE', '1.25'))   # quota Météo-France : 50 appels par minute
journal, erreurs = [], []


def dire(t):
    journal.append(t); print(t, flush=True)


def rate(t):
    erreurs.append(t); print('ÉCHEC', t, flush=True)


# ---------- réseau ----------
_dernier = [0.0]

def lire(url, cle=False, essais=3, attente=float(os.environ.get('COLLECTE_ATTENTE', '5'))):
    """(code, contenu, type). Ne lève jamais ; la clé n'apparaît dans aucun message."""
    for i in range(essais):
        if cle:
            time.sleep(max(0, _dernier[0] + CADENCE - time.time())); _dernier[0] = time.time()
        try:
            r = urllib.request.Request(url, headers={'apikey': CLE, 'Accept': '*/*'} if cle else {'User-Agent': 'collecte-icv'})
            with urllib.request.urlopen(r, timeout=120) as f:
                return f.status, f.read(), f.headers.get('Content-Type', '')
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or i == essais - 1:
                return e.code, e.read()[:400], ''
        except Exception as e:
            if i == essais - 1:
                return 0, str(type(e).__name__).encode(), ''
        time.sleep(attente * (i + 1))
    return 0, b'', ''


def lots():
    a = MAINTENANT.year
    return [f'{a-1}-{a}', f'{a}-{a+1}', f'{a-2}-{a-1}']


def fichier_libre(jeu, dept, suffixe=''):
    """Le fichier « latest » garde le nom de l'année passée quelque temps après le 1er janvier."""
    c = 0
    for l in lots():
        c, b, _ = lire(f'{LIBRE}/{jeu}/{jeu[0]}_{dept}_latest-{l}{suffixe}.csv.gz')
        if c == 200:
            return b
        if c not in (403, 404):      # panne, pas un changement de nom : inutile d'essayer les autres années
            break
    rate(f'{jeu} {dept}{suffixe} : réponse {c}')
    return None


def nombre(v):
    v = (v or '').strip().replace(',', '.')
    if not v or v.lower() in ('mq', 'na', 'nan'):
        return None
    try:
        x = float(v); return x if math.isfinite(x) else None
    except ValueError:
        return None


def ident(v):
    v = str(v or '').strip(); return v.zfill(8) if v.isdigit() else v


# ---------- 1. quotidien libre ----------
def quotidien(dept, postes):
    depuis, vu = f'{MAINTENANT.year-1}0101', False
    for suf in ('_RR-T-Vent', '_autres-parametres'):
        b = fichier_libre('QUOT', dept, suf)
        if not b:
            continue
        with gzip.open(io.BytesIO(b), 'rt', encoding='utf-8', errors='replace') as f:
            r = csv.reader(f, delimiter=';'); h = {k.strip().upper(): i for i, k in enumerate(next(r))}
            if not {'NUM_POSTE', 'AAAAMMJJ'} <= set(h):
                rate(f'QUOT {dept}{suf} : colonnes inattendues'); continue
            cols = [(m, h[m]) for m in MESURES if m in h]
            for l in r:
                d = l[h['AAAAMMJJ']].strip()
                if d < depuis:
                    continue
                o = {m: x for m, i in cols if (x := nombre(l[i])) is not None}
                if not o:
                    continue
                i = ident(l[h['NUM_POSTE']])
                p = postes.setdefault(i, {'id': i, 'nom': l[h['NOM_USUEL']].strip(), 'lat': nombre(l[h['LAT']]), 'lon': nombre(l[h['LON']]), 'alt': nombre(l[h['ALTI']]) or 0, 'src': 'quot', 'j': {}})
                p['j'].setdefault(f'{d[:4]}-{d[4:6]}-{d[6:8]}', {}).update(o)
                vu = True
    return vu


# ---------- relevés horaires ----------
def ajouter_heure(H, i, t, v):
    """Fusion champ par champ : un relevé tardif et vide n'efface jamais une mesure acquise."""
    c = H.setdefault(i, {}).setdefault(t.strftime('%Y%m%d%H'), {})
    for k, x in v.items():
        if x is not None:
            c[k] = round(x, 2)


def horaire_libre(dept, H):
    b = fichier_libre('HOR', dept)
    if not b:
        return
    mini = (MAINTENANT - timedelta(days=6)).strftime('%Y%m%d%H')
    with gzip.open(io.BytesIO(b), 'rt', encoding='utf-8', errors='replace') as f:
        r = csv.reader(f, delimiter=';'); h = {k.strip().upper(): i for i, k in enumerate(next(r))}
        if not {'NUM_POSTE', 'AAAAMMJJHH', 'RR1'} <= set(h):
            return rate(f'HOR {dept} : colonnes inattendues')
        g = lambda l, k: nombre(l[h[k]]) if k in h else None
        for l in r:
            d = l[h['AAAAMMJJHH']].strip()
            if d < mini:
                continue
            ajouter_heure(H, ident(l[h['NUM_POSTE']]), datetime.strptime(d, '%Y%m%d%H'), {'r': g(l, 'RR1'), 't': g(l, 'T'), 'n': g(l, 'TN'), 'x': g(l, 'TX'), 'u': g(l, 'U'), 'f': g(l, 'FF')})


def paquet(dept, H, lieux):
    for code in dict.fromkeys((dept, dept.lstrip('0'))):      # 07 ou 7 : les deux formes se rencontrent
        c, b, _ = lire(f'{API}/DPPaquetObs/v1/paquet/horaire?' + urllib.parse.urlencode({'id-departement': code, 'format': 'csv'}), cle=True)
        if c not in (204, 400, 404): break
    if c != 200:
        return rate(f'DPPaquetObs {dept} : réponse {c}')
    n, K = 0, lambda x: x - 273.15 if x is not None and x > 150 else x
    for l in csv.DictReader(io.StringIO(b.decode('utf-8-sig', 'replace')), delimiter=';'):
        i, s = ident(l.get('geo_id_insee')), ''.join(q for q in (l.get('validity_time') or l.get('reference_time') or '') if q.isdigit())
        if not i or len(s) < 10 or (len(s) >= 12 and s[10:12] != '00'):
            continue
        ajouter_heure(H, i, datetime.strptime(s[:10], '%Y%m%d%H'), {'r': nombre(l.get('rr1')), 't': K(nombre(l.get('t'))), 'n': K(nombre(l.get('tn'))), 'x': K(nombre(l.get('tx'))), 'u': nombre(l.get('u')), 'f': nombre(l.get('ff'))}); n += 1
        if nombre(l.get('lat')) is not None:
            lieux.setdefault(i, {}).update(lat=nombre(l.get('lat')), lon=nombre(l.get('lon')))
    if not n:
        rate(f'DPPaquetObs {dept} : aucun relevé lisible')


def journee(h, d):
    """Journée climatologique tirée des relevés horaires. Extrêmes acceptés à partir de 22 valeurs sur 24."""
    d0 = datetime(d.year, d.month, d.day); val = lambda a, k: [h[t][k] for t in a if t in h and k in h[t]]
    pl = [(d0 + timedelta(hours=q)).strftime('%Y%m%d%H') for q in range(7, 31)]      # 06 h → 06 h
    nu = [(d0 + timedelta(hours=q)).strftime('%Y%m%d%H') for q in range(-5, 19)]     # 18 h → 18 h
    ci = [(d0 + timedelta(hours=q)).strftime('%Y%m%d%H') for q in range(1, 25)]      # 00 h → 00 h
    o, r = {}, val(pl, 'r')
    if len(r) == 24: o['RR'] = round(sum(r), 1)
    n = val(nu, 'n'); n = n if len(n) >= 22 else val(nu, 't')
    if len(n) >= 22: o['TN'] = round(min(n), 1)
    x = val(pl, 'x'); x = x if len(x) >= 22 else val(pl, 't')
    if len(x) >= 22: o['TX'] = round(max(x), 1)
    t, u, f = val(ci, 't'), val(ci, 'u'), val(ci, 'f')
    if len(t) >= 22: o['TM'] = round(sum(t) / len(t), 1)
    if len(u) >= 22: o.update(UN=min(u), UX=max(u))
    if len(f) >= 22: o['FFM'] = round(sum(f) / len(f), 1)
    return o


# ---------- 2. historique DPClim des postes absents de QUOT ----------
def liste_postes(dept, lieux):
    c, b, _ = lire(f'{API}/DPClim/v1/liste-stations/quotidienne?' + urllib.parse.urlencode({'id-departement': dept}), cle=True)
    if c != 200:
        rate(f'DPClim liste {dept} : réponse {c}'); return []
    L = []
    for s in json.loads(b):
        if s.get('posteOuvert') and s.get('postePublic'):
            i = ident(s['id']); L.append(i); lieux.setdefault(i, {}).update(nom=s.get('nom', ''), lat=float(s['lat']), lon=float(s['lon']), alt=float(s.get('alt') or 0))
    return L


def trouve_id(x):
    if isinstance(x, dict):
        for v in x.values():
            if (r := trouve_id(v)): return r
    return str(x) if isinstance(x, (int, str)) and str(x).strip().isdigit() else None


def rattraper(ids, arch):
    """Un nombre borné de commandes par passage : l'historique se remplit en quelques nuits, puis s'entretient."""
    a, faites, cmd = MAINTENANT.year, arch.setdefault('_faites', {}), []
    # Constaté en décembre 2026 : le service temps réel ne livre aucun poste SPC. L'historique est leur seule source,
    # il est donc redemandé chaque jour pour les postes vivants, chaque semaine pour les autres.
    hier = (MAINTENANT - timedelta(days=1)).date()
    der = {i: max(v, default='') for i, v in arch.items() if i != '_faites'}
    vif = lambda i: der.get(i, '') >= (MAINTENANT - timedelta(days=45)).date().isoformat()
    ids = sorted(ids, key=lambda i: (not vif(i), i))
    for an in (a, a - 1):
        for i in ids:
            fin = min(date(an, 12, 31), hier); deja = faites.get(f'{i}_{an}')
            if fin < date(an, 1, 1): continue
            # année close : relue une fois après le 20 janvier
            if deja:
                le = datetime.fromisoformat(deja['le'])
                if an < a and le >= datetime(an + 1, 1, 20): continue          # année close et relue après coup
                if (MAINTENANT - le).total_seconds() < (20 * 3600 if vif(i) and an == a else 7 * 86400): continue
            cmd.append((i, an, date(an, 1, 1) if not deja or deja.get('vide') else max(date(an, 1, 1), min(date.fromisoformat(deja['fin']), fin) - timedelta(days=20)), fin))
    reste = max(0, len(cmd) - CONF['commandes_par_passage']); att = []
    for i, an, d0, d1 in cmd[:CONF['commandes_par_passage']]:
        c, b, _ = lire(f'{API}/DPClim/v1/commande-station/quotidienne?' + urllib.parse.urlencode({'id-station': i, 'date-deb-periode': f'{d0}T00:00:00Z', 'date-fin-periode': f'{d1}T00:00:00Z'}), cle=True)
        n = None
        if c in (200, 201, 202):
            try: n = trouve_id(json.loads(b))
            except ValueError: n = b.decode().strip().strip('"')
        if n: att.append((n, i, an, d1))
        elif c == 404: faites[f'{i}_{an}'] = {'fin': str(d1), 'le': MAINTENANT.isoformat(), 'vide': 1}
        elif c in (401, 403): rate(f'DPClim : clé refusée ({c})'); return reste + len(cmd)
    ok = 0
    for tour in range(6):
        encore = []
        for x in att:
            n, i, an, d1 = x; c, b, _ = lire(f'{API}/DPClim/v1/commande/fichier?' + urllib.parse.urlencode({'id-cmde': n}), cle=True)
            if c in (200, 201) and b.strip() and b[:1] != b'{':
                p = arch.setdefault(i, {}); ok += 1
                for l in csv.DictReader(io.StringIO(b.decode('utf-8-sig', 'replace')), delimiter=';'):
                    s = (l.get('DATE') or '').replace('-', ''); o = {m: v for m in MESURES if (v := nombre(l.get(m))) is not None}
                    if len(s) >= 8 and o: p[f'{s[:4]}-{s[4:6]}-{s[6:8]}'] = o
                faites[f'{i}_{an}'] = {'fin': str(d1), 'le': MAINTENANT.isoformat()}
            elif c in (204, 200, 201, 202): encore.append(x)
            elif c in (404, 410, 500): faites[f'{i}_{an}'] = {'fin': str(d1), 'le': MAINTENANT.isoformat(), 'vide': 1}
        att = encore
        if not att: break
        time.sleep(10 * CADENCE)
    if cmd: dire(f'DPClim : {ok} séries reçues, {len(att)} encore en attente, {reste} à demander aux prochains passages')
    return reste + len(att)


# ---------- contrôle ----------
def km(a, b):
    return math.hypot((a['lat'] - b['lat']) * 111.3, (a['lon'] - b['lon']) * 111.3 * math.cos(math.radians(a['lat'])))


def controler(P):
    """Pluviomètre à sec ou bouché : cumul de 45 jours très loin des trois voisins. Signalé, pas effacé."""
    ref = max((d for p in P.values() for d in p['j']), default=None)
    if not ref: return
    j = [(date.fromisoformat(ref) - timedelta(days=k)).isoformat() for k in range(1, 46)]; T = []
    for p in P.values():
        v = [p['j'][d]['RR'] for d in j if 'RR' in p['j'].get(d, {})]; p.pop('suspect', None)
        if len(v) >= 36 and p.get('lat') is not None: T.append((p, sum(v) * len(j) / len(v)))
    for p, s in T:
        w = sorted((km(p, q), c) for q, c in T if q is not p)[:3]
        if len(w) == 3 and w[2][0] < 40:
            m = sorted(c for _, c in w)[1]
            if m >= 40 and s < .2 * m: p['suspect'] = f'{s:.0f} mm en 45 jours, {m:.0f} mm chez ses voisins'
            elif s >= 60 and m >= 10 and s > 5 * m: p['suspect'] = f'{s:.0f} mm en 45 jours, {m:.0f} mm chez ses voisins'


def alertes(P):
    A, S, hier = [], CONF['alertes'], (MAINTENANT - timedelta(hours=6)).date() - timedelta(days=1)
    for p in P.values():
        if p.get('suspect'): A.append({'type': 'suspect', 'poste': p['nom'], 'id': p['id'], 'texte': p['suspect']}); continue
        der = max(p['j'], default=None)
        for k in range(3):
            d = (hier - timedelta(days=k)).isoformat(); o = p['j'].get(d, {})
            if o.get('RR', 0) >= S['pluie_mm']: A.append({'type': 'pluie', 'date': d, 'valeur': o['RR'], 'poste': p['nom'], 'id': p['id'], 'lat': p['lat'], 'lon': p['lon']})
            if o.get('TX', -99) > S['chaleur_c']: A.append({'type': 'chaleur', 'date': d, 'valeur': o['TX'], 'poste': p['nom'], 'id': p['id'], 'lat': p['lat'], 'lon': p['lon']})
        # des pluviomètres relevés à la main n'arrivent qu'une fois par mois : arrêtés un dernier jour du mois, ils ne sont pas en panne
        if der and (date.fromisoformat(der) + timedelta(days=1)).day != 1 and S['muet_jours'] < (hier - date.fromisoformat(der)).days <= 60: A.append({'type': 'muet', 'date': der, 'poste': p['nom'], 'id': p['id']})
    return sorted(A, key=lambda a: (a.get('date', ''), a.get('valeur', 0)), reverse=True)


# ---------- années antérieures ----------
def archives(dept, fin):
    """Le fichier d'archive change de nom chaque année (1950-2024, puis 1950-2025). S'il s'arrête trop tôt, le fichier courant complète."""
    for a in range(fin, fin - 3, -1):
        c, b, _ = lire(f'{LIBRE}/QUOT/Q_{dept}_previous-1950-{a}_RR-T-Vent.csv.gz')
        if c == 200:
            L = [b]
            if a < fin:
                for l in lots():
                    c, b, _ = lire(f'{LIBRE}/QUOT/Q_{dept}_latest-{l}_RR-T-Vent.csv.gz')
                    if c == 200: L.append(b); break
            return L
        if c not in (403, 404): return None
    return None


def annees(dept, P, suivi):
    """Une fois par an et par département. Un échec se dit, sans marquer la collecte du jour en échec ; nouvel essai trois jours plus tard."""
    fin, m = MAINTENANT.year - 2, suivi.get(dept, {}); la = all(os.path.exists(os.path.join(SORTIE, f'{k}/{dept}.json.gz')) for k in ('passe', 'normales'))
    if la and m.get('v') == passe.VERSION and m.get('a1', 0) >= fin: return
    if m.get('v') == passe.VERSION and (MAINTENANT - datetime.fromisoformat(m['le'])).total_seconds() < 3 * 86400: return
    n = {'v': passe.VERSION, 'le': MAINTENANT.isoformat(), 'a1': m.get('a1', 0) if la else 0}
    try:
        L = archives(dept, fin); R = passe.construire(dept, P, fin, L, nombre, ident) if L else None
        if R:
            ecrire(f'passe/{dept}.json.gz', R[0]); ecrire(f'normales/{dept}.json.gz', R[1]); n.update(a1=R[0]['a1'], postes=len(R[0]['postes']), normales=len(R[1]['postes']))
            dire(f"Années antérieures {dept} : {n['postes']} postes jusqu'à {n['a1']}, {n['normales']} avec une normale")
        else: dire(f'Années antérieures {dept} : archive non lue')
    except Exception as e: dire(f'Années antérieures {dept} : {type(e).__name__}')
    suivi[dept] = n


# ---------- écriture ----------
def ecrire(nom, o):
    f = os.path.join(SORTIE, nom); os.makedirs(os.path.dirname(f) or '.', exist_ok=True)
    t = json.dumps(o, ensure_ascii=False, separators=(',', ':')).encode()
    with open(f + '.tmp', 'wb') as g: g.write(gzip.compress(t, 9, mtime=0) if nom.endswith('.gz') else t)
    os.replace(f + '.tmp', f)


def relire(nom, defaut):
    f = os.path.join(SORTIE, nom)
    if not os.path.exists(f): return defaut
    with (gzip.open if nom.endswith('.gz') else open)(f, 'rb') as g: return json.loads(g.read())


def main():
    t0, mini = time.time(), f'{MAINTENANT.year-1}-01-01'; dire(f'Collecte du {MAINTENANT:%d/%m/%Y %H:%M} UTC, clé Météo-France {"présente" if CLE else "absente"}')
    mem = relire('memoire/heures.json.gz', {}); lieux = relire('memoire/lieux.json.gz', {}); arch = relire('memoire/historique.json.gz', {}); direct = relire('memoire/direct.json.gz', {})
    ancien = relire('etat.json', {}); resume, tous, reste, apres = {}, {}, 0, {}
    limite = (MAINTENANT - timedelta(days=9)).strftime('%Y%m%d%H'); mem = {i: k for i, h in mem.items() if (k := {t: v for t, v in h.items() if t >= limite})}
    for d in DEPTS:
        P = {}; frais = quotidien(d, P); H = {i: h for i, h in mem.items() if i.startswith(d)}
        if not frais:   # Météo-France muet : on garde les séries de la veille plutôt que de publier un trou
            P = {i: {**p, 'j': {k: o for k, o in p['j'].items() if not o.get('p')}} for i, p in relire(f'meteo/{d}.json.gz', {}).get('postes', {}).items() if p['src'] == 'quot'}
        horaire_libre(d, H); connus = []
        if CLE: paquet(d, H, lieux); connus = liste_postes(d, lieux)
        mem.update(H); apres[d] = (P, H, connus, frais)
    if CLE: reste = rattraper(sorted({i for P, H, c, _ in apres.values() for i in (*c, *H) if i not in P}), arch)
    for d, (P, H, connus, frais) in apres.items():
        for i in {*H, *(k for k in arch if k.startswith(d)), *(k for k in direct if k.startswith(d))} - set(P):
            l = lieux.get(i, {})
            if l.get('lat') is None: continue
            P[i] = {'id': i, 'nom': l.get('nom') or 'Poste ' + i, 'lat': l['lat'], 'lon': l['lon'], 'alt': l.get('alt') or 0, 'src': 'api', 'j': {k: dict(v) for k, v in arch.get(i, {}).items() if k >= mini}}
        for i, h in H.items():                                    # jours provisoires
            if i not in P: continue
            for k in range(1, 8):
                j = (MAINTENANT.date() - timedelta(days=k)); s = j.isoformat(); o = journee(h, j)
                if o and P[i]['src'] == 'api': direct.setdefault(i, {}).setdefault(s, {}).update(o)
                if o and s not in P[i]['j']: P[i]['j'][s] = {**o, 'p': 1}
        for i, v in direct.items():                               # jours SPC déjà captés, hors de la fenêtre horaire
            if i in P:
                for s, o in v.items():
                    if s >= mini: P[i]['j'].setdefault(s, {**o, 'p': 1})
        for p in P.values():   # un dernier jour provisoire sans pluie se lirait « sec » dans le bilan : il attend le passage suivant
            if sum('RR' in o for o in p['j'].values()) > .5 * len(p['j']):
                while p['j'] and (z := max(p['j'])) and p['j'][z].get('p') and 'RR' not in p['j'][z]: del p['j'][z]
        P = {i: p for i, p in P.items() if p['j'] and p['lat'] is not None}; tous.update(P); apres[d] = (P, frais)
    controler(tous); A = alertes(tous)
    for d, (P, frais) in apres.items():
        der = sorted(max(p['j']) for p in P.values()); med = der[len(der) // 2] if der else None
        if P: ecrire(f'meteo/{d}.json.gz', {'dept': d, 'genere': MAINTENANT.isoformat() + 'Z', 'postes': P})
        else: rate(f'{d} : aucun poste, fichier précédent conservé')
        resume[d] = {'postes': len(P), 'dont_api': sum(p['src'] == 'api' for p in P.values()), 'dernier': med, 'suspects': sum('suspect' in p for p in P.values()), 'frais': bool(frais)}
    suivi = relire('memoire/passe.json', {})
    for d, (P, _) in apres.items():
        if P: annees(d, {i: p for i, p in P.items() if p['src'] == 'quot'}, suivi)
    ecrire('memoire/passe.json', suivi)
    direct = {i: {s: o for s, o in v.items() if s >= mini} for i, v in direct.items()}
    ecrire('memoire/heures.json.gz', mem); ecrire('memoire/lieux.json.gz', lieux); ecrire('memoire/historique.json.gz', arch); ecrire('memoire/direct.json.gz', direct)
    if erreurs: A.insert(0, {'type': 'collecte', 'date': str(MAINTENANT.date()), 'texte': f'{len(erreurs)} source(s) en échec : ' + ' ; '.join(erreurs[:4])})
    ecrire('alertes.json', {'genere': MAINTENANT.isoformat() + 'Z', 'seuils': CONF['alertes'], 'alertes': A})
    ecrire('etat.json', {'genere': MAINTENANT.isoformat() + 'Z', 'cle': bool(CLE), 'departements': resume, 'passe': suivi, 'historique_restant': reste, 'erreurs': erreurs, 'duree_s': round(time.time() - t0), 'source': 'Météo-France, Licence Ouverte 2.0'})
    open(os.path.join(SORTIE, '.nojekyll'), 'w').close()
    dire(f'{len(tous)} postes, {len(A)} alertes, {len(erreurs)} échecs, {time.time()-t0:.0f} s')
    return 1 if erreurs else 0


if __name__ == '__main__':
    sys.exit(main())
