"""Faux Météo-France + nuits successives. Lancer : python3 essais/essai.py"""
import gzip, json, os, re, shutil, subprocess, sys, tempfile, threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = [datetime(2026, 7, 10, 6, 25)]; PANNE = set(); APPELS = []; CMD = {}; TROU = set()
DEP = ['84', '30', '13', '83', '26', '07', '34', '11', '66', '69', '71', '33', '24', '47', '16', '17']
Q = {d: [(f'{d}{k:03d}001', 44 + k * .05, 4.8 + k * .05) for k in range(1, 6)] for d in DEP}
S = {d: [(f'{d}900001', 44.1, 4.9)] for d in DEP}
def pluie(i, t):   # pluie horaire vraie, en dixièmes : orage de 06 h à 07 h le 9 juillet, à cheval sur la limite de journée
    if t == datetime(2026, 7, 9, 6): return 100
    if t == datetime(2026, 7, 9, 7): return 200
    if i == '84900001' and t == datetime(2026, 7, 9, 20): return 400
    if i == '84003001' and t.year == 2026: return 0          # pluviomètre bouché
    return 40 if t.hour == 3 and t.day % 3 == 0 else 0
def temp(i, t): return 25 + (17 if i == '84001001' and t.date() == datetime(2026, 7, 9).date() and t.hour == 15 else 0) - (10 if t.hour == 4 else 0)
def jour(i, d):
    h = [d + timedelta(hours=k) for k in range(7, 31)]; return sum(pluie(i, t) for t in h) / 10
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def rend(self, c, b=b'', t='text/csv'):
        self.send_response(c); self.send_header('Content-Type', t); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}; APPELS.append(self.path); n = NOW[0]
        for p in PANNE:
            if p in self.path: return self.rend(503)
        if m := re.search(r'/QUOT/Q_(\d+)_latest-2025-2026_(.+)\.csv', u.path):
            L = ['NUM_POSTE;NOM_USUEL;LAT;LON;ALTI;AAAAMMJJ;' + ('RR;QRR;TN;TX;TM;FFM' if m[2][0] == 'R' else 'UN;UX;GLOT')]
            for i, la, lo in Q[m[1]]:
                d = datetime(2024, 12, 1)
                while d.date() <= (n - timedelta(days=2)).date():
                    L.append(f'{i};P{i};{la};{lo};50;{d:%Y%m%d};' + (f'{jour(i,d)};1;15.0;25.0;20;2' if m[2][0] == 'R' else '40;90;2500')); d += timedelta(days=1)
            return self.rend(200, gzip.compress('\n'.join(L).encode()))
        if m := re.search(r'/QUOT/Q_(\d+)_previous-1950-2024_RR-T-Vent\.csv', u.path):
            L = ['NUM_POSTE;NOM_USUEL;LAT;LON;ALTI;AAAAMMJJ;RR;QRR;TN;QTN;TX;QTX;FFM']
            for i, d0 in ((f'{m[1]}001001', 1990), (f'{m[1]}002001', 2005), (f'{m[1]}999001', 1990)):      # longue série, série courte, poste fermé
                d = datetime(d0, 1, 1)
                while d.year < 2025:
                    if not (i.endswith('001001') and d.year in (1995, 1996) and d.month < 4): L.append(f'{i};P;44;4;50;{d:%Y%m%d};{2.5 if d.day == 1 else 0};1;{10};1;{36 if (d.month, d.day) == (7, 14) else 20};1;2')
                    d += timedelta(days=1)
            return self.rend(200, gzip.compress('\n'.join(L).encode()))
        if m := re.search(r'/HOR/H_(\d+)_latest-2025-2026\.csv', u.path):
            L = ['NUM_POSTE;NOM_USUEL;LAT;LON;ALTI;AAAAMMJJHH;RR1;T;TN;TX;U;FF']; f = n.replace(minute=0) - timedelta(hours=1)
            for i, la, lo in Q[m[1]]:
                for k in range(24 * 12):
                    t = f - timedelta(hours=k)
                    if t in TROU and i == '30001001': continue
                    L.append(f'{i};P;{la};{lo};50;{t:%Y%m%d%H};{pluie(i,t)/10};{temp(i,t)};;;50;2')
            return self.rend(200, gzip.compress('\n'.join(L).encode()))
        if '/public/' in u.path or 'DPClim' in u.path or 'DPPaquet' in u.path:
            if self.headers.get('apikey') != 'CLE-SECRETE': return self.rend(401)
        if 'paquet/horaire' in u.path:
            d = q['id-departement']; L = ['lat;lon;geo_id_insee;reference_time;insert_time;validity_time;t;td;tx;tn;u;ux;un;ff;rr1']; f = n.replace(minute=0)
            for i, la, lo in Q[d] + S[d]:
                for k in range(24):
                    t = f - timedelta(hours=k); g = i in [x[0] for x in S[d]]
                    if t in TROU and i == '30001001': continue
                    L.append(f'{la};{lo};{i.lstrip("0")};{t:%Y-%m-%dT%H}:00:00Z;x;{t:%Y-%m-%dT%H}:00:00Z;' + (';;;;;;;' if g else f'{temp(i,t)+273.15};;;;50;;;') + ('' if g else '2') + f';{pluie(i,t)/10}')
            return self.rend(200, '\n'.join(L).encode())
        if 'liste-stations' in u.path:
            d = q['id-departement']; return self.rend(200, json.dumps([{'id': int(i), 'nom': 'SPC ' + i if (i, a, o) in S[d] else 'P', 'lat': a, 'lon': o, 'alt': 90, 'posteOuvert': True, 'postePublic': True} for i, a, o in Q[d] + S[d]]).encode(), 'application/json')
        if 'commande-station' in u.path:
            k = str(2000 + len(CMD)); CMD[k] = [q, 0]; return self.rend(202, json.dumps({'elaboreProduitAvecDemandeResponse': {'return': k}}).encode(), 'application/json')
        if 'commande/fichier' in u.path:
            c = CMD[q['id-cmde']]; c[1] += 1
            if c[1] == 1: return self.rend(204)
            a, b = (datetime.fromisoformat(c[0][x][:10]) for x in ('date-deb-periode', 'date-fin-periode')); L = ['POSTE;DATE;RR;TN;TX']
            while a <= b: L.append(f"{c[0]['id-station']};{a:%Y%m%d};{str(jour(c[0]['id-station'],a)).replace('.',',')};;"); a += timedelta(days=1)
            return self.rend(201, '\n'.join(L).encode())
        self.rend(404)
srv = ThreadingHTTPServer(('127.0.0.1', 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start(); B = f'http://127.0.0.1:{srv.server_port}'
W = tempfile.mkdtemp(); ko = 0
def nuit(cle='CLE-SECRETE', sortie=W):
    APPELS.clear(); e = {**os.environ, 'COLLECTE_SORTIE': sortie, 'COLLECTE_LIBRE': B, 'COLLECTE_API': B + '/public', 'METEOFRANCE_API_KEY': cle, 'COLLECTE_CADENCE': '0.001', 'COLLECTE_ATTENTE': '0.05', 'COLLECTE_HEURE': NOW[0].isoformat(), 'no_proxy': '*', 'NO_PROXY': '*'}
    r = subprocess.run([sys.executable, R + '/collecte.py'], env=e, capture_output=True, text=True); return r.returncode, r.stdout + r.stderr
def lit(d, s=W): return json.loads(gzip.open(f'{s}/meteo/{d}.json.gz').read())['postes']
def js(n, s=W): return json.load(open(f'{s}/{n}'))
def ok(nom, c, vu=''):
    global ko; ko += not c; print('ok ' if c else 'KO ', nom, '' if c else vu)
c, t = nuit(); P = lit('84'); print(t)
ok('nuit 1 sans échec', c == 0, t)
ok('16 départements, 6 postes chacun', all(len(lit(d)) == 6 for d in DEP))
ok('zéro de tête gardé (Ardèche)', '07001001' in lit('07') and '07900001' in lit('07'))
j = P['84001001']['j']
ok('QUOT non marqué provisoire', 'p' not in j['2026-07-08'] and j['2026-07-08']['RR'] == jour('x', datetime(2026,7,8)), j['2026-07-08'])
ok('la veille est là, provisoire', j['2026-07-09'].get('p') == 1)
ok('orage de 6 h coupé à la bonne heure', j['2026-07-08']['RR'] == 14 and j['2026-07-09']['RR'] == 20, (j['2026-07-08'], j['2026-07-09']))
ok('TX du 9 = 42', j['2026-07-09']['TX'] == 42, j['2026-07-09'])
ok('TN du 9 = 15', j['2026-07-09']['TN'] == 15)
s = P['84900001']; ok('SPC : nom, historique et veille', s['nom'].startswith('SPC') and '2025-03-01' in s['j'] and s['j']['2026-07-09']['RR'] == jour('84900001', datetime(2026,7,9)), s['j'].get('2026-07-09'))
ok('SPC sans température inventée', 'TX' not in s['j']['2026-07-09'])
A = js('alertes.json')['alertes']; T = {(a['type'], a.get('id')) for a in A}
ok('alerte orage SPC 60 mm', ('pluie', '84900001') in T, T); ok('alerte chaleur', ('chaleur', '84001001') in T); ok('pluviomètre bouché signalé', ('suspect', '84003001') in T, T)
ok('pas de faux suspect', sum(a['type'] == 'suspect' for a in A) == 1, A)
ok('clé absente des fichiers et du journal', 'CLE-SECRETE' not in t + ''.join(open(os.path.join(a, f), 'rb').read().decode('latin1') for a, _, b in os.walk(W) for f in b))
N_ = json.loads(gzip.open(W + '/normales/84.json.gz').read())['postes']; A_ = json.loads(gzip.open(W + '/passe/84.json.gz').read()); p1 = A_['postes']['84001001']
ok('normale : longue série seulement', list(N_) == ['84001001'] and N_['84001001']['ans_rr'] == 28, {k: v.get('ans_rr') for k, v in N_.items()})
z = N_['84001001']; ok('normale : 12 pluies de 2,5 mm, un jour à plus de 35 °C', abs(sum(z['rr']) - 30) < .01 and abs(sum(z['c35']) - 1) < .01 and z['dj'][5] == 5)
from datetime import date
ok('années antérieures : poste fermé écarté, longueur juste', '84999001' not in A_['postes'] and p1['a0'] == 2000 and len(p1['rr']) == (date(2025, 1, 1) - date(2000, 1, 1)).days and p1['tx'][(date(2023, 7, 14) - date(2000, 1, 1)).days] == 360)
n1 = sum('commande-station' in a for a in APPELS)
NOW[0] = datetime(2026, 7, 11, 6, 25); TROU.add(datetime(2026, 7, 10, 12)); c, t = nuit(); j = lit('30')['30001001']['j']
n2 = [a for a in APPELS if 'commande-station' in a]
ok('nuit 2 : seuls les SPC vivants sont redemandés, année en cours', 1 <= len(n2) <= 16 and all('date-fin-periode=2026-' in a for a in n2) and n1 == 32, (n1, len(n2)))
ok('archives lues une seule fois', not any('previous' in a for a in APPELS))
NOW[0] += timedelta(hours=1); nuit(); ok('même nuit : rien n’est redemandé', sum('commande-station' in a for a in APPELS) == 0, len(APPELS))
NOW[0] -= timedelta(hours=1)
ok('heure manquante : dernier jour retenu, jamais 0 mm', '2026-07-10' not in j and max(j) == '2026-07-09', j.get('2026-07-10'))
ok('le provisoire du 9 est devenu définitif', 'p' not in lit('84')['84001001']['j']['2026-07-09'])
ok('SPC : le 9 est conservé', lit('84')['84900001']['j']['2026-07-09']['RR'] >= 60)
NOW[0] = datetime(2026, 7, 12, 6, 25); PANNE.update({'/QUOT/Q_84', 'paquet/horaire?id-departement=30'}); c, t = nuit(); E = js('etat.json')
ok('panne : code 1 et sources nommées', c == 1 and any('QUOT 84' in x for x in E['erreurs']) and any('DPPaquetObs 30' in x for x in E['erreurs']), E['erreurs'])
j = lit('84')['84001001']['j']; ok('panne QUOT : historique gardé, veille par horaire', '2025-02-01' in j and '2026-07-11' in j)
ok('panne annoncée en tête des alertes', js('alertes.json')['alertes'][0]['type'] == 'collecte')
PANNE.clear(); NOW[0] = datetime(2026, 7, 13, 6, 25); c, t = nuit(); ok('reprise après panne', c == 0 and js('etat.json')['departements']['84']['frais'] and 'p' not in lit('84')['84001001']['j']['2026-07-11'])
W2 = tempfile.mkdtemp(); c, t = nuit('', W2); ok('sans clé : postes libres seuls, sans échec', c == 0 and len(lit('84', W2)) == 5 and not any('public' in a for a in APPELS), t)
c, t = nuit('MAUVAISE', W2); ok('mauvaise clé : dit en clair, données libres publiées', c == 1 and '401' in t and len(lit('84', W2)) == 5 and 'MAUVAISE' not in t)
W3 = tempfile.mkdtemp(); PANNE.add('/'); c, t = nuit(sortie=W3); PANNE.clear(); ok('tout en panne au premier passage : pas de fichier vide', c == 1 and not os.path.exists(W3 + '/meteo'))
print('taille publiée', sum(os.path.getsize(os.path.join(a, f)) for a, _, b in os.walk(W) for f in b) // 1024, 'Ko (simulé)'); print('KO :', ko)
if len(sys.argv) > 1: shutil.copytree(W, sys.argv[1], dirs_exist_ok=True)
sys.exit(ko > 0)
