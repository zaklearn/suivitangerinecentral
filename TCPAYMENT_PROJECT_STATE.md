# TCPAYMENT — État du projet (HBNFACTORY)

App **Timesheet & Facturation** pour Tangerine Central, LLC · `https://tcpayment.hbnfactory.cloud`
Dépôt : `zaklearn/suivitangerinecentral`, branche `claude/prompt-detail-74bqi9`
Plateforme cible : `/opt/hbnfactory/platforms/tcpayment/`
Usage : remplacement de deux fichiers Excel (Timesheet + Invoice) par une app
multi-utilisateurs — saisie par expert, calcul via TJM, génération du timesheet
et de la facture **au format identique aux modèles d'origine**, PDF, dashboard,
supervision des jours consommés.

---

## 1. Développement initial (11/10/2026)

Huit modules livrés depuis un dépôt vide, d'après le cahier des charges
`prompts_techniques_timesheet_facturation.md`.

| Module | Objet | Fichiers |
|---|---|---|
| M6 | Socle données : 11 tables ORM, 5 règles d'intégrité | `core/models.py`, `db.py`, `integrity.py` |
| M1 | Auth bcrypt coût 12, matrice de permissions, cloisonnement | `core/security.py`, `auth.py`, `audit.py` |
| M2 | Configuration : paramètres, projets, allocations, livrables | `core/config_service.py` |
| M3 | Saisie des entrées, verrouillage des entrées facturées | `core/entries_service.py` |
| M4 | Timesheet Excel par remplissage du modèle | `core/timesheet_export.py` |
| M5 | Facturation : cycle de vie, Excel + PDF | `core/invoice_service.py`, `invoice_export.py` |
| M7 | Dashboard Plotly, agrégations en SQL | `core/metrics_service.py` |
| M8 | Supervision, seuils, alertes, demandes d'extras | `core/alerts_service.py` |

**Décisions verrouillées** : MySQL · jour **ou** heure sans conversion en
facturation · TJM par expert figé en snapshot · USD · rendu Excel identique par
remplissage du fichier-modèle · option C (conversion jours→heures figée sur
l'entrée, pour l'affichage et le KPI seulement) · une ligne LABOR par entrée.

### 1.1 Trois formules fausses dans le modèle de facture

Le modèle fourni produisait, tel quel, une facture **arithmétiquement
incorrecte**. Constaté en PDF avant correction : `Hours 8 × Rate $100 = $750`,
montant ODC vide, **Total $4 700 au lieu de $2 500**.

| Cellule | Défaut du modèle | Conséquence | Correctif |
|---|---|---|---|
| `G27:G29` | référence `InvoiceDetails[[#This Row],[Hours]]`, hors du tableau LABOR | montant ODC vide | `=E{r}*F{r}` |
| `G30` | `SUM(InvoiceDetails[Amount])`, colonne du tableau **LABOR** | sous-total ODC = sous-total LABOR, donc `Total` comptait le labor deux fois | somme de la plage ODC réelle |
| colonne `Hours`/`Units` | format `0` | une quantité de 7,5 s'affichait « 8 » en regard d'un montant calculé sur 7,5 | format `#,##0.##` |

Le premier point était signalé par le cahier des charges ; **les deux autres
ont été trouvés en inspectant le modèle**. Chacun a son test de non-régression.

### 1.2 Écart assumé par rapport au modèle de timesheet

La colonne `Date` est au format `General` dans le modèle : une date y
apparaîtrait en numéro de série. Un format `mm/dd/yyyy` est donc posé sur les
cellules de données. **C'est la seule différence de style mesurée** —
`test_fidelite_de_style` compare police, graisse, fond, bordures, alignement,
retour à la ligne et format de nombre de chaque cellule, débordement inclus, et
exige zéro écart.

### 1.3 Point de schéma ajouté

Le cahier des charges demandait un numéro `{prefixe}-{AAAA}-{seq}` avec une
séquence **par expert** et `invoices.numero` UNIQUE : trois exigences
incompatibles, deux experts obtenant le même numéro la même année. D'où
`users.code_facture` et `config.mode_numerotation`, avec deux modes :
`par_expert` (`TC-ZBH-2026-001`, retenu) et `globale` (forme littérale du
cahier des charges).

---

## 2. Constats VPS (29/11/2026, `deploy/mysql/00_inspect.sh`)

| Point | Résultat |
|---|---|
| Hôte | `srv2158131` · 1 vCPU · **3,8 Gio RAM, 1,4 Gio disponible** · swap 2 Gio · disque 48 Go à 66 % |
| Traefik | `hbn-core-proxy-traefik-1` v3.7.19, seul sur 80/443, réseaux `hbn-proxy` + `hbn-socket` |
| Resolver ACME | **`le`** (et non `letsencrypt`), défi HTTP sur l'entryPoint `web` |
| entryPoints | `web:80` → redirection permanente vers `websecure:443` |
| Middleware partagé | `hbn-secure-headers@file`, déjà appliqué au routeur `tangerine` |
| Bases présentes | `gestcom-db` **MariaDB 11.4.13** (Dolibarr) · `paie-db` **MySQL 8.4.13** · `hbn-portfolio-db-1` **MySQL 8.4.13** |
| Ports des bases | aucun publié — toutes privées |
| Pare-feu | `ufw` **inactif** |
| En attente | redémarrage noyau requis |

**La détection automatique du script avait retenu `gestcom-db`, donc du
MariaDB — la mauvaise base.** Il n'y a pas « un » MySQL sur ce VPS mais trois
instances, chacune rattachée à une plateforme.

---

## 3. Architecture retenue (29/11/2026)

| | |
|---|---|
| Hébergement | VPS, pile Docker `hbn-tcpayment`, derrière le Traefik existant |
| URL | `https://tcpayment.hbnfactory.cloud` |
| Base | MySQL 8.4 **dédiée** (`tcpayment-db`), réseau `internal`, aucun port publié |
| TLS du lien base | `ssl_mode = "disabled"` — le trafic ne quitte pas la pile |
| PDF | LibreOffice 24.2 dans l'image de l'app |

### 3.1 Pourquoi quitter Streamlit Community Cloud

1. **Le port MySQL aurait dû être ouvert à tout Internet.** Streamlit Cloud ne
   publie aucune plage d'adresses de sortie stable : il n'y a rien à
   restreindre dans un pare-feu, la règle serait `from any`, et la seule
   défense resterait le mot de passe.
2. **La génération PDF y est hors d'atteinte** — LibreOffice absent, app
   limitée à ~1 Go. C'est ce qui avait motivé l'ajout de `reportlab` et
   `fpdf2` dans `requirements.txt`, que **aucune ligne de code n'utilisait** ;
   retirés depuis.
3. **Traefik ne peut pas servir d'intermédiaire TLS pour MySQL**, dont le
   protocole démarre en clair avant de basculer, à la manière d'un STARTTLS.

L'option écartée reste documentée dans
`deploy/mysql/optionA-exposition-publique.md`.

### 3.2 Base dédiée plutôt que partagée

Loger `suivi_tangerine` dans `paie-db` n'aurait rien coûté en mémoire, mais
aurait couplé deux projets sans rapport — une restauration de l'une touchant
l'autre. **Base dédiée retenue** (décision du 29/11), conforme à la convention
« une plateforme, une pile » du VPS. La contrepartie est la mémoire, d'où le
dimensionnement ci-dessous.

### 3.3 Dimensionnement mémoire — mesuré, non estimé

| Poste | Mesuré | Limite posée |
|---|---|---|
| Pile Python (streamlit, pandas, plotly, SQLAlchemy, l'app) | **173 Mo** | — |
| LibreOffice, pic pendant une conversion PDF | **149 Mo** (transitoire) | — |
| Conteneur app | ~380 Mo au plus fort | `mem_limit: 640m` |
| Conteneur MySQL réglé serré | ~200 Mo attendus · **196,5 Mo constatés (61 %)** | `mem_limit: 320m` |
| **Total** | | **960 Mo** sur 1 434 disponibles |

`deploy/stack/mysql/my.cnf` coupe `performance_schema`, qui réservait à lui
seul 150 à 250 Mo pour une instrumentation sans usage ici, et ramène le buffer
pool InnoDB à 64 Mo.

Autre vérification qui a allégé l'image : **la JRE est inutile** à la
conversion `xlsx → pdf`. Testé en neutralisant `java` — la conversion aboutit
et recalcule toutes les formules (sous-total LABOR, sous-total ODC, total net
justes). `--no-install-recommends` épargne ~200 Mo.

### 3.4 Arborescence

```
/opt/hbnfactory/platforms/tcpayment/
├── app/          clone git — mis à jour par git pull, jamais modifié à la main
├── .env          nommage, sans aucun secret                            0640
├── secrets/      db_root_password, db_app_password, secrets.toml       0700/0600
├── data/mysql/   données de la base                                    0700
└── backups/      dumps quotidiens
```

`secrets/` et `data/` sont **hors du clone** : aucune opération git ne peut les
atteindre. Les mots de passe de la base ne sont connus de personne —
`bootstrap-secrets.sh` écrit le même secret dans le fichier que lit MySQL et
dans le TOML que lit l'app, ce qui exclut toute recopie manuelle et donc toute
divergence.

---

## 4. Modification du code applicatif

`core/db.py` reçoit un `ssl_mode` explicite (`disabled` / `require` /
`verify-ca` / `verify-identity`). **Nécessaire, pas cosmétique** : vérifié dans
le code de PyMySQL, passer un fichier CA active *aussi* la vérification du nom
d'hôte par défaut — un certificat auto-signé MySQL, dont le CN ne porte aucun
nom de domaine, ferait donc échouer la connexion sans `verify-ca` explicite.

Défauts strictement rétrocompatibles : `verify-identity` si `ca_cert` est
fourni, `disabled` sinon — exactement le comportement antérieur.

L'URL de connexion passe par `URL.create`, qui échappe les caractères
réservés : un mot de passe contenant `@ : / ? #` ne casse plus la connexion.

MySQL 8.4 désactivant `mysql_native_password`, l'utilisateur est créé en
`caching_sha2_password`, que PyMySQL gère hors TLS par échange de clé RSA —
vérifié dans son code.

---

## 5. Défauts trouvés par les tests

Six, tous corrigés et couverts.

| Phase | Défaut | Conséquence s'il était passé |
|---|---|---|
| Dév. | `labor_lines` non synchronisée après émission | facture générée **sans ses lignes LABOR** |
| Dév. | Renumérotation ODC sur collection périmée | items `1, 3` au lieu de `1, 2` |
| Dév. | `unmerge_cells` effaçait le contenu déplacé par `insert_rows` | **ligne de signature disparue** en cas de débordement |
| Déploi. | Générateur de mots de passe : `tr … \| head -c 32` → SIGPIPE + `pipefail` | **échec intermittent** — `secrets.toml` non produit une fois sur deux |
| Déploi. | `&` dans un mot de passe interprété comme « texte trouvé » par bash 5.2 | SQL faux, mot de passe différent de celui saisi |
| Déploi. | `backup.sh` cherchait `MYSQL_ROOT_PASSWORD`, la pile utilise `MYSQL_ROOT_PASSWORD_FILE` | **sauvegarde en échec au premier passage** |

Le générateur a été revérifié sur **300 tirages consécutifs** sans échec,
longueur et alphabet contrôlés. Les trois sources de mot de passe de
`backup.sh` sont testées de bout en bout avec un `docker` et un `mysqldump`
simulés.

---

## 6. Livrables

| | |
|---|---|
| Fichiers suivis | 67 |
| Lignes Python | 8 422 |
| Tests | **133 fonctions, 153 cas, tous au vert** |
| Scripts de déploiement | 20 fichiers sous `deploy/`, `shellcheck -S warning` sans aucun avertissement |
| Commits | 15, dont 9 pour la phase de déploiement |

### Couverture des tests

| Fichier | Cas | Objet |
|---|---|---|
| `test_m5_facturation.py` | 28 | cycle de vie, numérotation, rendu, les 3 correctifs du modèle |
| `test_m7_m8_supervision.py` | 21 | métriques SQL, seuils, alertes, demandes d'extras |
| `test_db_connexion.py` | 18 | traduction des secrets en URL et `connect_args`, modes SSL |
| `test_m2_m3_saisie.py` | 18 | config, allocations, saisie, verrouillage |
| `test_m1_auth.py` | 16 | gate, rôles, cloisonnement, mots de passe |
| `test_m4_timesheet.py` | 11 | fidélité de style, formule `SUBTOTAL`, débordement |
| `test_m6_db_integrity.py` | 10 | bootstrap, snapshots, les 5 règles d'intégrité |
| `test_app_smoke.py` | 8 | `app.py` réellement exécutée, les 8 écrans, gating par rôle |
| `test_pdf.py` | 3 | PDF de bout en bout, montants relus dans le PDF |

---

## 7. Journal des opérations

| Date | Opération | Résultat |
|---|---|---|
| 11/10 | Développement des 8 modules, 130 tests | ✅ |
| 11/10 | Correction des 3 formules fausses du modèle de facture | ✅ vérifié en PDF |
| 25/11 | `ssl_mode` dans `core/db.py`, URL échappée, 23 tests | ✅ |
| 29/11 | Inspection du VPS | ✅ 2 suppositions corrigées |
| 29/11 | Scripts de création de base, sauvegarde, restauration | ✅ |
| 29/11 | Sous-domaine `tcpayment.hbnfactory.cloud` répercuté | ✅ |
| 29/11 | Pile dédiée `deploy/stack/` dimensionnée sur mesures | ✅ |
| 29/11 | Clone sur le VPS, build de l'image | ✅ 2 min, image construite |
| 29/11 | Premier `up` | ⚠️ `tcpayment-db` sain (196 Mo), `tcpayment-app` en échec |
| 29/11 | Diagnostic : `secrets.toml` absent côté hôte → Docker avait créé un **répertoire** à sa place | ✅ cause identifiée |
| 29/11 | `create_host_path: false` + `preflight.sh` | ✅ poussé (`8788a1e`) |

---

## 8. État au 29/11/2026 et suite

**Fait** : code complet et testé, pile de déploiement prête, image construite
sur le VPS, base MySQL dédiée opérationnelle et dans son budget mémoire.

**En cours** : réparation du premier démarrage. `secrets.toml` n'existait pas
quand `docker compose up` a été lancé ; Docker crée alors un répertoire au lieu
d'échouer, et l'app plante sur `IsADirectoryError`. `compose.yaml` interdit
désormais cette création implicite sur les cinq fichiers montés, et
`preflight.sh` détecte les répertoires déjà fabriqués.

**Reste à faire**

1. `$COMPOSE down`, `git pull`, puis `preflight.sh` pour le diagnostic exact.
2. Retirer les répertoires créés par erreur, régénérer les secrets.
3. Si `db_root_password` était lui aussi un répertoire, **vider
   `data/mysql/`** : la base s'est initialisée avec un mot de passe root
   inconnu. Sans perte, la base ne contient aucune saisie.
4. Relancer `up -d --build`, puis le test de bout en bout : 11 tables, admin
   avec `must_change_pwd = 1`, navigation bloquée jusqu'au changement, contrôle
   d'intégrité, **et génération d'un PDF** — seul test qui prouve que
   LibreOffice fonctionne dans le conteneur.
5. Sauvegarde : installer `backup.sh`, configurer `RCLONE_REMOTE` ou
   `SCP_TARGET`, poser le cron.
6. Arrêter l'app Streamlit Cloud — **après** validation, pour garder un retour
   arrière.

**Points de vigilance propres à ce VPS**

* Redémarrage noyau en attente : à faire **avant** de déployer, pour ne pas
  confondre un incident de déploiement avec un effet du reboot.
* `ufw` inactif : l'architecture retenue n'exige l'ouverture d'aucun port, mais
  la machine n'a aucun pare-feu et 22/80/443 sont exposés. À traiter à part.
* Cron `docker-image-prune` de 00:10 : `tcpayment-app:latest` reste référencée
  par un conteneur en service, elle survit.
* La base Aiven expire le 21/12/2026 — **rien à migrer**, elle est vide.

**Question laissée ouverte** (sans effet sur les montants) : `E24`, le
sous-total « Hours » du modèle de facture, additionne des heures et des jours,
conséquence directe de la décision « aucune conversion en facturation ». Le
laisser tel quel, ou le vider ?

---

## 9. Sprint de finalisation V2 (29/11/2026)

Appliqué d'après `TCPAYMENT_DIAG_001_FUNCTIONAL_ALIGNMENT.md` (DIAG-001 V2) et
les arbitrages G-01 à G-11 validés par le Product Owner.

### 9.1 Arbitrages appliqués

| | Décision | Implémentation |
|---|---|---|
| G-01 | Heure unité unique, 1 JH = 8 h, tarif horaire proposé à TJM/8 et modifiable | `HEURES_PAR_JOUR` dans `core/enums.py` ; `db.heures_par_jour()` renvoie la constante ; `tjm_heure` reste saisissable |
| G-02 | Imputation contractuelle indépendante de `facturable`, vraie par défaut | `entries.impute_contrat` ; filtre dans `expr_heures(True)` |
| G-03 | Allocations conservées pour l'affectation ; volume du Task Order = référence contractuelle | `calculer_consommation()` par couple maintenu ; seuils portés par `consommation_projet()` |
| G-04 | Timesheet mensuel : présélection, sélection manuelle, mémorisation | `generer_timesheet(entry_ids=…)` ; table `timesheet_selections` |
| G-05 | Historique et factures émises préservés, aucune conversion silencieuse | snapshots lus tels quels ; refus explicite des jours plutôt que conversion |
| G-06 | Seul l'admin accorde des JH et clôture | `require_action("administration")` sur `ui/config_ui.py` |
| G-07 | Dépassement imputable bloqué | `valider_entree()` + `solde_contractuel(verrouiller=True)` |
| G-08 | Statut `clos` conservé, deux motifs | `projects.motif_cloture` ENUM nullable |
| G-09 | Solde restant annoncé avant clôture | `avertissement_cloture()` renvoie une liste |
| G-10 | Périodes de facturation libres, sans calendrier administratif | inchangé, et contrôlé côté service au rattachement |
| G-11 | Une facture par expert, plusieurs Task Orders, plusieurs factures par mois | filtre Task Order exposé ; aucune contrainte d'unicité mensuelle |

### 9.2 Correctifs réalisés

| ID | Objet | État |
|---|---|---|
| CF-01 | Heure comme unité unique de saisie | ✅ |
| CF-02 | `jh_supplementaires` + octroi tracé, volume initial conservé | ✅ |
| CF-03 | Calcul unique en heures au niveau Task Order | ✅ |
| CF-04 | `impute_contrat`, indépendant de `facturable` | ✅ |
| CF-05 | `motif_cloture` (épuisement / achèvement) | ✅ |
| CF-06 | Solde restant annoncé avant clôture | ✅ |
| CF-07 | Sélection manuelle des tâches du timesheet | ✅ |
| CF-08 | Mémorisation de la sélection mensuelle | ✅ |
| CF-09 | `invoice_labor.entry_id` pour le rapprochement | ✅ |
| CF-10 | Contrôles côté service : projet clos, période de facture | ✅ |
| CF-11 | Migrations numérotées, réexécutables, MySQL 8.4 | ✅ |

Ce que le diagnostic avait relevé comme l'écart le plus important — trois
chiffres de consommation coexistant — est clos : un test vérifie que
dashboard, supervision et référence contractuelle donnent la même valeur pour
chaque projet.

Le JH n'est plus un pivot de calcul : le diagnostic avait mesuré 13 h
imputées restituées en 12,96 h. Tout est tenu en heures, les JH étant dérivés
à l'affichage.

### 9.3 Tests exécutés

**168 cas pour 148 fonctions, tous passés**, dont les 3 tests PDF réellement
exécutés (LibreOffice présent), et les 8 tests de démarrage qui exécutent
`app.py` et rendent les 8 écrans.

| Exigence du sprint | Résultat |
|---|---|
| 50 JH = 400 heures | ✅ exécuté |
| Imputation indépendante de la facturabilité, 4 combinaisons | ✅ exécuté |
| Exactitude des soldes (modification, suppression) | ✅ exécuté — 11 h puis 5 h exactement |
| Blocage des dépassements (3 h restantes : 2 ✔, 3 ✔, 5 ✘) | ✅ exécuté |
| Tâche non imputable acceptée sur projet actif | ✅ exécuté |
| Correction réduisant la consommation toujours possible | ✅ exécuté |
| Duplication | ✅ exécuté |
| Ajout de JH supplémentaires, volume initial conservé | ✅ exécuté |
| Deux motifs de clôture, effacement à la réouverture | ✅ exécuté |
| Sélection mensuelle du timesheet (3 tâches / 21,5 h) | ✅ exécuté |
| Sélection vide distincte d'une absence de sélection | ✅ exécuté |
| Facturation anticipée et multi-Task-Orders | ✅ exécuté |
| Protection contre la double facturation | ✅ exécuté |
| Intégrité des exports Excel et PDF, modèles inchangés | ✅ exécuté |
| **Compatibilité MySQL des migrations et du verrou transactionnel** | ⚠️ **NON EXÉCUTÉ** — aucun moteur MySQL accessible depuis l'environnement d'analyse. Tests menés sur SQLite |

### 9.4 Migrations nécessaires

`deploy/mysql/migrations/001_socle_horaire_contractuel.sql`, appliquée par
`deploy/mysql/migrations/apply.sh` :

```bash
MYSQL_CONTAINER=tcpayment-db bash deploy/mysql/migrations/apply.sh --dry-run
MYSQL_CONTAINER=tcpayment-db bash deploy/mysql/migrations/apply.sh
```

Ajoute `projects.jh_supplementaires` (défaut 0), `projects.motif_cloture`
(NULL), `entries.impute_contrat` (défaut 1), `invoice_labor.entry_id` (NULL),
rend `alerts.user_id` nullable, et crée `timesheet_selections`. Les valeurs
par défaut reproduisent le comportement antérieur : **aucun solde historique
ne change, aucune facture émise n'est touchée.**

Réexécutable sans effet, les contrôles passant par `information_schema`. Une
table `schema_migrations` tient l'historique. **Non appliquée** : la mission
interdisait de toucher à la base de production.

Sur une installation neuve, `bootstrap()` crée directement le schéma complet
et la migration n'a rien à faire.

### 9.5 Points isolés et blocages

| # | Point | Nature |
|---|---|---|
| 1 | **Tâches historiques en jours non encore facturées** — une nouvelle facture les refuse, une conversion d'office étant une conversion silencieuse écartée par G-05. Elles restent lisibles, et consomment toujours du volume via leur snapshot. Si la production en contient, une décision est à prendre : les régulariser à part, ou les convertir explicitement. | **isolé, sans bloquer le reste** |
| 2 | **Verrou transactionnel non éprouvé sous MySQL** — `SELECT ... FOR UPDATE` est posé dans `solde_contractuel(verrouiller=True)`, sans effet sous SQLite, qui sérialise déjà les écritures. À éprouver sur le moteur cible, avec deux saisies simultanées. | **à vérifier en recette** |
| 3 | **Migration non appliquée** — état réel de la base non accessible depuis l'environnement d'analyse. | **à exécuter en recette** |

Aucun blocage de développement : les trois blocs ont été menés à terme.

### 9.6 Commit de livraison

| | |
|---|---|
| Branche | `claude/prompt-detail-74bqi9` |
| Commits du sprint | 5, de `15a4ae0` à ce commit |
| Dernier commit de code | `33ca302` |

Commits : socle horaire et contractuel · timesheet et facturation ·
interfaces · tests · ce journal.

### 9.7 Prêt pour la recette

L'application est fonctionnellement conforme aux directives et entièrement
testée. Deux étapes la séparent de la mise en service :

1. appliquer la migration 001 sur la base cible ;
2. éprouver le verrou de concurrence sous MySQL, et trancher le point 1
   ci-dessus si des tâches historiques en jours existent en production.

Le déploiement reste manuel, conformément au périmètre : `deploy/stack/` et
`deploy/mysql/` sont inchangés et opérationnels.

---

## 10. Hotfix V2 avant recette (29/11/2026)

Quatre écarts relevés par la revue du code sur `739aa19`, tous corrigés.

| ID | Écart | Correctif |
|---|---|---|
| HF-01 | G-01 appliqué à moitié : deux champs de tarif indépendants, et tarifs stockés sur 2 décimales — un TJM de 333 donnait 332,96 USD pour 8 h | Type `TAUX = Numeric(14,6)` sur `users.tjm_heure`, `entries.taux_applique`, `invoice_labor.taux` ; `tarif_horaire_propose()` = TJM / 8 sans arrondi, pré-rempli et personnalisable ; format `"$"#,##0.00##` sur la colonne Rate |
| HF-02 | `FOR UPDATE` sur le projet suivi d'une agrégation ordinaire : sous MySQL REPEATABLE READ, celle-ci reste servie depuis l'instantané de la transaction | `heures_consommees_projet(verrouiller=True)` lit les tâches en `FOR UPDATE` et somme en Python ; `solde_contractuel()` relit le projet après verrouillage ; `accorder_jh_supplementaires()` suit la même discipline |
| HF-03 | `attacher_entrees()` écrivait au fil de la boucle, sans verrou ni atomicité ; `creer_brouillon()` laissait un brouillon parasite ; la reprise sur conflit de numérotation annulait toute la transaction | Lecture en `FOR UPDATE` par identifiants triés, contrôle complet avant toute écriture ; points de reprise sur la création de brouillon et sur l'attribution du numéro ; `emettre()` rejoue les contrôles d'éligibilité |
| HF-04 | `apply.sh --dry-run` créait `schema_migrations` | Mode strictement en lecture seule, y compris sans la table : sa présence est consultée dans `information_schema` |

### 10.1 Précision des tarifs

Un TJM à deux décimales divisé par 8 compte au plus cinq décimales
(1/800 = 0,00125) : six suffisent toujours. Les colonnes de **montant**
restent au centime — seul le montant final est arrondi, jamais le tarif en
amont.

Test obligatoire du hotfix, exécuté : **TJM 333 USD → tarif 41,625 USD →
8 heures = 333,00 USD**, concordant en base, dans le classeur Excel et dans
le PDF. Les modèles Excel restent binairement inchangés.

### 10.2 Tests

**186 cas, tous exécutés et au vert**, dont 18 ajoutés sur ces quatre points.

| Vérification | Résultat |
|---|---|
| TJM 333 → 41,625 → 8 h = 333,00 (base, Excel, PDF) | ✅ exécuté |
| Précision du tarif conservée à l'aller-retour en base | ✅ exécuté |
| `FOR UPDATE` présent sur le projet **et** sur l'agrégation, sous dialecte MySQL | ✅ exécuté |
| Propagation du verrou jusqu'à l'agrégation | ✅ exécuté |
| Rattachement refusé ne laisse rien de partiel | ✅ exécuté |
| Brouillon échoué ne laisse aucune facture | ✅ exécuté |
| Tâche non rattachable à deux factures | ✅ exécuté |
| Émission recontrôlant un brouillon modifié | ✅ exécuté |
| Conflit de numérotation sans perte des lignes figées ni du statut | ✅ exécuté |
| `--dry-run` strictement en lecture seule, journal absent compris | ✅ exécuté (docker et mysql simulés) |
| Migrations sans syntaxe MariaDB ni instruction destructrice | ✅ exécuté |
| **Concurrence réelle sous MySQL : 3 h restantes, deux saisies simultanées de 2 h** | ⚠️ **NON EXÉCUTÉ** — SQLite sérialise déjà les écritures et traite `FOR UPDATE` comme un no-op ; aucun moteur MySQL accessible. Le SQL émis est vérifié, le comportement reste à éprouver en recette |

### 10.3 Migrations

`001_socle_horaire_contractuel.sql` puis `002_precision_tarif_horaire.sql`,
toutes deux réexécutables et sans instruction destructrice. Élargir une
précision laisse les valeurs intactes : `41.62` devient `41.620000`, et les
factures émises conservent exactement leurs montants.

```bash
MYSQL_CONTAINER=tcpayment-db bash deploy/mysql/migrations/apply.sh --dry-run
MYSQL_CONTAINER=tcpayment-db bash deploy/mysql/migrations/apply.sh
```

**Non appliquées** : la mission interdisait de toucher à la production.

### 10.4 Blocages

Aucun blocage de développement. Deux points restent à éprouver en recette, sur
le moteur cible :

1. le scénario de concurrence contractuelle (deux saisies simultanées) ;
2. l'application des migrations 001 et 002.

Le point isolé du sprint précédent reste ouvert : les tâches historiques
exprimées en jours et non encore facturées sont refusées sur une nouvelle
facture, une conversion d'office étant écartée par G-05.

### 10.5 Commit de livraison

| | |
|---|---|
| Branche | `claude/prompt-detail-74bqi9` |
| Commit du hotfix | `c18531b` |
