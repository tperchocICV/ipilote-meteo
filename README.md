# Collecte météo ICV

Deux passages par jour relèvent la météo de seize départements (84, 30, 13, 83, 26, 07, 34, 11, 66, 69, 71, 33, 24, 47, 16, 17) et la publient dans la branche `donnees`. iPilote la lit à l'ouverture. Le dépôt ne contient ni donnée client, ni moteur de calcul.

## Mise en route

1. Créer un dépôt GitHub **public**, par exemple `ipilote-meteo`, et y déposer ces fichiers, dossier `.github` compris.
2. Settings > Secrets and variables > Actions > New repository secret. Nom : `METEOFRANCE_API_KEY`. Valeur : la clé du portail Météo-France, abonnée à DPPaquetObs et DPClim. Ne l'écrire nulle part ailleurs.
3. Actions > Collecte météo > Run workflow.
4. Dans iPilote, `reglages.json` : `{"collecte": "https://raw.githubusercontent.com/tperchocICV/ipilote-meteo/donnees"}`.

Sans clé, la collecte tourne mais sans pluviomètres SPC.

## Règles

- Passages à 06 h 50 et 19 h 50 UTC. GitHub peut les retarder. Le temps réel de Météo-France ne garde que 24 h : le second passage protège du trou.
- Les relevés horaires servent de provisoire (`"p": 1`). Le fichier quotidien contrôlé les remplace environ deux jours plus tard.
- Journée de pluie : 06 h à 06 h UTC. S'il manque une heure, la pluie reste vide, jamais 0.
- Historique SPC : 120 commandes au plus par passage, le rattrapage prend plusieurs nuits.
- Pluviomètre suspect : cumul de 45 jours inférieur à 20 % de la médiane des trois voisins (si elle atteint 40 mm), ou supérieur à cinq fois. Seuil empirique, à revoir après une saison. iPilote écarte sa pluie.
- Années antérieures : `passe/` donne les séries depuis 2000 des postes en service, `normales/` les moyennes 1991-2020 jour par jour (24 années complètes à 95 % au moins). Refaits une fois par an.
- Alertes (`reglages.json`) : 50 mm en un jour, plus de 40 °C, poste muet depuis plus de 4 jours. Le seuil de pluie est une valeur de départ.
- Une source en panne n'arrête pas les autres. Le passage est marqué en échec et GitHub prévient le propriétaire du dépôt.

Essai sans réseau : `python3 essais/essai.py`

Source : Météo-France, Licence Ouverte 2.0.
