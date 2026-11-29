#!/usr/bin/env bash
# Sauvegarde quotidienne de suivi_tangerine : dump compressé, rotation sur
# 14 jours, copie hors du VPS.
#
#   MYSQL_CONTAINER=mysql bash deploy/mysql/backup.sh
#
# Conçu pour cron : aucune saisie, un code de sortie non nul en cas d'échec,
# et tout est journalisé.
#
# Le mot de passe root est lu, dans cet ordre — les deux premiers cas gardent
# le secret À L'INTÉRIEUR du conteneur, sans rien stocker de nouveau :
#   1. le fichier /run/secrets/db_root_password du conteneur, tel que le monte
#      la pile tcpayment (MYSQL_ROOT_PASSWORD_FILE) ;
#   2. $MYSQL_ROOT_PASSWORD de l'environnement du conteneur, quand l'image
#      officielle reçoit le mot de passe en clair dans une variable ;
#   3. le fichier $CRED_FILE (défaut /root/.suivi-backup.env, chmod 600), qui
#      doit définir MYSQL_ROOT_PASSWORD.
#
# Copie hors du VPS, selon ce qui est configuré :
#   RCLONE_REMOTE="nom:chemin"   -> rclone copy  (Drive, S3, Backblaze…)
#   SCP_TARGET="user@hote:/rep"  -> scp (clé SSH sans phrase de passe requise)
# Aucune des deux : le script le signale bruyamment et sort en erreur, pour
# qu'une sauvegarde restée sur la seule machine ne passe pas inaperçue.
set -euo pipefail

MYSQL_CONTAINER="${MYSQL_CONTAINER:-tcpayment-db}"
BASE="${BASE:-suivi_tangerine}"
DEST="${DEST:-/opt/hbnfactory/platforms/tcpayment/backups}"
SECRET_ROOT="${SECRET_ROOT:-/run/secrets/db_root_password}"
RETENTION_JOURS="${RETENTION_JOURS:-14}"
CRED_FILE="${CRED_FILE:-/root/.suivi-backup.env}"
JOURNAL="${JOURNAL:-${DEST}/backup.log}"
RCLONE_REMOTE="${RCLONE_REMOTE:-}"
SCP_TARGET="${SCP_TARGET:-}"
AUTORISER_SANS_COPIE="${AUTORISER_SANS_COPIE:-0}"

horodate() { date '+%Y-%m-%d %H:%M:%S'; }
journaliser() { printf '%s  %s\n' "$(horodate)" "$*" | tee -a "${JOURNAL}" >&2; }
echouer() { journaliser "ÉCHEC : $*"; exit 1; }

[ -n "${MYSQL_CONTAINER}" ] || { echo "MYSQL_CONTAINER non défini." >&2; exit 1; }

mkdir -p "${DEST}"
chmod 700 "${DEST}"
touch "${JOURNAL}"
chmod 600 "${JOURNAL}"

# Un verrou évite que deux exécutions se chevauchent : un dump concurrent sur
# une petite base n'est pas dangereux, mais la rotation, elle, le serait.
VERROU="${DEST}/.backup.lock"
exec 9>"${VERROU}"
flock -n 9 || { journaliser "Une sauvegarde est déjà en cours, abandon."; exit 0; }

journaliser "=== Début — base ${BASE}, conteneur ${MYSQL_CONTAINER} ==="
docker inspect "${MYSQL_CONTAINER}" >/dev/null 2>&1 \
  || echouer "conteneur introuvable : ${MYSQL_CONTAINER}"

# --- Mot de passe root ---------------------------------------------------- #
# SOURCE_MDP : "fichier" et "variable" désignent un secret interne au
# conteneur ; "hote" un secret lu sur la machine.
SOURCE_MDP=""
if docker exec "${MYSQL_CONTAINER}" sh -c "[ -r '${SECRET_ROOT}' ]" 2>/dev/null; then
  SOURCE_MDP="fichier"
  journaliser "Mot de passe root : ${SECRET_ROOT} dans le conteneur."
elif docker exec "${MYSQL_CONTAINER}" sh -c '[ -n "${MYSQL_ROOT_PASSWORD:-}" ]' 2>/dev/null; then
  SOURCE_MDP="variable"
  journaliser "Mot de passe root : variable du conteneur."
elif [ -r "${CRED_FILE}" ]; then
  # shellcheck disable=SC1090
  . "${CRED_FILE}"
  [ -n "${MYSQL_ROOT_PASSWORD:-}" ] || echouer "${CRED_FILE} ne définit pas MYSQL_ROOT_PASSWORD"
  SOURCE_MDP="hote"
  journaliser "Mot de passe root : ${CRED_FILE}."
else
  echouer "aucun mot de passe root disponible (ni dans le conteneur, ni dans ${CRED_FILE})"
fi

# --- Dump ----------------------------------------------------------------- #
ESTAMPILLE="$(date '+%Y%m%d-%H%M%S')"
ARCHIVE="${DEST}/${BASE}-${ESTAMPILLE}.sql.gz"
TEMPORAIRE="${ARCHIVE}.partiel"

# --single-transaction : dump cohérent sans verrouiller les tables InnoDB, donc
#   sans interrompre l'app.
# --no-tablespaces : évite d'exiger le privilège PROCESS.
# --default-character-set=utf8mb4 : sinon les accents des notes de livrables
#   et des noms de projets ressortent abîmés.
OPTIONS_DUMP="--single-transaction --quick --no-tablespaces \
  --default-character-set=utf8mb4 --routines --events --triggers \
  --add-drop-table --databases ${BASE}"

journaliser "Dump vers ${ARCHIVE}…"
case "${SOURCE_MDP}" in
  fichier)
    # Le secret est lu dans le conteneur et ne passe pas par argv côté hôte.
    docker exec "${MYSQL_CONTAINER}" sh -c \
      "MYSQL_PWD=\"\$(cat '${SECRET_ROOT}')\" exec mysqldump -uroot ${OPTIONS_DUMP}" \
      | gzip -9 > "${TEMPORAIRE}" || echouer "mysqldump a échoué"
    ;;
  variable)
    docker exec "${MYSQL_CONTAINER}" sh -c \
      "MYSQL_PWD=\"\$MYSQL_ROOT_PASSWORD\" exec mysqldump -uroot ${OPTIONS_DUMP}" \
      | gzip -9 > "${TEMPORAIRE}" || echouer "mysqldump a échoué"
    ;;
  hote)
    docker exec -i -e MYSQL_PWD="${MYSQL_ROOT_PASSWORD}" "${MYSQL_CONTAINER}" sh -c \
      "exec mysqldump -uroot ${OPTIONS_DUMP}" \
      | gzip -9 > "${TEMPORAIRE}" || echouer "mysqldump a échoué"
    ;;
esac

# --- Contrôles ------------------------------------------------------------ #
# Un dump tronqué se reconnaît à l'absence de la ligne finale que mysqldump
# écrit lui-même. Sans ce contrôle, la rotation finirait par effacer les bonnes
# sauvegardes au profit de dumps inutilisables.
gzip -t "${TEMPORAIRE}" || echouer "archive gzip corrompue"
zcat "${TEMPORAIRE}" | tail -5 | grep -q "Dump completed" \
  || echouer "dump incomplet : la ligne « Dump completed » est absente"
TABLES="$(zcat "${TEMPORAIRE}" | grep -c '^CREATE TABLE' || true)"
[ "${TABLES}" -ge 1 ] || echouer "aucune table dans le dump"

mv "${TEMPORAIRE}" "${ARCHIVE}"
chmod 600 "${ARCHIVE}"
sha256sum "${ARCHIVE}" > "${ARCHIVE}.sha256"
journaliser "Dump valide : ${TABLES} tables, $(du -h "${ARCHIVE}" | cut -f1)."

# --- Copie hors du VPS ---------------------------------------------------- #
COPIE_FAITE=0
if [ -n "${RCLONE_REMOTE}" ]; then
  if command -v rclone >/dev/null; then
    journaliser "rclone vers ${RCLONE_REMOTE}…"
    if rclone copy "${ARCHIVE}" "${RCLONE_REMOTE}" \
       && rclone copy "${ARCHIVE}.sha256" "${RCLONE_REMOTE}"; then
      COPIE_FAITE=1
      journaliser "Copie rclone faite."
    else
      journaliser "AVERTISSEMENT : la copie rclone a échoué."
    fi
  else
    journaliser "AVERTISSEMENT : RCLONE_REMOTE est défini mais rclone est absent."
  fi
fi
if [ -n "${SCP_TARGET}" ] && [ "${COPIE_FAITE}" -eq 0 ]; then
  journaliser "scp vers ${SCP_TARGET}…"
  if scp -B -q "${ARCHIVE}" "${ARCHIVE}.sha256" "${SCP_TARGET}/"; then
    COPIE_FAITE=1
    journaliser "Copie scp faite."
  else
    journaliser "AVERTISSEMENT : la copie scp a échoué."
  fi
fi

# --- Rotation ------------------------------------------------------------- #
# La rotation n'a lieu qu'après une copie réussie : sinon on effacerait un
# historique local sans en avoir ailleurs.
if [ "${COPIE_FAITE}" -eq 1 ] || [ "${AUTORISER_SANS_COPIE}" = "1" ]; then
  SUPPRIMES="$(find "${DEST}" -maxdepth 1 -name "${BASE}-*.sql.gz*" \
    -mtime "+${RETENTION_JOURS}" -print -delete | wc -l)"
  journaliser "Rotation : ${SUPPRIMES} fichier(s) de plus de ${RETENTION_JOURS} jours supprimé(s)."
else
  journaliser "Rotation suspendue : aucune copie hors du VPS n'a abouti."
fi

RESTANTS="$(find "${DEST}" -maxdepth 1 -name "${BASE}-*.sql.gz" | wc -l)"
journaliser "=== Fin — ${RESTANTS} sauvegarde(s) locale(s). ==="

if [ "${COPIE_FAITE}" -eq 0 ] && [ "${AUTORISER_SANS_COPIE}" != "1" ]; then
  journaliser "ÉCHEC : la sauvegarde n'existe que sur le VPS."
  journaliser "Configurer RCLONE_REMOTE ou SCP_TARGET — une sauvegarde sur la"
  journaliser "machine qu'elle protège ne protège de rien. Pour l'accepter"
  journaliser "sciemment : AUTORISER_SANS_COPIE=1."
  exit 1
fi
