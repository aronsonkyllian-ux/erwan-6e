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
3. **Ordres** — jusqu'à 3 limites du jour. Rotation : fade des singles (1 tick devant), POC au 2e contact, VAH/VAL vers le POC. Hors range : pas d'ordre à l'avance (piste LVN affichée, non backtestée). Chaque ordre a sens, entrée, stop structurel, objectif, risque en ticks et en dollars (6E et M6E), R:R, confluence semaine. Les pastilles **E / K / P / G** disent d'où vient la règle.
4. **Backtest** — le même moteur sur tout l'historique 5 min, en **contact** et en **conservateur**, côte à côte, avec le nombre de séances et de trades. Si stop et objectif sont dans la même barre, le stop passe en premier.
5. **Journal** — papier prospectif, à part du backtest. Voir plus bas.
6. **Règles** — légende, calendrier, limites.

6E : tick 0,00005 = 6,25 $. M6E : tick 0,0001 = 1,25 $. Heures en `Europe/Paris` (changement d'heure inclus). Du 14 au 28 mars 2027, le Globex CME tombe plutôt sur 23:00–22:00 Paris ; le défaut reste 00:00–23:00, comme demandé.

## Journal papier (à partir du 10 décembre 2026)

À chaque passage du workflow :

- **avant 09:00 Paris**, les ordres du jour sont **figés** dans `data/daily/<date>.json`. Un passage suivant ne les modifie plus ;
- si le workflow n'a pas tourné avant l'ouverture, **aucun ordre n'est inventé après coup** ;
- **après 17:30**, les ordres figés sont simulés sur les vraies barres (fill conservateur : traversée d'au moins 1 tick, 1 tick de glissement sur le stop, commissions 2,50 $ / côté en 6E et 0,60 $ / côté en M6E).

Les jours de **roll**, de **fermeture** et d'**annonce** du calendrier sont des jours sans trade, enregistrés avant la séance. Le backtest historique, lui, ne coupe que la fenêtre autour de l'annonce (15 min avant, 30 min après) : les deux livres ne se mélangent pas.

**10 décembre 2026** est déjà au journal : pas de trade, roll **6EZ26 → 6EH27** et **CPI US à 14:30 Paris**.

`data/journal.json` reprend toutes les lignes (date, type de jour, ordres, remplis ou non, ticks, dollars 6E et M6E, total du jour, cumul, motif).

## Backtest au 9 décembre 2026

51 séances 5 min (environ du 30 septembre au 9 décembre). 28 rotations, 27 avec au moins un ordre, 2 déséquilibrées, 20 indéfinies (ouverture dans le range mais hors value area), 1 sans veille.

| | Contact | Conservateur |
|---|---|---|
| Trades | 23 | 23 |
| Réussite | 21,7 % | 21,7 % |
| R net moyen | −0,49 | −0,58 |
| Profit factor | 0,46 | 0,42 |
| Drawdown max 6E | −580 $ | −696 $ |
| PnL net 6E | −577,50 $ | −696,25 $ |

Le poids statistique est faible. Sur des barres de 5 minutes, la mèche dépasse souvent le prix limite : la traversée d'un tick change peu le *nombre* de trades ; l'écart vient surtout du glissement du stop et des commissions. Ce n'est pas une preuve que la méthode gagne ou perd sur le tick réel d'ATAS.

## Réglages

`config.json` : séance de profil (défaut 00:00–23:00 Paris), fenêtre d'ordres (défaut 09:00–17:30), traversée, glissement, commissions, planchers de stop. La page Backtest recalcule la fenêtre et les fills dans le navigateur. Changer les heures de **séance** (donc les POC) se fait dans `config.json` : le workflow reconstruit les JSON.

## Workflow

`.github/workflows/data.yml` — toutes les 15 minutes du lundi au vendredi, plus le dimanche soir (réouverture Globex), et à la main. Il teste, télécharge, fusionne l'historique, figé ou règle le journal, puis pousse les JSON.

`.github/workflows/pages.yml` — publie la branche `main` avec GitHub Actions.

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
