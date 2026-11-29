#!/usr/bin/env bash
# Met en place l'arborescence de la plateforme tcpayment, selon la convention
# du VPS : /opt/hbnfactory/platforms/<plateforme>/.
#
#   bash deploy/stack/install.sh
#   PLATEFORME=/opt/hbnfactory/platforms/tcpayment bash deploy/stack/install.sh
#
# Ne démarre rien : prépare, puis affiche les commandes suivantes. Rien n'est
# écrasé — le script s'arrête plutôt que de toucher à un fichier existant.
#
#   <plateforme>/
#   ├── app/          clone git — remplacé par git pull, jamais modifié à la main
#   ├── .env          nommage, sans secret                              0640
#   ├── secrets/      mots de passe et secrets.toml                     0700/0600
#   └── data/mysql/   données de la base                                0700
#
# secrets/ et data/ sont hors du clone : aucune opération git ne peut les
# atteindre.
set -euo pipefail

PLATEFORME="${PLATEFORME:-/opt/hbnfactory/platforms/tcpayment}"
DEPOT="${DEPOT:-https://github.com/zaklearn/suivitangerinecentral.git}"
BRANCHE="${BRANCHE:-claude/prompt-detail-74bqi9}"

SOURCE="$(cd "$(dirname "$0")" && pwd)"            # <clone>/deploy/stack
RACINE_CLONE="$(cd "${SOURCE}/../.." && pwd)"      # <clone>

[ "$(id -u)" -eq 0 ] || { echo "À lancer en root : /opt/hbnfactory est root." >&2; exit 1; }
command -v docker >/dev/null || { echo "docker est introuvable." >&2; exit 1; }
docker compose version >/dev/null 2>&1 \
  || { echo "Le plugin « docker compose » est introuvable." >&2; exit 1; }

echo "Plateforme : ${PLATEFORME}"
mkdir -p "${PLATEFORME}"
chmod 750 "${PLATEFORME}"

# --- app/ : le clone ------------------------------------------------------ #
if [ -d "${PLATEFORME}/app/.git" ]; then
  echo "app/ : clone déjà présent, mise à jour."
  git -C "${PLATEFORME}/app" fetch origin "${BRANCHE}"
  git -C "${PLATEFORME}/app" checkout "${BRANCHE}"
  git -C "${PLATEFORME}/app" pull --ff-only origin "${BRANCHE}"
elif [ "${RACINE_CLONE}" = "${PLATEFORME}/app" ]; then
  echo "app/ : ce script tourne déjà depuis le clone en place."
else
  echo "app/ : clonage de ${BRANCHE}…"
  git clone -b "${BRANCHE}" "${DEPOT}" "${PLATEFORME}/app"
fi
echo "  commit : $(git -C "${PLATEFORME}/app" rev-parse --short HEAD) — $(git -C "${PLATEFORME}/app" log -1 --format=%s)"

# --- data/ --------------------------------------------------------------- #
mkdir -p "${PLATEFORME}/data/mysql"
chmod 700 "${PLATEFORME}/data"
if [ -n "$(ls -A "${PLATEFORME}/data/mysql" 2>/dev/null)" ]; then
  echo "data/mysql : déjà peuplé — MySQL ne rejouera PAS son script d'init."
  echo "  (normal lors d'une réinstallation ; pour repartir de zéro, vider ce"
  echo "   répertoire ET régénérer les secrets)"
fi

# --- .env ---------------------------------------------------------------- #
if [ -e "${PLATEFORME}/.env" ]; then
  echo ".env : déjà présent, conservé."
else
  cp "${SOURCE}/env.example" "${PLATEFORME}/.env"
  chmod 640 "${PLATEFORME}/.env"
  echo ".env : créé depuis env.example (valeurs du VPS déjà renseignées)."
fi

# --- secrets/ ------------------------------------------------------------ #
if [ -e "${PLATEFORME}/secrets/secrets.toml" ]; then
  echo "secrets/ : déjà présent, conservé."
else
  echo
  bash "${SOURCE}/bootstrap-secrets.sh" "${PLATEFORME}"
fi

# --- Contrôles préalables ------------------------------------------------ #
echo
echo "=== Contrôles avant démarrage ==="
# shellcheck disable=SC1091
set -a; . "${PLATEFORME}/.env"; set +a

if docker network inspect "${TRAEFIK_NETWORK}" >/dev/null 2>&1; then
  echo "  réseau Traefik ${TRAEFIK_NETWORK} : présent"
else
  echo "  réseau Traefik ${TRAEFIK_NETWORK} : ABSENT — corriger .env" >&2
fi

ADRESSE="$(getent hosts "${APP_HOST}" | awk '{print $1}' | head -1 || true)"
if [ -n "${ADRESSE}" ]; then
  echo "  DNS ${APP_HOST} -> ${ADRESSE}"
  echo "    (doit être l'IP publique de ce VPS, sinon Traefik n'obtiendra pas"
  echo "     de certificat : le résolveur « le » passe par un défi HTTP)"
else
  echo "  DNS ${APP_HOST} : NE RÉSOUT PAS — créer l'enregistrement A avant de démarrer" >&2
fi

LIBRE="$(free -m | awk '/^Mem:/ {print $7}')"
echo "  mémoire disponible : ${LIBRE} Mo (la pile en réclame au plus 960)"
[ "${LIBRE}" -lt 1000 ] && echo "    marge serrée : surveiller après démarrage" >&2

echo
echo "=== Suite ==="
cat <<SUITE
  1. Relire la configuration non secrète :
       cat ${PLATEFORME}/.env

  2. Démarrer la pile (premier build : quelques minutes, LibreOffice) :
       docker compose --project-directory ${PLATEFORME} \\
                      -f ${PLATEFORME}/app/deploy/stack/compose.yaml \\
                      up -d --build

  3. Suivre le démarrage :
       docker compose --project-directory ${PLATEFORME} \\
                      -f ${PLATEFORME}/app/deploy/stack/compose.yaml \\
                      logs -f

  Les mises à jour ultérieures passent par :
       bash ${PLATEFORME}/app/deploy/stack/deploy.sh
SUITE
