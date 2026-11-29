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
  mysql/                   inspection du VPS, création de la base, sauvegarde
  app/                     image Docker et service Traefik (option B)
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

Le MySQL Aiven gratuit ferme le 21/12/2026. La base ne contient aucune donnée
saisie : il n'y a **rien à migrer**. On repart d'une base vide, et `bootstrap()`
crée les 11 tables et l'administrateur initial au premier lancement.

Tout est dans `deploy/`. Aucun script ne suppose quoi que ce soit du VPS :
`deploy/mysql/00_inspect.sh` relève les valeurs, les autres les reçoivent.

### Décision : B — l'app sur le VPS, MySQL du VPS, `tcpayment.hbnfactory.cloud`

Arrêté le 29/11/2026. L'app quitte Streamlit Community Cloud ; MySQL reste
celui déjà installé sur le VPS et n'est exposé sur aucun port public. L'option
A n'est pas retenue : sa documentation reste pour mémoire dans
`deploy/mysql/optionA-exposition-publique.md`.

| | A — app sur Streamlit Cloud (écartée) | **B — app sur le VPS (retenue)** |
|---|---|---|
| Exposition de MySQL | port ouvert à tout Internet | aucune : réseau Docker privé |
| TLS du lien base | à la charge de MySQL, certificat à gérer | sans objet |
| HTTPS de l'app | fourni par Streamlit Cloud | fourni par Traefik, déjà en place |
| Génération PDF | **à vérifier** (voir plus bas) | LibreOffice 24.2 dans l'image |
| Renouvellement de certificat | tous les 90 jours en variante Let's Encrypt | assuré par Traefik |
| Déploiement | automatique au push | `bash deploy/app/deploy.sh` |

Trois raisons décident :

**Le port MySQL devrait être ouvert au monde entier.** Streamlit Community
Cloud ne publie aucune plage d'adresses de sortie stable : il n'y a rien à
restreindre dans `ufw`. La règle serait `from any`, et la seule défense
restante le mot de passe de `suivi_app`. En option B, MySQL ne quitte jamais
le réseau Docker.

**La génération PDF.** `core/pdf.py` appelle LibreOffice headless, absent de
Streamlit Community Cloud. Un `packages.txt` l'installerait, mais l'app y
dispose d'environ 1 Go de mémoire et la conversion peut échouer. Indice : le
dépôt contient `reportlab` et `fpdf2` dans `requirements.txt`, qu'**aucune
ligne de code n'utilise** — le problème semble avoir déjà été rencontré. En
option B la question disparaît : LibreOffice 24.2 est dans l'image, et c'est
la version avec laquelle le rendu des deux modèles a été vérifié. Les deux
dépendances inutilisées peuvent alors être retirées.

**Traefik ne peut pas servir d'intermédiaire pour MySQL.** Le protocole démarre
en clair puis bascule en TLS, à la manière d'un STARTTLS : Traefik ne peut pas
terminer ce TLS. Un routeur TCP en `tls.passthrough` ne relaierait que des
octets, le chiffrement restant entièrement à la charge de MySQL.

Ces trois raisons ont décidé de l'option B. `deploy/mysql/optionA-exposition-publique.md`
conserve le détail de l'option A — choix du certificat, contenu de `ca_cert`,
règles `ufw` — au cas où elle reviendrait sur la table.

### Marche à suivre

Les commandes sont à lancer sur le VPS, dans l'ordre. `$MYSQL_CONTAINER` est le
nom relevé à l'étape 1.

**1. Relever la configuration du VPS** — ne modifie rien.

```bash
git clone -b claude/prompt-detail-74bqi9 \
  https://github.com/zaklearn/suivitangerinecentral.git /srv/suivi-tangerine/suivitangerinecentral
cd /srv/suivi-tangerine/suivitangerinecentral
bash deploy/mysql/00_inspect.sh | tee /tmp/inspect.txt
```

En retenir : le nom du conteneur de base, le moteur et sa version, ses réseaux
Docker, le réseau de Traefik, son entryPoint HTTPS et son resolver ACME.

La cible est **MySQL 8.x**. Si c'est MariaDB, tout fonctionne quand même :
`01_create_db.sql` demande explicitement `utf8mb4_unicode_ci`, qui existe sous
les deux moteurs, au lieu du `utf8mb4_0900_ai_ci` propre à MySQL 8. Deux points
à surveiller alors : la colonne `audit_log.detail`, de type `JSON`, que MariaDB
traite comme un `LONGTEXT` avec contrainte — sans effet sur l'app, qui n'y fait
aucune requête JSON ; et les `ENUM` natifs, identiques sur les deux moteurs.
Vérifier après le premier lancement que les 11 tables sont bien créées.

**2. Créer la base et l'utilisateur.**

```bash
export MYSQL_CONTAINER=<nom-relevé-à-l-étape-1>

# Revoir le SQL avant de l'exécuter — ne demande aucun secret :
bash deploy/mysql/01_create_db.sh --dry-run

# Puis pour de vrai. Laisser le mot de passe vide pour en générer un ;
# il n'est affiché qu'une fois, le copier aussitôt.
bash deploy/mysql/01_create_db.sh
```

Contrôle :

```bash
docker exec -i "$MYSQL_CONTAINER" mysql -uroot -p < deploy/mysql/02_verify.sql
```

La liste des tables est vide à ce stade : c'est normal, `bootstrap()` ne les
crée qu'au premier lancement de l'app.

**3. Déposer les secrets**, hors du dépôt, lisibles par leur seul propriétaire.

```bash
sudo mkdir -p /srv/suivi-tangerine
sudo cp deploy/mysql/secrets.toml.hbnfactory.example /srv/suivi-tangerine/secrets.toml
sudo nano /srv/suivi-tangerine/secrets.toml   # bloc OPTION B ; renseigner les CHANGEME
sudo chmod 600 /srv/suivi-tangerine/secrets.toml
```

`host` est le **nom du conteneur MySQL**, pas `localhost` : `localhost`
désignerait le conteneur de l'app. `port` est le port interne, `3306`, et non un
port publié sur l'hôte. `ssl_mode = "disabled"` : le trafic ne quitte pas le
réseau Docker.

**4. Configurer et démarrer l'app.**

```bash
cd deploy/app
cp .env.example .env
nano .env        # noms de réseau, entryPoint, resolver, chemin des secrets
docker compose up -d --build
docker compose logs -f suivi-app     # Ctrl-C pour quitter
```

Le premier build télécharge LibreOffice : compter quelques minutes.

Un enregistrement DNS `tcpayment.hbnfactory.cloud` doit pointer vers le VPS avant
que Traefik puisse obtenir le certificat.

**5. Test de bout en bout.**

```bash
# a. Le conteneur est sain
docker inspect -f '{{.State.Health.Status}}' suivi-tangerine      # -> healthy

# b. bootstrap() a créé les 11 tables
docker exec -i "$MYSQL_CONTAINER" mysql -uroot -p -e \
  "SELECT COUNT(*) AS tables_creees FROM information_schema.TABLES
    WHERE TABLE_SCHEMA='suivi_tangerine';"                        # -> 11

docker exec -i "$MYSQL_CONTAINER" mysql -uroot -p -e \
  "SELECT TABLE_NAME, TABLE_COLLATION FROM information_schema.TABLES
    WHERE TABLE_SCHEMA='suivi_tangerine' ORDER BY TABLE_NAME;"

# c. L'admin initial existe, avec changement de mot de passe exigé
docker exec -i "$MYSQL_CONTAINER" mysql -uroot -p -e \
  "SELECT nom, email, role, actif, must_change_pwd
     FROM suivi_tangerine.users;"                                 # -> must_change_pwd = 1

# d. La connexion est bien journalisée après l'étape suivante
docker exec -i "$MYSQL_CONTAINER" mysql -uroot -p -e \
  "SELECT action, entity, created_at FROM suivi_tangerine.audit_log
    ORDER BY id DESC LIMIT 5;"
```

Puis dans le navigateur, sur `https://tcpayment.hbnfactory.cloud` :

1. se connecter avec l'email et le mot de passe de `[bootstrap_admin]` ;
2. l'app ne propose **que** le changement de mot de passe — aucun autre écran
   n'est accessible tant que `must_change_pwd` vaut 1 ;
3. changer le mot de passe (10 caractères minimum, une lettre, un chiffre) ;
4. la navigation complète apparaît : Dashboard, Timesheet, Facturation,
   Supervision, Configuration, Utilisateurs, Intégrité, Mon compte ;
5. ouvrir **Intégrité** et lancer le contrôle : « Connexion base : OK » et
   aucune anomalie sur une base vide ;
6. créer un projet, une allocation et une entrée, puis générer le timesheet et
   demander le PDF : c'est ce qui prouve que LibreOffice fonctionne dans le
   conteneur.

Relancer ensuite la requête (d) : l'action `login`, puis `password_change`,
doivent y figurer.

**6. Sauvegarde.**

```bash
sudo install -m 700 deploy/mysql/backup.sh /usr/local/bin/suivi-backup.sh

# Un premier passage à la main, en acceptant l'absence de copie distante
# le temps de configurer rclone ou scp :
sudo MYSQL_CONTAINER="$MYSQL_CONTAINER" AUTORISER_SANS_COPIE=1 \
  /usr/local/bin/suivi-backup.sh
ls -l /srv/suivi-tangerine/backups/

# Puis la tâche planifiée :
sudo crontab -e      # coller deploy/mysql/crontab.example, adapté
sudo crontab -l
```

Le script **sort en erreur** si aucune copie hors du VPS n'a abouti, et suspend
alors la rotation : une sauvegarde qui ne vit que sur la machine qu'elle protège
ne protège de rien. Configurer `RCLONE_REMOTE` ou `SCP_TARGET`.

Restauration :

```bash
MYSQL_CONTAINER="$MYSQL_CONTAINER" bash deploy/mysql/restore.sh \
  /srv/suivi-tangerine/backups/suivi_tangerine-AAAAMMJJ-HHMMSS.sql.gz
```

Le script vérifie l'archive et son empreinte, affiche l'état courant de la base,
exige de taper `restaurer`, et prend un dump de sécurité avant d'écraser.

**7. Mises à jour ultérieures.**

```bash
cd /srv/suivi-tangerine/suivitangerinecentral
bash deploy/app/deploy.sh
```

### Secrets

Rien de sensible n'est versionné. `deploy/mysql/secrets.toml.hbnfactory.example`
et `deploy/app/.env.example` ne contiennent que des placeholders ;
`.gitignore` exclut `deploy/app/.env` et tout `secrets.toml`. Le fichier de
secrets réel vit dans `/srv/suivi-tangerine/`, en `chmod 600`, monté en lecture
seule dans le conteneur.

`01_create_db.sh` demande les deux mots de passe sans les afficher : ils ne
passent ni par `argv`, donc restent invisibles dans `ps`, ni par un fichier, ni
par l'historique du shell.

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
