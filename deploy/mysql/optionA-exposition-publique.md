# Option A — garder l'app sur Streamlit Cloud et exposer MySQL

> **Ce n'est pas l'option recommandée.** Lire d'abord « Pourquoi l'option B »
> dans le README. Ce document existe pour que l'option A soit faisable
> proprement si elle est retenue malgré tout.

## Ce qui rend cette option coûteuse

**Le port doit être ouvert au monde entier.** Streamlit Community Cloud ne
publie aucune plage d'adresses de sortie stable : il n'y a rien à autoriser
dans `ufw`. La règle est donc `allow from any`. N'importe qui sur Internet
atteint alors la poignée de main d'authentification MySQL, et la seule défense
restante est le mot de passe de `suivi_app`.

**Traefik ne peut pas aider.** Le protocole MySQL démarre en clair puis bascule
en TLS, à la manière d'un STARTTLS : Traefik ne peut pas terminer ce TLS. Un
routeur TCP en `tls.passthrough` fonctionnerait, mais il ne ferait que relayer
des octets — le chiffrement reste entièrement à la charge de MySQL. Autant
publier le port directement.

**La génération PDF reste à vérifier.** `core/pdf.py` appelle LibreOffice
headless. Sur Community Cloud, un `packages.txt` contenant `libreoffice-calc`
installe bien le paquet, mais l'app dispose d'environ 1 Go de mémoire et la
conversion peut y échouer. La présence de `reportlab` et `fpdf2` dans
`requirements.txt`, qu'aucune ligne de code n'utilise, suggère que le problème
a déjà été rencontré. L'option B supprime la question : LibreOffice 24.2 est
dans l'image, et c'est la version avec laquelle le rendu a été vérifié.

## 1. Choisir le certificat

### Variante 1 — certificat auto-signé de MySQL (le plus simple)

MySQL 8 génère seul, au premier démarrage, `ca.pem`, `server-cert.pem` et
`server-key.pem` dans son répertoire de données. Rien à installer.

Le CN de ce certificat vaut `MySQL_Server_<version>_Auto_Generated_...` : il ne
porte aucun nom de domaine. La vérification du nom d'hôte est donc impossible,
d'où `ssl_mode = "verify-ca"` côté app, qui vérifie la chaîne sans le nom.
C'est le cas d'usage exact de ce mode.

Récupérer le CA à coller dans `ca_cert` :

```bash
docker exec "$MYSQL_CONTAINER" cat /var/lib/mysql/ca.pem
```

Vérifier au passage que MySQL a bien activé TLS :

```bash
docker exec -it "$MYSQL_CONTAINER" mysql -uroot -p -e \
  "SHOW VARIABLES WHERE Variable_name IN ('have_ssl','ssl_ca','ssl_cert','ssl_key');"
```

`have_ssl = YES` et les trois chemins renseignés : rien d'autre à faire.

### Variante 2 — certificat Let's Encrypt (plus strict)

Un certificat émis pour `mysql.hbnfactory.cloud` permet
`ssl_mode = "verify-identity"`, qui vérifie **aussi** le nom d'hôte. `ca_cert`
reste alors commenté : l'autorité Let's Encrypt est déjà connue du magasin
système, sur lequel les modes `verify-*` s'appuient à défaut de `ca_cert`.

Traefik détient déjà des certificats dans son `acme.json`. En extraire un
suppose que Traefik en ait obtenu un pour ce nom précis, ce qui n'arrive que
s'il existe un routeur sur ce `Host`. Deux chemins :

* déclarer un routeur HTTP factice sur `mysql.hbnfactory.cloud` le temps que
  Traefik obtienne le certificat, puis utiliser `extract-traefik-cert.sh` ;
* ou, plus propre, obtenir un certificat dédié avec `certbot` en mode DNS, sans
  toucher à Traefik.

Les certificats Let's Encrypt expirent tous les 90 jours : **il faut un
renouvellement automatique qui recopie les fichiers et redémarre MySQL**, sinon
l'app perd la base à l'expiration. C'est la charge récurrente que la variante 1
évite, et une raison de plus de préférer l'option B.

## 2. Exposer le port

Publier MySQL sur un port dédié plutôt que 3306, ce qui écarte le bruit de fond
des scanners automatiques. Ce n'est pas une mesure de sécurité, seulement de
confort de journaux.

Dans le `docker-compose.yml` du service MySQL :

```yaml
    ports:
      - "33061:3306"
```

Puis `docker compose up -d` sur ce service.

## 3. Imposer TLS côté serveur

`REQUIRE SSL` sur l'utilisateur (ce que fait `EXPOSE_PUBLIC=1` dans
`01_create_db.sh`) suffit à protéger ce compte. Pour imposer TLS à **toutes**
les connexions :

```sql
SET PERSIST require_secure_transport = ON;
```

À ne faire qu'après avoir vérifié qu'aucun autre service du VPS ne joint cette
base en clair — sinon ils cassent tous d'un coup.

## 4. Pare-feu

```bash
sudo ufw allow 33061/tcp comment 'MySQL suivi-tangerine (Streamlit Cloud)'
sudo ufw status verbose
```

Il n'y a pas de `from <adresse>` à ajouter : les adresses de sortie de
Streamlit Cloud ne sont pas connues à l'avance.

Pour réduire la surface, `fail2ban` sur les échecs d'authentification MySQL :

```bash
sudo apt-get install -y fail2ban
# puis activer le jail mysqld-auth, qui lit le journal d'erreurs de MySQL
```

## 5. Secrets

Dans `deploy/mysql/secrets.toml.hbnfactory.example`, décommenter le bloc
« OPTION A », commenter le bloc « OPTION B », et coller le tout dans
Streamlit Cloud → Manage app → Settings → Secrets.

`host` vaut `mysql.hbnfactory.cloud` et `port` le port publié (`33061`
ci-dessus), pas le port interne du conteneur.

## 6. Vérifier le chiffrement effectif

Depuis l'app une fois connectée, ou en local avec les mêmes secrets :

```sql
SHOW STATUS LIKE 'Ssl_cipher';
```

Une valeur vide signifie que la connexion n'est **pas** chiffrée, malgré le
réglage : reprendre au point 1.
