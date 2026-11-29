#!/usr/bin/env bash
# Contrôles avant démarrage de la pile tcpayment, et diagnostic après coup.
#
#   bash deploy/stack/preflight.sh
#   PLATEFORME=/opt/hbnfactory/platforms/tcpayment bash deploy/stack/preflight.sh
#
# Ne modifie rien. Sort en erreur dès qu'un montage est absent ou du mauvais
# type, et dit quoi faire.
#
# Raison d'être : quand la source d'un bind mount n'existe pas, Docker crée un
# RÉPERTOIRE à sa place au lieu d'échouer. Le conteneur démarre alors et plante
# en lisant un répertoire là où il attend un fichier — diagnostic déroutant.
# compose.yaml pose désormais create_host_path: false, ce script le vérifie en
# amont, et détecte les répertoires déjà créés par erreur.
set -uo pipefail

PLATEFORME="${PLATEFORME:-/opt/hbnfactory/platforms/tcpayment}"
PROBLEMES=0
A_NETTOYER=()

ok()      { printf '  \033[32m✓\033[0m %s\n' "$1"; }
souci()   { printf '  \033[31m✗\033[0m %s\n' "$1"; PROBLEMES=$((PROBLEMES+1)); }
avertir() { printf '  \033[33m!\033[0m %s\n' "$1"; }

echo "Plateforme : ${PLATEFORME}"
echo
echo "=== Fichiers attendus en montage ==="

# Les cinq sources montées comme FICHIER par compose.yaml.
for chemin in \
  "secrets/db_root_password" \
  "secrets/db_app_password" \
  "secrets/secrets.toml" \
  "app/deploy/stack/mysql/my.cnf" ; do
  complet="${PLATEFORME}/${chemin}"
  if [ -f "${complet}" ]; then
    ok "${chemin} ($(stat -c '%s o, %a' "${complet}"))"
  elif [ -d "${complet}" ]; then
    souci "${chemin} est un RÉPERTOIRE — créé par Docker faute de source"
    A_NETTOYER+=("${complet}")
  else
    souci "${chemin} est absent"
  fi
done

# Celle-ci doit être un répertoire.
if [ -d "${PLATEFORME}/app/deploy/stack/mysql/init" ]; then
  ok "app/deploy/stack/mysql/init ($(find "${PLATEFORME}/app/deploy/stack/mysql/init" -type f | wc -l) script)"
else
  souci "app/deploy/stack/mysql/init est absent"
fi

echo
echo "=== Configuration ==="
if [ -f "${PLATEFORME}/.env" ]; then
  ok ".env présent"
  # shellcheck disable=SC1091
  set -a; . "${PLATEFORME}/.env"; set +a
  for v in APP_HOST TRAEFIK_NETWORK TRAEFIK_ENTRYPOINT TRAEFIK_CERTRESOLVER; do
    if [ -n "${!v:-}" ]; then ok "${v} = ${!v}"; else souci "${v} non défini dans .env"; fi
  done
else
  souci ".env absent — le créer depuis deploy/stack/env.example"
fi

if [ -f "${PLATEFORME}/secrets/secrets.toml" ]; then
  echo
  echo "=== secrets.toml ==="
  if grep -q '^\[mysql\]' "${PLATEFORME}/secrets/secrets.toml" \
     && grep -q '^\[bootstrap_admin\]' "${PLATEFORME}/secrets/secrets.toml"; then
    ok "sections [mysql] et [bootstrap_admin] présentes"
  else
    souci "sections manquantes — régénérer avec bootstrap-secrets.sh"
  fi
  if grep -qE '^host *= *"tcpayment-db"' "${PLATEFORME}/secrets/secrets.toml"; then
    ok 'host = "tcpayment-db"'
  else
    avertir "host n'est pas tcpayment-db : à vérifier"
  fi
  # Le mot de passe du TOML doit être celui que lit MySQL.
  if [ -f "${PLATEFORME}/secrets/db_app_password" ]; then
    attendu="$(cat "${PLATEFORME}/secrets/db_app_password")"
    if grep -qF "password = \"${attendu}\"" "${PLATEFORME}/secrets/secrets.toml"; then
      ok "mot de passe cohérent entre secrets.toml et db_app_password"
    else
      souci "DIVERGENCE entre secrets.toml et db_app_password : l'app ne pourra pas se connecter"
    fi
  fi
fi

echo
echo "=== Environnement Docker ==="
if [ -n "${TRAEFIK_NETWORK:-}" ] && docker network inspect "${TRAEFIK_NETWORK}" >/dev/null 2>&1; then
  ok "réseau ${TRAEFIK_NETWORK} présent"
elif [ -n "${TRAEFIK_NETWORK:-}" ]; then
  souci "réseau ${TRAEFIK_NETWORK} absent"
fi

if [ -n "${APP_HOST:-}" ]; then
  adresse="$(getent hosts "${APP_HOST}" | awk '{print $1}' | head -1)"
  if [ -n "${adresse}" ]; then
    ok "DNS ${APP_HOST} -> ${adresse}"
  else
    souci "DNS ${APP_HOST} ne résout pas — Traefik n'obtiendra aucun certificat"
  fi
fi

libre="$(free -m | awk '/^Mem:/ {print $7}')"
if [ "${libre}" -ge 1000 ]; then
  ok "mémoire disponible : ${libre} Mo (la pile en réclame au plus 960)"
else
  avertir "mémoire disponible : ${libre} Mo — marge serrée, la pile en réclame 960"
fi

echo
if [ "${#A_NETTOYER[@]}" -gt 0 ]; then
  echo "=== Répertoires créés par erreur, à supprimer ==="
  echo "Docker les a créés parce que la source du montage manquait. Les retirer,"
  echo "puis régénérer les secrets :"
  echo
  echo "  docker compose --project-directory ${PLATEFORME} \\"
  echo "                 -f ${PLATEFORME}/app/deploy/stack/compose.yaml down"
  for d in "${A_NETTOYER[@]}"; do
    echo "  rmdir ${d}    # vide : rmdir échoue s'il contient quoi que ce soit"
  done
  echo "  bash ${PLATEFORME}/app/deploy/stack/bootstrap-secrets.sh ${PLATEFORME}"
  echo
fi

if [ "${PROBLEMES}" -eq 0 ]; then
  echo "Aucun problème. La pile peut démarrer."
  exit 0
fi
echo "${PROBLEMES} problème(s) à corriger avant de démarrer."
exit 1
