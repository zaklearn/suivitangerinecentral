#!/usr/bin/env bash
# Applique les migrations SQL dans l'ordre, une seule fois chacune.
#
#   MYSQL_CONTAINER=tcpayment-db bash deploy/mysql/migrations/apply.sh
#   MYSQL_CONTAINER=tcpayment-db bash deploy/mysql/migrations/apply.sh --dry-run
#
# Chaque fichier est de toute façon réexécutable sans effet : la table
# schema_migrations évite seulement de les rejouer inutilement, et donne
# l'historique de ce qui a été appliqué.
#
# Le mot de passe root est lu dans le conteneur, comme pour les sauvegardes :
# rien de nouveau n'est stocké.
set -euo pipefail

cd "$(dirname "$0")"
MYSQL_CONTAINER="${MYSQL_CONTAINER:-tcpayment-db}"
BASE="${BASE:-suivi_tangerine}"
SECRET_ROOT="${SECRET_ROOT:-/run/secrets/db_root_password}"
DRY_RUN=0
[ "${1:-}" = "--dry-run" ] && DRY_RUN=1

docker inspect "${MYSQL_CONTAINER}" >/dev/null 2>&1 \
  || { echo "Conteneur introuvable : ${MYSQL_CONTAINER}" >&2; exit 1; }

mysql_root() {
  if docker exec "${MYSQL_CONTAINER}" sh -c "[ -r '${SECRET_ROOT}' ]" 2>/dev/null; then
    docker exec -i "${MYSQL_CONTAINER}" sh -c \
      "MYSQL_PWD=\"\$(cat '${SECRET_ROOT}')\" exec mysql -uroot --default-character-set=utf8mb4 \"\$@\"" \
      _ "$@"
  elif docker exec "${MYSQL_CONTAINER}" sh -c '[ -n "${MYSQL_ROOT_PASSWORD:-}" ]' 2>/dev/null; then
    docker exec -i "${MYSQL_CONTAINER}" sh -c \
      'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -uroot --default-character-set=utf8mb4 "$@"' \
      _ "$@"
  else
    echo "Aucun mot de passe root accessible dans ${MYSQL_CONTAINER}." >&2
    exit 1
  fi
}

echo "Base : ${BASE} (conteneur ${MYSQL_CONTAINER})"

if [ "${DRY_RUN}" -eq 1 ]; then
  echo "(--dry-run : lecture seule, rien n'est créé ni modifié)"
fi

# Journal des migrations appliquées. En --dry-run on ne le crée PAS : ce mode
# doit être strictement en lecture seule, y compris lorsque la table n'existe
# pas encore. On se contente alors de regarder si elle est là.
if [ "${DRY_RUN}" -eq 0 ]; then
  mysql_root "${BASE}" <<'SQL' >/dev/null
CREATE TABLE IF NOT EXISTS `schema_migrations` (
  `fichier`     VARCHAR(255) NOT NULL,
  `applique_le` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`fichier`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
SQL
fi

journal_present="$(mysql_root -N -B -e "
  SELECT COUNT(*) FROM information_schema.TABLES
   WHERE TABLE_SCHEMA = '${BASE}' AND TABLE_NAME = 'schema_migrations';" | tr -d '\r')"

if [ "${journal_present}" = "0" ]; then
  echo "  (journal schema_migrations absent : aucune migration encore appliquée)"
  appliquees=""
else
  appliquees="$(mysql_root -N -B "${BASE}" -e 'SELECT fichier FROM schema_migrations' | tr -d '\r')"
fi

restant=0
for fichier in $(ls -1 [0-9]*.sql 2>/dev/null | sort); do
  if printf '%s\n' "${appliquees}" | grep -qxF "${fichier}"; then
    printf '  %-44s déjà appliquée\n' "${fichier}"
    continue
  fi
  restant=$((restant + 1))
  if [ "${DRY_RUN}" -eq 1 ]; then
    printf '  %-44s À APPLIQUER\n' "${fichier}"
    continue
  fi
  printf '  %-44s application…\n' "${fichier}"
  if mysql_root "${BASE}" < "${fichier}"; then
    # shellcheck disable=SC2016
    mysql_root "${BASE}" -e \
      "INSERT INTO schema_migrations (fichier) VALUES ('${fichier}')" >/dev/null
    printf '  %-44s appliquée\n' "${fichier}"
  else
    echo "Échec sur ${fichier} : rien de plus n'est appliqué." >&2
    exit 1
  fi
done

if [ "${restant}" -eq 0 ]; then
  echo "Schéma à jour."
elif [ "${DRY_RUN}" -eq 1 ]; then
  echo "${restant} migration(s) à appliquer. Relancer sans --dry-run."
fi
