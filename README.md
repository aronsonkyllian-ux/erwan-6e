# 6E Erwan

Site statique pour préparer le future **Euro FX (6E)** selon les règles d'Erwan Signe (le §8, TPO + volume + VWAP, prévaut). Les textes sont en français. Aucun ordinateur n'a besoin de rester allumé : un workflow GitHub Actions télécharge les cours, calcule les niveaux et le journal, puis enregistre des JSON. La page les lit.

Adresse prévue : <https://aronsonkyllian-ux.github.io/erwan-6e/>

Ce n'est pas un conseil en investissement. Aucun ordre n'est envoyé à un courtier.

## Source des données

**Yahoo Finance, symbole `6E=F`**, via `yfinance`. Vérifié le 9 décembre 2026 : environ 13 450 bougies de 5 minutes depuis le 30 septembre, avec du volume (médiane ~460 contrats, maximum ~30 000). Les barres 1 h (~730 jours) et journalières (~5 ans) sont archivées dans `data/` pour faire grossir l'historique. Les profils, les ordres, le backtest et le journal papier utilisent les **5 minutes**.

| Fichier | Rôle |
|---|---|
| `data/bars_5m.json` | Historique 5 min qui s'accumule |
| `data/bars_1h.json`, `data/bars_1d.json` | Archives plus longues |
| `data/site.json` | Niveaux, ordres du dernier calcul, backtest |
| `data/journal.json` | Journal papier (lisible par un bot) |
| `data/daily/AAAA-MM-JJ.json` | Un jour du journal |

## Pages

1. **Semaine** — bougies 30 min des deux dernières semaines, histogramme de volume sur le côté, gros POC (POC volume de la semaine précédente), VAH/VAL 70 %, HVN/LVN, POC vierges.
2. **Séance** — bougies 5 min, volume, TPO (blocs de 30 min) du jour et de la veille, VWAP, ouverture, balance initiale (première heure), POC/VAH/VAL/singles de la veille. Comparaison avec ATAS : on saisit POC/VAH/VAL, l'écart en ticks reste dans le navigateur.
3. **Ordres** — stratégie principale : jusqu'à 3 limites du jour en rotation (fade des singles, POC au 2e contact, VAH/VAL vers le POC) et, hors value area, l'ordre conditionnel « si cassure confirmée + retest du LVN côté VWAP ». Stratégie secondaire, listée après : fade du VAH/VAL asiatique, entrées à partir de 10:00. Jusqu'à 3 trades par niveau si le prix revient après un objectif ou un stop. Chaque ordre a sens, entrée, stop, objectif, risque en ticks et en dollars (6E et M6E). Les pastilles **E / K / P / G** disent d'où vient la règle.
4. **Backtest** — le même moteur sur tout l'historique 5 min, en **contact** et en **conservateur**, côte à côte, avec le nombre de séances et de trades. Si stop et objectif sont dans la même barre, le stop passe en premier.
5. **Journal** — papier prospectif, à part du backtest. Voir plus bas.
6. **Règles** — légende, calendrier, limites.

6E : tick 0,00005 = 6,25 $. M6E : tick 0,0001 = 1,25 $. Heures en `Europe/Paris` (changement d'heure inclus). Du 14 au 28 mars 2027, le Globex CME tombe plutôt sur 23:00–22:00 Paris ; le défaut reste 00:00–23:00, comme demandé.

## Journal papier (à partir du 10 décembre 2026)

À chaque passage du workflow :

- dès que le profil de la veille est complet (le soir ou dans la nuit), les ordres du **lendemain** sont **figés** dans `data/daily/<date>.json`. Ce gel de nuit est le filet : s'il n'y a aucun passage le matin, c'est lui qui est tradé ;
- un passage entre **08:00 et 10:00** Europe/Paris (08:00 inclus, 10:00 exclu) relit **une fois** le type de jour, le sens (rotation ou tendance ACHAT/VENTE) et les niveaux sur le dernier cours d'avant 08:00, pour le 6E et pour le NQ. Il note `refined_at`. Le VAH/VAL asiatique du 6E, s'il n'était pas encore chiffré, peut encore être posé par un passage suivant avant 10:00. Un passage après 10:00 ne change plus rien ;
- si aucun gel n'existe à 10:00, **aucun ordre n'est inventé après coup** ;
- **après 17:30**, les ordres figés sont simulés sur les vraies barres (fill conservateur : traversée d'au moins 1 tick, 1 tick de glissement sur le stop, commission 1,50 $ / côté en 6E soit 3 $ l'aller-retour, et 0,60 $ / côté en M6E).

Les **fermetures** sont des jours sans trade. Les annonces à fort impact (NFP, CPI, FOMC, BCE) restent au calendrier et **ne sautent plus la séance**. Au **roll**, les niveaux d'Erwan de l'autre échéance ne sont pas repris ; le VAH/VAL asiatique du jour peut l'être. Les dates viennent des calendriers BLS, Fed et BCE (voir la page Règles). Une séance déjà commencée n'est pas réécrite.

**10 décembre 2026** est un roll **6EZ26 → 6EH27** et un CPI US à 14:30 Paris. Le gel « sans trade » posé avant l'ouverture est retiré : les ordres du jour se figent le matin, une fois le profil asiatique connu, sans reprendre le profil de 6EZ26.

`data/journal.json` reprend toutes les lignes 6E (date, type de jour, ordres, remplis ou non, ticks, dollars 6E et M6E, total du jour, cumul, motif). La clé `nq` est un second livre, au cumul séparé : dollars `usd_nq` et `usd_mnq`, pas additionnés au total 6E. Le récap du soir lit ce fichier. Le bloc **Trades du jour**, en haut de la page, lit la journée du jour dans `days` et dans `nq.days`.

Un jour de roll garde les ordres du jour qui ne dépendent pas de l'autre échéance (le VAH/VAL asiatique). Le 10 décembre 2026 a été figé à 08:56 sans cet ordre : la séance avait déjà commencé, le gel n'est pas réécrit.

## Nasdaq (NQ), papier seulement

Onglet **NQ**. Future E-mini Nasdaq-100, données Yahoo `NQ=F` en 5 minutes. Même moteur que la stratégie principale 6E (rotation, POC, VAL/VAH, retest LVN), sans le matin asiatique et **sans backtest** : on juge sur les séances à partir du 10 décembre 2026.

| | NQ | MNQ |
|---|---|---|
| Tick | 0,25 point | 0,25 point |
| Valeur | 5 $ | 0,50 $ |
| Frais aller-retour, 1 contrat | 3 $ | 1,20 $ |

Fenêtre 10:00–17:30 Paris. Jours d'annonce tradés. Fill conservateur identique au 6E (1 tick de traversée, stop prioritaire dans la barre, 1 tick de glissement, jusqu'à 3 reprises par niveau, une seule position ouverte). Au roll (lundi de la semaine du 3e vendredi, quatre jours avant l'échéance), le profil de l'autre échéance n'est pas repris. Décembre 2026 : roll le 14, de NQZ26 vers NQH27.

Stop **80 ticks** (20 points, 40 $ sur 1×MNQ, 400 $ sur 1×NQ). Même mécanisme que le 6E : le plancher élargit un stop plus court, le plafond refuse un stop plus long. Sur le 6E le plancher est 20 ticks et le plafond 100. Sur le NQ les deux valent 80, donc le stop pris est toujours 80 ticks et ne dépasse jamais 80. C'est le risque du compte MNQ (drawdown 500 $), pas un résultat de backtest. Les autres distances (pas du profil, objectif max, confluence) restent l'ancienne échelle d'amplitude 272/20.

## Backtest

51 séances 5 min (30 septembre – 9 décembre 2026). Règles en vigueur depuis le 10 décembre 2026 : fenêtre 10:00–17:30, stop plancher **20 ticks**, frais **3 $** l'aller-retour sur 1×6E, jours d'annonce tradés, jusqu'à **3 trades par niveau**. Stratégie principale : rotation et tendance LVN. Stratégie secondaire : VAH/VAL asiatique à partir de 10:00. L'onglet Backtest compare 1 trade par niveau et jusqu'à 3, pour Erwan, le VAH/VAL 10h et le range asiatique 10h.

Sur les mêmes barres, les anciennes règles (stop 8 ticks, fenêtre 09:00–17:30, rotation seule, sans filtre news) font 22 trades, 22,7 % de réussite, PF 0,46, −610 $ en conservateur. Le README d'avant ce changement citait 23 trades et −696 $ : c'était un instantané antérieur du fichier de barres.

Les totaux à jour, le détail par famille (rotation / tendance) et par niveau, et le tableau des variantes asiatiques sont sur l'onglet Backtest. Les paramètres ont été choisis sur ce même petit échantillon : ce n'est pas une validation hors échantillon.

Le poids statistique est faible. Sur des barres de 5 minutes, la mèche dépasse souvent le prix limite : la traversée d'un tick change peu le *nombre* de trades ; l'écart vient surtout du glissement du stop et des commissions. Ce n'est pas une preuve que la méthode gagne ou perd sur le tick réel d'ATAS.

## Réglages

`config.json` : séance de profil (défaut 00:00–23:00 Paris), fenêtre d'ordres (10:00–17:30), traversée, glissement, commissions (1,50 $ / côté en 6E), stop plancher unique (`min_stop_ticks`, 20), `max_trades_per_level` (3). La page Backtest recalcule la fenêtre et les fills dans le navigateur. Changer les heures de **séance** (donc les POC) se fait dans `config.json` : le workflow reconstruit les JSON. `asian_enabled` est vrai et `asian_kind` vaut `va` : le VAH/VAL asiatique 10:00 est la stratégie secondaire. Le drapeau `asian_disqualify_early_touch` (faux par défaut) annulerait un niveau déjà touché entre 08:00 et le début de la fenêtre. `skip_news_days` est faux.

## Workflow

`.github/workflows/data.yml` — beaucoup de créneaux espacés, de ~18:00 la veille à ~09:45 Paris (minutes 7, 27 et 47, pas les quarts d'heure que GitHub sature), plus le règlement après 17:30 et le dimanche soir, et à la main (`workflow_dispatch`). Un seul passage dans la nuit suffit : il fige déjà le lendemain. Entre 08:00 et 10:00 Paris, un passage relit le plan (hiver : 07:07–08:47 UTC, été : 06:07–07:47 UTC). Un passage en retard rattrape les jours non réglés ; après 10:00 il ne réécrit pas un gel. Il pousse les JSON puis publie le site. Le déploiement Pages réessaie si l'artefact n'est pas encore visible : c'est ce qui a fait échouer le passage du 15 décembre 2026 à 13:18 Paris. Un commit du robot ne déclenche pas `pages.yml`.

`.github/workflows/pages.yml` — publie aussi `main` lors d'un push fait par une personne.

### Réglage manuel des Pages

Je ne peux pas activer GitHub Pages depuis ici. À faire une fois dans le dépôt `aronsonkyllian-ux/erwan-6e` :

**Settings → Pages → Build and deployment → Source : GitHub Actions.**

Sans ça, le workflow Pages échoue et l'adresse `https://aronsonkyllian-ux.github.io/erwan-6e/` ne sert rien. Le premier déploiement peut aussi demander de valider l'environnement `github-pages`.

## Limites

- Volume Yahoo du contrat continu, pas le volume filtré tick à tick d'ATAS. Les profils et les singles (toute la mèche 5 min est réputée échangée) peuvent différer de quelques ticks. La page Séance sert à le mesurer.
- Pas de carnet, pas de tape, pas d'absorption : la confirmation d'Erwan au carnet n'est pas dans l'historique.
- Au roll, le continu peut sauter. On ne réutilise pas le profil de l'autre échéance, et on ne garde pas de position d'un contrat à l'autre.
- Stop plancher / plafond, R:R minimum, sortie en fin de fenêtre : ajouts marqués **P**, parce que les 3 à 5 ticks du Bund sont trop serrés pour le 6E.
- L'historique 5 min de Yahoo ne remonte qu'à ~60 jours. Il s'allonge seulement après le déploiement du workflow.
