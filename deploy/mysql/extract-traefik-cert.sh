#!/usr/bin/env bash
# Extrait d'acme.json de Traefik le certificat et la clé d'un nom d'hôte,
# pour les donner à MySQL (option A, variante Let's Encrypt).
#
#   ACME_JSON=/srv/traefik/acme.json bash extract-traefik-cert.sh mysql.hbnfactory.cloud
#
# N'écrit rien dans le dépôt : les fichiers vont dans un répertoire temporaire
# dont le chemin est affiché. La clé privée est créée en 600.
set -euo pipefail

HOTE="${1:-}"
ACME_JSON="${ACME_JSON:-/srv/traefik/acme.json}"

if [ -z "${HOTE}" ]; then
  echo "Usage : ACME_JSON=<chemin> bash $0 <nom-d-hote>" >&2
  exit 1
fi
command -v jq >/dev/null || { echo "jq est requis : sudo apt-get install -y jq" >&2; exit 1; }
[ -r "${ACME_JSON}" ] || { echo "Illisible : ${ACME_JSON} (essayer avec sudo)" >&2; exit 1; }

SORTIE="$(mktemp -d /tmp/mysql-tls-XXXXXX)"
chmod 700 "${SORTIE}"

# acme.json place les certificats sous <resolver>.Certificates[].
# Le nom du resolver variant d'une installation à l'autre, on parcourt tout.
if ! jq -e --arg h "${HOTE}" '
      [ .. | objects | select(has("domain") and has("certificate"))
        | select(.domain.main == $h or (.domain.sans // [] | index($h))) ] | length > 0
    ' "${ACME_JSON}" >/dev/null; then
  echo "Aucun certificat pour ${HOTE} dans ${ACME_JSON}." >&2
  echo "Traefik n'en obtient un que s'il existe un routeur sur ce Host." >&2
  echo "Noms présents :" >&2
  jq -r '[.. | objects | select(has("domain")) | .domain.main] | unique[]' "${ACME_JSON}" >&2
  exit 1
fi

jq -r --arg h "${HOTE}" '
  [ .. | objects | select(has("domain") and has("certificate"))
    | select(.domain.main == $h or (.domain.sans // [] | index($h))) ][0].certificate
' "${ACME_JSON}" | base64 -d > "${SORTIE}/server-cert.pem"

jq -r --arg h "${HOTE}" '
  [ .. | objects | select(has("domain") and has("key"))
    | select(.domain.main == $h or (.domain.sans // [] | index($h))) ][0].key
' "${ACME_JSON}" | base64 -d > "${SORTIE}/server-key.pem"

chmod 600 "${SORTIE}/server-key.pem"
chmod 644 "${SORTIE}/server-cert.pem"

# Le fichier de Traefik contient la feuille suivie de la chaîne intermédiaire.
# MySQL veut la feuille dans ssl-cert et la chaîne émettrice dans ssl-ca.
awk 'BEGIN{n=0} /BEGIN CERTIFICATE/{n++} n==1{print > "'"${SORTIE}"'/leaf.pem"} n>1{print > "'"${SORTIE}"'/chain.pem"}' \
  "${SORTIE}/server-cert.pem"
[ -s "${SORTIE}/chain.pem" ] || cp "${SORTIE}/server-cert.pem" "${SORTIE}/chain.pem"

echo "Extrait dans ${SORTIE} :"
ls -l "${SORTIE}"
echo
echo "Objet et validité du certificat :"
openssl x509 -in "${SORTIE}/leaf.pem" -noout -subject -dates 2>/dev/null || true
echo
cat <<'SUITE'
Suite, à adapter au conteneur MySQL :

  1. Copier leaf.pem, server-key.pem et chain.pem dans un volume lu par MySQL.
  2. Les donner à mysqld (my.cnf) :
         [mysqld]
         ssl-ca=/etc/mysql/tls/chain.pem
         ssl-cert=/etc/mysql/tls/leaf.pem
         ssl-key=/etc/mysql/tls/server-key.pem
     La clé doit appartenir à l'utilisateur mysql et être en 600.
  3. Redémarrer le conteneur, puis vérifier :
         SHOW VARIABLES WHERE Variable_name IN ('have_ssl','ssl_ca','ssl_cert');
  4. Côté app : ssl_mode = "verify-identity", ca_cert laissé commenté.

Le certificat expire dans 90 jours : prévoir un renouvellement automatique qui
recopie les fichiers et redémarre MySQL.
SUITE
