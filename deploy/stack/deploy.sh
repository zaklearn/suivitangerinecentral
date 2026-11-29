#!/usr/bin/env bash
# Met à jour la pile tcpayment : récupère la branche, reconstruit l'image,
# redémarre et attend que les deux conteneurs soient sains.
#
#   bash /opt/hbnfactory/platforms/tcpayment/app/deploy/stack/deploy.sh
#
# La base n'est pas touchée : son volume est hors du clone, et MySQL ne rejoue
# son script d'init que sur un répertoire de données vide. Le conteneur de
# l'app, lui, est remplacé — les sessions Streamlit ouvertes se rétablissent
# au rafraîchissement.
set -euo pipefail

SOURCE="$(cd "$(dirname "$0")" && pwd)"
PLATEFORME="${PLATEFORME:-$(cd "${SOURCE}/../../.." && pwd)}"
BRANCHE="${BRANCHE:-claude/prompt-detail-74bqi9}"
COMPOSE="${PLATEFORME}/app/deploy/stack/compose.yaml"

compose() { docker compose --project-directory "${PLATEFORME}" -f "${COMPOSE}" "$@"; }

# Contrôles avant de reconstruire : un montage absent ou du mauvais type ferait
# démarrer un conteneur qui plante ensuite, pour une raison peu lisible.
if ! PLATEFORME="${PLATEFORME}" bash "${SOURCE}/preflight.sh"; then
  echo
  echo "Contrôles en échec : rien n'a été reconstruit." >&2
  exit 1
fi

echo "=== Récupération de ${BRANCHE} ==="
git -C "${PLATEFORME}/app" fetch origin "${BRANCHE}"
git -C "${PLATEFORME}/app" checkout "${BRANCHE}"
git -C "${PLATEFORME}/app" pull --ff-only origin "${BRANCHE}"
echo "Commit déployé : $(git -C "${PLATEFORME}/app" rev-parse --short HEAD) — $(git -C "${PLATEFORME}/app" log -1 --format=%s)"

echo
echo "=== Construction et redémarrage ==="
compose up -d --build

echo
echo "=== Attente de l'état sain ==="
for conteneur in tcpayment-db tcpayment-app; do
  printf '  %s : ' "${conteneur}"
  for _ in $(seq 1 45); do
    etat="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}sans-sonde{{end}}' \
            "${conteneur}" 2>/dev/null || echo absent)"
    case "${etat}" in
      healthy|sans-sonde) echo "${etat}"; break ;;
      unhealthy)
        echo "ÉCHEC"
        compose logs --tail=40 "${conteneur#tcpayment-}" >&2 2>/dev/null || docker logs --tail=40 "${conteneur}" >&2
        exit 1 ;;
      *) sleep 4 ;;
    esac
  done
  [ "${etat}" = "healthy" ] || [ "${etat}" = "sans-sonde" ] || {
    echo "toujours ${etat} après 3 minutes"
    docker logs --tail=40 "${conteneur}" >&2
    exit 1
  }
done

# shellcheck disable=SC1091
set -a; . "${PLATEFORME}/.env"; set +a
echo
echo "App : https://${APP_HOST}"
echo
echo "Mémoire effectivement consommée :"
docker stats --no-stream --format '  {{.Name}}  {{.MemUsage}}  ({{.MemPerc}})' \
  tcpayment-db tcpayment-app 2>/dev/null || true
