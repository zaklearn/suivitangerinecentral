# Timesheet & Facturation — Tangerine Central, LLC

Application Streamlit multi-utilisateurs qui remplace les deux fichiers Excel
(Timesheet + Invoice) de Tangerine Central : chaque expert saisit son
timesheet, l'app calcule via son TJM, génère le **timesheet** et la **facture**
au format Excel **identique aux modèles d'origine** (+ PDF), stocke tout en
MySQL, affiche un dashboard et offre au deputy manager une supervision avec
alertes d'épuisement.

## Démarrage

```bash
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # puis renseigner
streamlit run app.py
```

Au premier lancement, `bootstrap()` crée les tables manquantes, la ligne de
configuration, et — si la table `users` est vide — l'administrateur initial
décrit dans `[bootstrap_admin]`, avec changement de mot de passe forcé.

La génération PDF repose sur **LibreOffice headless** (`soffice`). Sans lui,
le téléchargement Excel reste disponible et l'app le signale.

Pour le déploiement sur le VPS, voir
[Déploiement sur hbnfactory.cloud](#déploiement-sur-hbnfactorycloud).

### Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Les tests tournent sur SQLite jetable, sans service externe ; le code de
production ne contient aucune branche spécifique à SQLite, seule l'URL change
(`APP_DATABASE_URL`). Les tests PDF se désactivent d'eux-mêmes si LibreOffice
ou `pdftotext` sont absents.

## Architecture

```
app.py                     porte d'accès + navigation par rôle
core/
  models.py                11 tables ORM                        (M6)
  db.py                    engine MySQL, ssl_mode, bootstrap     (M6)
  integrity.py             les 5 règles d'intégrité             (M6)
  security.py  auth.py     bcrypt, matrice de permissions       (M1)
  audit.py                 journalisation audit_log
  config_service.py        paramètres, projets, allocations     (M2)
  entries_service.py       saisie et verrouillage               (M3)
  timesheet_export.py      remplissage du modèle timesheet      (M4)
  invoice_service.py       cycle de vie des factures            (M5)
  invoice_export.py        remplissage du modèle facture        (M5)
  metrics_service.py       agrégations SQL du dashboard         (M7)
  alerts_service.py        consommation, seuils, alertes        (M8)
  xlsx_utils.py            insertion de lignes, tables, fusions
  pdf.py                   conversion xlsx → pdf (LibreOffice)
ui/                        un module Streamlit par écran
templates/                 les deux modèles Excel d'origine
deploy/
  stack/                   pile Docker : app + MySQL dédié, labels Traefik
  mysql/                   sauvegarde, restauration, variante base partagée
```

## Les décisions structurantes, et où elles vivent dans le code

| Décision | Implémentation |
|---|---|
| MySQL, TLS réglable | `core/db.py` — `ssl_mode` (`disabled`/`require`/`verify-ca`/`verify-identity`), CA depuis `st.secrets` ou le magasin système |
| Jour **ou** heure, aucune conversion en facturation | `montant = quantite × taux_applique`, `core/entries_service.py` |
| TJM par expert, figé à la saisie | `entries.taux_applique`, snapshot pris dans `creer_entree()` |
| USD | `config.devise`, non modifiable en v1 |
| Rendu Excel identique, par remplissage | `core/xlsx_utils.py` ouvre le modèle, n'écrit que des valeurs |
| Option C | `entries.heures_par_jour_snap`, figé si `unite=jour` |
| Une ligne LABOR par entrée | `invoice_service.lignes_labor_brouillon()`, sans regroupement |

Modifier `heures_par_jour` (M2) ou un TJM ne retouche **aucune** entrée
existante : chaque entrée porte ses propres valeurs figées. C'est vérifié par
`test_snapshots_survivent_au_changement_de_config`.

## Trois formules fausses du modèle de facture, corrigées

Le modèle `TangerineCentral_InvoiceTemplate_Aug26.xlsx` produit, tel quel, une
facture arithmétiquement incorrecte. Observé en PDF avant correction :
`Hours 8 × Rate $100 = $750`, montant ODC vide, et **Total $4 700 au lieu de
$2 500**. Les trois correctifs sont dans `core/invoice_export.py` :

| Cellule | Dans le modèle | Conséquence | Correctif |
|---|---|---|---|
| `G27:G29` Amount ODC | référence `InvoiceDetails[[#This Row],[Hours]]`, hors du tableau LABOR | montant ODC vide | `=E{r}*F{r}` |
| `G30` sous-total ODC | `SUM(InvoiceDetails[Amount])`, la colonne du tableau **LABOR** | sous-total ODC = sous-total LABOR, donc `Total = G24+G30` compte le labor deux fois | `=SUM(G{premiere}:G{derniere})` sur la plage ODC |
| colonne `Hours` / `Units` | format `0` | une quantité de 7,5 s'affiche « 8 » en regard d'un montant calculé sur 7,5 | format `#,##0.##` (les entiers restent des entiers) |

Le premier point est signalé par le cahier des charges (§5.5) ; les deux
autres ont été trouvés en inspectant le modèle. Chacun a son test de
non-régression dans `tests/test_m5_facturation.py`, et le test PDF vérifie les
montants de bout en bout.

Hors ces trois points, **aucune cellule du modèle n'est restylée** :
`tests/test_m4_timesheet.py::test_fidelite_de_style` compare police, graisse,
fond, bordures, alignement, retour à la ligne et format de nombre de chaque
cellule du modèle avec celle du fichier produit, débordement inclus, et exige
zéro écart.

### Une seule entorse volontaire à la fidélité, côté timesheet

La colonne `Date` du modèle est au format `General` : une date y apparaîtrait
en numéro de série (`46296`). Le format `mm/dd/yyyy` est donc posé sur les
cellules de données de la colonne A. C'est la seule différence de style
mesurée avec le modèle.

## Numérotation des factures — un point à confirmer

Le cahier des charges demande le format `{prefixe}-{AAAA}-{seq:03d}` avec une
**séquence par expert et par année**, et `invoices.numero` UNIQUE. Ces trois
exigences sont incompatibles : sous un préfixe commun, deux experts obtiennent
`TC-2026-001` la même année et la contrainte d'unicité saute.

Deux modes sont donc implémentés, dans `config.mode_numerotation` :

* **`par_expert`** (défaut) — `{prefixe}-{code}-{AAAA}-{seq:03d}`, par exemple
  `TC-JD-2026-001`. Le code vient de `users.code_facture`, dérivé des
  initiales à la création et modifiable par l'admin. Chaque expert a sa série,
  et les numéros restent uniques.
* **`globale`** — `{prefixe}-{AAAA}-{seq:03d}`, la forme littérale du cahier
  des charges, avec une seule séquence pour tous les experts.

Le mode se change dans Configuration → Paramètres généraux. Le préfixe par
défaut est `TC`.

Deux champs ont été ajoutés au schéma M6 pour cela : `users.code_facture` et
`config.mode_numerotation`.

## Entrées rattachées à une facture

Le cahier des charges dit trois choses : la sélection porte sur les entrées
`invoice_id IS NULL` (§5.1.1), l'émission renseigne `invoice_id` (§5.1.2), et
annuler un brouillon « libère les entrées » (§5.1), tandis que M3 précise que
les entrées en brouillon « restent modifiables ». Lecture retenue, seule
cohérente avec les quatre phrases :

* la sélection dans un brouillon pose déjà `invoice_id` — c'est ce qui donne
  un sens à « libérer les entrées » à l'annulation ;
* une entrée rattachée à un **brouillon** reste modifiable, et le brouillon est
  recalculé ;
* une entrée rattachée à une facture **émise** est verrouillée.

Les lignes ODC vivent dans `invoice_odc` dès le brouillon : elles n'ont pas
d'autre support. Elles se figent à l'émission comme les lignes LABOR.

## Points remarqués, sans modification du code

* **`E24` additionne des heures et des jours.** La colonne `Hours` du modèle
  reçoit la quantité telle quelle, heures ou jours selon l'unité (décision 2).
  Le sous-total `E24` du modèle en fait donc une somme de grandeurs
  hétérogènes : `7,5 h + 2 j` s'affiche `9,5`. Les montants, eux, sont justes.
  À confirmer : faut-il laisser ce sous-total, ou le vider ?
* **`G32` (Advance) est au format `General`** dans le modèle : une avance de
  250 s'affiche `250` et non `$250.00`, à côté de montants en devise. Laissé
  tel quel par fidélité.
* **Le modèle de timesheet n'est pas en « ajuster à la page »** : 35 entrées
  donnent 7 pages en PDF. C'est le réglage d'impression du modèle d'origine.
* **Le tableau Excel du timesheet (`A8:E48`) couvre les lignes de signature.**
  Sans conséquence, mais c'est pourquoi sa référence est étendue de la même
  hauteur que les lignes insérées.

## Concurrence

Les écritures passent par `get_session()`, qui commite en sortie normale et
annule sur exception. `entries` et `invoices` portent `updated_at` géré par la
base. L'attribution d'un numéro de facture se fait dans la transaction
d'émission, avec reprise sur `IntegrityError` : deux émissions simultanées ne
produisent pas deux fois le même numéro, la seconde prend le suivant.

## Sécurité

* Mots de passe hachés **bcrypt coût 12** (`passlib`), jamais en clair en base,
  en logs ni en code. Au-delà de 72 octets le mot de passe est refusé plutôt
  que tronqué silencieusement par bcrypt.
* Échec de connexion : message générique, sans distinction entre email
  inconnu, compte désactivé et mot de passe faux. Vérification à vide sur un
  email inconnu, pour que le temps de réponse ne renseigne pas non plus.
* Compteur d'échecs en session, blocage au-delà de 5 tentatives.
* **Cloisonnement au niveau requête** : `auth.perimetre_user_id()` donne le
  filtre `user_id` à appliquer ; un expert ne peut pas charger les données
  d'un autre, même en forçant l'interface. Les panneaux non autorisés ne sont
  pas construits, pas seulement masqués.
* Aucun compte n'est supprimé : il est désactivé (`actif=0`), et le dernier
  administrateur actif ne peut pas l'être.
* `audit_log` filtre les champs sensibles avant écriture.
* Secrets uniquement via `st.secrets`, et `.streamlit/secrets.toml` est
  dans `.gitignore`.

## Déploiement sur hbnfactory.cloud

Le MySQL Aiven gratuit ferme le 21/12/2026. La base ne contenait aucune donnée
saisie : il n'y a **rien à migrer**. On repart d'une base vide, et `bootstrap()`
crée les 11 tables et l'administrateur initial au premier lancement.

### Architecture retenue (29/11/2026)

| | |
|---|---|
| **URL** | `https://tcpayment.hbnfactory.cloud` |
| **Hébergement** | VPS, pile Docker `hbn-tcpayment`, derrière le Traefik existant |
| **Base** | MySQL 8.4 **dédiée** (`tcpayment-db`), sur un réseau `internal`, sans port publié |
| **Plateforme** | `/opt/hbnfactory/platforms/tcpayment/`, selon la convention du VPS |
| **PDF** | LibreOffice 24.2 dans l'image de l'app |

L'app quitte Streamlit Community Cloud pour trois raisons. Le port MySQL y
aurait dû être ouvert à tout Internet — Streamlit Cloud ne publie aucune plage
d'adresses de sortie stable, il n'y a rien à restreindre dans un pare-feu. La
génération PDF y est hors d'atteinte, LibreOffice étant absent et l'app limitée
à ~1 Go de mémoire : c'est ce qui avait motivé l'ajout de `reportlab` et
`fpdf2`, jamais utilisés et depuis retirés. Enfin Traefik ne peut pas servir
d'intermédiaire TLS pour MySQL, dont le protocole démarre en clair avant de
basculer, à la manière d'un STARTTLS.

`deploy/mysql/optionA-exposition-publique.md` conserve le détail de l'option
écartée, au cas où elle reviendrait sur la table.

### Base dédiée, et ce que ça coûte

Le VPS héberge déjà trois bases : `gestcom-db` (MariaDB 11.4, Dolibarr),
`paie-db` et `hbn-portfolio-db-1` (MySQL 8.4.13). Loger `suivi_tangerine` dans
l'une d'elles n'aurait rien coûté en mémoire, mais aurait couplé deux projets
sans rapport : une restauration de l'une touche l'autre.

Une base dédiée a donc été retenue, conforme à la convention « une plateforme,
une pile » du VPS. La contrepartie est la mémoire : **1,4 Gio disponible sur
3,8 Gio**, Tangerine déjà plafonné à 1536m. D'où un dimensionnement mesuré
plutôt qu'estimé :

| Poste | Mesuré | Limite posée |
|---|---|---|
| Pile Python de l'app (streamlit, pandas, plotly, SQLAlchemy) | 173 Mo | — |
| LibreOffice, pic pendant une conversion PDF | 149 Mo (transitoire) | — |
| **Conteneur de l'app** | ~380 Mo au plus fort | `mem_limit: 640m` |
| **Conteneur MySQL** réglé serré (`performance_schema=OFF`, buffer pool 64 Mo) | ~200 Mo | `mem_limit: 320m` |
| **Total** | | **960 Mo** sur 1 434 Mo |

`deploy/stack/mysql/my.cnf` porte ce réglage. `performance_schema` à lui seul
réservait 150 à 250 Mo pour une instrumentation dont l'app ne fait aucun usage.

### Arborescence de la plateforme

```
/opt/hbnfactory/platforms/tcpayment/
├── app/          clone git — mis à jour par git pull, jamais modifié à la main
├── .env          nommage, sans aucun secret                            0640
├── secrets/      db_root_password, db_app_password, secrets.toml       0700/0600
├── data/mysql/   données de la base                                    0700
└── backups/      dumps quotidiens
```

`secrets/` et `data/` sont **hors du clone** : aucune opération git ne peut les
atteindre. Les mots de passe de la base ne sont connus de personne — MySQL les
lit dans `secrets/`, l'app lit le même mot de passe dans `secrets.toml`, que
`bootstrap-secrets.sh` écrit depuis la même source.

### Marche à suivre

Tout en root sur le VPS.

**1. Préparer la plateforme** — clone, `.env`, secrets, contrôles préalables.

`install.sh` se termine par `preflight.sh`, qui refuse de laisser démarrer une
pile dont un montage manque. C'est nécessaire parce que Docker, faute de
source, crée un **répertoire** à la place d'un fichier monté au lieu
d'échouer : le conteneur démarre alors et plante en lisant un répertoire là où
il attend un fichier. `compose.yaml` pose `create_host_path: false` sur les
cinq fichiers montés, et `preflight.sh` détecte les répertoires déjà créés par
erreur.

```bash
git clone -b claude/prompt-detail-74bqi9 \
  https://github.com/zaklearn/suivitangerinecentral.git /tmp/tcpayment-src
bash /tmp/tcpayment-src/deploy/stack/install.sh
```

Le script demande le nom et l'email de l'administrateur initial, génère les
mots de passe, et affiche **une seule fois** celui de la première connexion :
le noter. Il vérifie ensuite que le réseau `hbn-proxy` existe, que
`tcpayment.hbnfactory.cloud` résout vers ce VPS, et que la mémoire disponible
suffit.

`.env` arrive prérempli avec les valeurs relevées sur le VPS : réseau
`hbn-proxy`, entryPoint `websecure`, resolver **`le`** — il s'appelle bien `le`
et non `letsencrypt` — et le middleware `hbn-secure-headers@file`, déjà
appliqué au routeur `tangerine`.

**2. Démarrer.** Le premier build télécharge LibreOffice : quelques minutes.

```bash
PLATEFORME=/opt/hbnfactory/platforms/tcpayment
docker compose --project-directory "$PLATEFORME" \
               -f "$PLATEFORME/app/deploy/stack/compose.yaml" up -d --build
docker compose --project-directory "$PLATEFORME" \
               -f "$PLATEFORME/app/deploy/stack/compose.yaml" logs -f
```

**3. Test de bout en bout.**

```bash
PLATEFORME=/opt/hbnfactory/platforms/tcpayment

# a. Les deux conteneurs sont sains
docker inspect -f '{{.Name}} {{.State.Health.Status}}' tcpayment-db tcpayment-app

# b. bootstrap() a créé les 11 tables
docker exec -i tcpayment-db sh -c \
  'MYSQL_PWD="$(cat /run/secrets/db_root_password)" mysql -uroot -N -B -e "
     SELECT COUNT(*) FROM information_schema.TABLES
      WHERE TABLE_SCHEMA=\"suivi_tangerine\";"'          # -> 11

# c. L'admin initial existe, changement de mot de passe exigé
docker exec -i tcpayment-db sh -c \
  'MYSQL_PWD="$(cat /run/secrets/db_root_password)" mysql -uroot -e "
     SELECT nom, email, role, actif, must_change_pwd FROM suivi_tangerine.users;"'

# d. Les droits de suivi_app sont bien bornés (pas de DROP)
docker exec -i tcpayment-db sh -c \
  'MYSQL_PWD="$(cat /run/secrets/db_root_password)" mysql -uroot -e "
     SHOW GRANTS FOR \"suivi_app\"@\"%\";"'

# e. Mémoire réellement consommée
docker stats --no-stream tcpayment-db tcpayment-app
```

Puis dans le navigateur, sur `https://tcpayment.hbnfactory.cloud` :

1. se connecter avec l'email et le mot de passe affichés par
   `bootstrap-secrets.sh` ;
2. l'app ne propose **que** le changement de mot de passe — aucun autre écran
   n'est accessible tant que `must_change_pwd` vaut 1 ;
3. changer le mot de passe (10 caractères minimum, une lettre, un chiffre) ;
4. la navigation complète apparaît : Dashboard, Timesheet, Facturation,
   Supervision, Configuration, Utilisateurs, Intégrité, Mon compte ;
5. ouvrir **Intégrité** et lancer le contrôle : « Connexion base : OK » et
   aucune anomalie sur une base vide ;
6. créer un projet, une allocation et une entrée, générer le timesheet, puis
   **demander le PDF** — c'est le seul test qui prouve que LibreOffice
   fonctionne dans le conteneur.

Enfin, vérifier que la connexion est tracée :

```bash
docker exec -i tcpayment-db sh -c \
  'MYSQL_PWD="$(cat /run/secrets/db_root_password)" mysql -uroot -e "
     SELECT action, entity, created_at FROM suivi_tangerine.audit_log
      ORDER BY id DESC LIMIT 5;"'
```

`login` puis `password_change` doivent y figurer.

**4. Sauvegarde.**

```bash
install -m 700 /opt/hbnfactory/platforms/tcpayment/app/deploy/mysql/backup.sh \
  /usr/local/bin/tcpayment-backup.sh

# Premier passage à la main, en acceptant l'absence de copie distante
# le temps de configurer rclone ou scp :
AUTORISER_SANS_COPIE=1 /usr/local/bin/tcpayment-backup.sh
ls -l /opt/hbnfactory/platforms/tcpayment/backups/

crontab -e      # coller deploy/mysql/crontab.example, adapté
crontab -l
```

Le script lit le mot de passe root dans `/run/secrets/db_root_password`, à
l'intérieur du conteneur : rien de nouveau n'est stocké. Il **sort en erreur**
et suspend la rotation si aucune copie hors du VPS n'a abouti — une sauvegarde
qui ne vit que sur la machine qu'elle protège ne protège de rien.

Restauration :

```bash
bash /opt/hbnfactory/platforms/tcpayment/app/deploy/mysql/restore.sh \
  /opt/hbnfactory/platforms/tcpayment/backups/suivi_tangerine-AAAAMMJJ-HHMMSS.sql.gz
```

**5. Mises à jour ultérieures.**

```bash
bash /opt/hbnfactory/platforms/tcpayment/app/deploy/stack/deploy.sh
```

`deploy.sh` commence par `preflight.sh` : rien n'est reconstruit si un montage
est absent ou du mauvais type.

**Diagnostic**, à tout moment, sans rien modifier :

```bash
bash /opt/hbnfactory/platforms/tcpayment/app/deploy/stack/preflight.sh
```

Il vérifie l'existence et le type des cinq fichiers montés, la présence du
réseau Traefik, la résolution DNS, la mémoire disponible, et que le mot de
passe de `secrets.toml` est bien celui que lit MySQL — une divergence
empêcherait l'app de se connecter sans message explicite.

### Points de vigilance propres à ce VPS

* **Un redémarrage est en attente** (mise à jour du noyau). Le faire **avant**
  de déployer, pour ne pas confondre un incident de déploiement avec un effet
  du reboot.
* **`ufw` est inactif.** L'option retenue n'exige l'ouverture d'aucun port, donc
  rien à faire ici ; mais la machine n'a aucun pare-feu, et 22/80/443 sont
  exposés. À traiter séparément.
* **Le cron `docker-image-prune` de 00:10**, signalé dans
  `TANGERINE_PROJECT_STATE.md`, supprime les images qu'aucun conteneur ne
  référence. `tcpayment-app:latest` reste référencée par un conteneur en
  service : elle survit. Après un `deploy.sh`, l'ancienne couche devient
  orpheline et sera nettoyée — c'est le comportement souhaité.
* **MySQL 8.4 désactive `mysql_native_password`.** L'utilisateur est donc créé
  en `caching_sha2_password`, que PyMySQL gère hors TLS par échange de clé RSA
  (vérifié dans son code). Rien à configurer.

### Secrets

Rien de sensible n'est versionné. `deploy/stack/env.example` et
`deploy/mysql/secrets.toml.hbnfactory.example` ne contiennent que du nommage et
des placeholders ; `.gitignore` exclut `.env` et tout `secrets.toml`.

Les mots de passe sont générés par `bootstrap-secrets.sh` en `[A-Za-z0-9]` sur
32 caractères — ~190 bits, et aucun caractère à échapper, ni en SQL, ni en
TOML, ni dans l'URL de connexion. Le script **refuse d'écraser** des secrets
existants : les régénérer après l'initialisation de MySQL rendrait la base
inaccessible.

## Couverture des critères d'acceptation

| Module | Fichier de tests |
|---|---|
| M6 — bootstrap, snapshots, intégrité | `tests/test_m6_db_integrity.py` |
| M1 — gate, rôles, cloisonnement, mots de passe | `tests/test_m1_auth.py` |
| M2 / M3 — config, allocations, saisie, verrouillage | `tests/test_m2_m3_saisie.py` |
| M4 — fidélité, formule `SUBTOTAL`, débordement | `tests/test_m4_timesheet.py` |
| M5 — cycle de vie, numérotation, rendu, correctifs | `tests/test_m5_facturation.py` |
| M7 / M8 — métriques, seuils, alertes, extras | `tests/test_m7_m8_supervision.py` |
| PDF de bout en bout | `tests/test_pdf.py` |
| Démarrage de l'app et gating par rôle | `tests/test_app_smoke.py` |

`tests/test_app_smoke.py` exécute réellement `app.py` avec le harnais de test
de Streamlit : il vérifie que la porte d'accès bloque sans connexion, que
chaque rôle ne voit que ses écrans, et que **chacun des huit écrans se rend
sans exception**.
