#!/usr/bin/env bash
# Met à jour l'app sur le VPS : récupère la branche, reconstruit l'image,
# redémarre le conteneur et attend que le point de santé réponde.
#
#   cd /srv/suivi-tangerine/suivitangerinecentral
#   bash deploy/app/deploy.sh
#
# Rien de destructif : la base n'est pas touchée. Le conteneur est remplacé,
# pas migré — un redémarrage interrompt les sessions Streamlit ouvertes, qui
# se rétablissent au rafraîchissement.
set -euo pipefail

cd "$(dirname "$0")"
RACINE="$(cd ../.. && pwd)"
BRANCHE="${BRANCHE:-claude/prompt-detail-74bqi9}"

[ -f .env ] || { echo "deploy/app/.env manquant — partir de .env.example." >&2; exit 1; }
# shellcheck disable=SC1091
set -a; . ./.env; set +a
[ -n "${SECRETS_FILE:-}" ] || { echo "SECRETS_FILE non défini dans .env." >&2; exit 1; }
[ -r "${SECRETS_FILE}" ] || { echo "Secrets illisibles : ${SECRETS_FILE}" >&2; exit 1; }

echo "=== Récupération de ${BRANCHE} ==="
git -C "${RACINE}" fetch origin "${BRANCHE}"
git -C "${RACINE}" checkout "${BRANCHE}"
git -C "${RACINE}" pull --ff-only origin "${BRANCHE}"
echo "Commit déployé : $(git -C "${RACINE}" rev-parse --short HEAD) — $(git -C "${RACINE}" log -1 --format=%s)"

echo
echo "=== Construction et redémarrage ==="
docker compose up -d --build

echo
echo "=== Attente du point de santé ==="
for tentative in $(seq 1 30); do
  ETAT="$(docker inspect -f '{{.State.Health.Status}}' suivi-tangerine 2>/dev/null || echo inconnu)"
  if [ "${ETAT}" = "healthy" ]; then
    echo "Conteneur sain après ${tentative} tentative(s)."
    echo
    echo "App : https://${APP_HOST:-tcpayment.hbnfactory.cloud}"
    exit 0
  fi
  if [ "${ETAT}" = "unhealthy" ]; then
    echo "Conteneur en échec. Journaux :" >&2
    docker compose logs --tail=40 suivi-app >&2
    exit 1
  fi
  sleep 4
done

echo "Le conteneur n'est pas devenu sain en 2 minutes. Journaux :" >&2
docker compose logs --tail=40 suivi-app >&2
exit 1
