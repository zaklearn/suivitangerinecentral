#!/usr/bin/env bash
# Restauration d'une sauvegarde de suivi_tangerine.
#
#   MYSQL_CONTAINER=mysql bash deploy/mysql/restore.sh /chemin/suivi_tangerine-AAAAMMJJ-HHMMSS.sql.gz
#
# ÉCRASE la base. Le dump étant produit avec --add-drop-table --databases, il
# supprime et recrée chaque table avant de la remplir : tout ce qui a été saisi
# depuis la sauvegarde est perdu. Confirmation explicite exigée.
set -euo pipefail

ARCHIVE="${1:-}"
MYSQL_CONTAINER="${MYSQL_CONTAINER:-tcpayment-db}"
BASE="${BASE:-suivi_tangerine}"
CRED_FILE="${CRED_FILE:-/root/.suivi-backup.env}"
SECRET_ROOT="${SECRET_ROOT:-/run/secrets/db_root_password}"

[ -n "${ARCHIVE}" ] || { echo "Usage : MYSQL_CONTAINER=<nom> bash $0 <archive.sql.gz>" >&2; exit 1; }
[ -n "${MYSQL_CONTAINER}" ] || { echo "MYSQL_CONTAINER non défini." >&2; exit 1; }
[ -r "${ARCHIVE}" ] || { echo "Archive illisible : ${ARCHIVE}" >&2; exit 1; }
docker inspect "${MYSQL_CONTAINER}" >/dev/null 2>&1 \
  || { echo "Conteneur introuvable : ${MYSQL_CONTAINER}" >&2; exit 1; }

# --- Contrôles avant de toucher à quoi que ce soit ----------------------- #
echo "Vérification de l'archive…"
gzip -t "${ARCHIVE}" || { echo "Archive gzip corrompue." >&2; exit 1; }
if [ -r "${ARCHIVE}.sha256" ]; then
  (cd "$(dirname "${ARCHIVE}")" && sha256sum -c "$(basename "${ARCHIVE}").sha256") \
    || { echo "Empreinte SHA-256 incorrecte : archive altérée." >&2; exit 1; }
else
  echo "  (pas de fichier .sha256 à côté : empreinte non vérifiée)"
fi
zcat "${ARCHIVE}" | tail -5 | grep -q "Dump completed" \
  || { echo "Dump incomplet : « Dump completed » absent." >&2; exit 1; }
TABLES="$(zcat "${ARCHIVE}" | grep -c '^CREATE TABLE' || true)"
echo "  archive valide : ${TABLES} tables."

# --- Accès root ----------------------------------------------------------- #
if [ -r "${CRED_FILE}" ]; then
  # shellcheck disable=SC1090
  . "${CRED_FILE}"
fi

mysql_root() {
  # Le secret reste dans le conteneur quand celui-ci le détient déjà, sous
  # forme de fichier monté (pile tcpayment) ou de variable (image officielle).
  if docker exec "${MYSQL_CONTAINER}" sh -c "[ -r '${SECRET_ROOT}' ]" 2>/dev/null; then
    docker exec -i "${MYSQL_CONTAINER}" sh -c \
      "MYSQL_PWD=\"\$(cat '${SECRET_ROOT}')\" exec mysql -uroot --default-character-set=utf8mb4 \"\$@\"" \
      _ "$@"
  elif docker exec "${MYSQL_CONTAINER}" sh -c '[ -n "${MYSQL_ROOT_PASSWORD:-}" ]' 2>/dev/null; then
    docker exec -i "${MYSQL_CONTAINER}" sh -c \
      'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -uroot --default-character-set=utf8mb4 "$@"' \
      _ "$@"
  else
    [ -n "${MYSQL_ROOT_PASSWORD:-}" ] \
      || { echo "Aucun mot de passe root (ni conteneur, ni ${CRED_FILE})." >&2; exit 1; }
    docker exec -i -e MYSQL_PWD="${MYSQL_ROOT_PASSWORD}" "${MYSQL_CONTAINER}" sh -c \
      'exec mysql -uroot --default-character-set=utf8mb4 "$@"' _ "$@"
  fi
}

compter() {
  mysql_root -N -B -e "
    SELECT CONCAT('  utilisateurs : ', COUNT(*)) FROM \`${BASE}\`.users;
    SELECT CONCAT('  entrées      : ', COUNT(*)) FROM \`${BASE}\`.entries;
    SELECT CONCAT('  factures     : ', COUNT(*)) FROM \`${BASE}\`.invoices;
  " </dev/null 2>/dev/null || echo "  (base absente, vide, ou tables pas encore créées)"
}

echo
echo "État actuel de ${BASE} :"
compter

echo
echo "La restauration de ${ARCHIVE}"
echo "va ÉCRASER ${BASE}. Tout ce qui a été saisi depuis sera perdu."
echo
read -r -p "Taper exactement « restaurer » pour continuer : " REPONSE
[ "${REPONSE}" = "restaurer" ] || { echo "Abandon."; exit 1; }

# Filet : un dump de l'état actuel avant de l'écraser, pour pouvoir revenir.
REP_SAUVEGARDES="$(dirname "${ARCHIVE}")"
echo "Dump de sécurité de l'état actuel dans ${REP_SAUVEGARDES}…"
if MYSQL_CONTAINER="${MYSQL_CONTAINER}" BASE="${BASE}" DEST="${REP_SAUVEGARDES}" \
   AUTORISER_SANS_COPIE=1 bash "$(dirname "$0")/backup.sh"; then
  echo "  fait."
else
  echo "  AVERTISSEMENT : le dump de sécurité a échoué."
  read -r -p "  Continuer sans filet ? (oui/non) " SUITE
  [ "${SUITE}" = "oui" ] || { echo "Abandon."; exit 1; }
fi

echo "Restauration…"
zcat "${ARCHIVE}" | mysql_root || { echo "La restauration a échoué." >&2; exit 1; }

echo
echo "État après restauration :"
compter

echo
echo "Terminé. Redémarrer l'app pour qu'elle reprenne des connexions neuves :"
echo "  docker compose -f deploy/app/docker-compose.yml restart"
echo
echo "Puis lancer le contrôle d'intégrité dans l'app (écran « Intégrité »)."
