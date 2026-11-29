#!/usr/bin/env bash
# Génère les secrets de la pile tcpayment, une fois pour toutes.
#
#   bash deploy/stack/bootstrap-secrets.sh /opt/hbnfactory/platforms/tcpayment
#
# Produit, dans <plateforme>/secrets/ :
#   db_root_password   mot de passe root de MySQL
#   db_app_password    mot de passe de suivi_app
#   secrets.toml       configuration lue par l'app, avec le même mot de passe
#
# Le mot de passe applicatif n'est ainsi saisi nulle part deux fois : la base
# et l'app partagent le même fichier source. Rien n'est affiché à l'écran,
# hormis le mot de passe de l'administrateur initial, qu'il faut noter.
#
# REFUSE d'écraser des secrets existants : les régénérer après l'initialisation
# de MySQL rendrait la base inaccessible, le mot de passe étant déjà posé dans
# les tables système. Utiliser --force en connaissance de cause.
set -euo pipefail

PLATEFORME="${1:-}"
FORCE=0
[ "${2:-}" = "--force" ] && FORCE=1

if [ -z "${PLATEFORME}" ]; then
  echo "Usage : bash $0 <racine-plateforme> [--force]" >&2
  exit 1
fi

SECRETS="${PLATEFORME}/secrets"
mkdir -p "${SECRETS}"
chmod 700 "${SECRETS}"

existants=0
for f in db_root_password db_app_password secrets.toml; do
  [ -e "${SECRETS}/${f}" ] && existants=1
done
if [ "${existants}" -eq 1 ] && [ "${FORCE}" -eq 0 ]; then
  echo "Des secrets existent déjà dans ${SECRETS} :" >&2
  ls -l "${SECRETS}" >&2
  echo >&2
  echo "Les régénérer rendrait la base inaccessible : MySQL a déjà enregistré" >&2
  echo "le mot de passe de suivi_app dans ses tables système. Pour repartir" >&2
  echo "vraiment de zéro, supprimer aussi ${PLATEFORME}/data/mysql." >&2
  echo "Sinon : --force." >&2
  exit 1
fi

# Génération d'un secret alphanumérique.
#
# Surtout pas `tr -dc … < /dev/urandom | head -c N` : `head` se termine dès
# qu'il a ses N octets, `tr` reçoit alors un SIGPIPE, et `set -o pipefail`
# transforme ce 141 en échec du script. L'échec dépend du tampon, donc survient
# par intermittence — constaté sur ce script même.
#
# Ici : openssl en premier, /dev/urandom en secours par substitution de
# processus (aucun lecteur ne se termine avant l'écrivain, donc aucun SIGPIPE),
# et le filtrage se fait en bash, sans tuyau.
#
# Alphabet borné à [A-Za-z0-9] : 32 caractères valent déjà ~190 bits, et aucun
# caractère ne demande d'échappement — ni en SQL, ni en TOML, ni dans l'URL.
generer() {
  local n="${1:-32}" accumule="" bloc
  while [ "${#accumule}" -lt "${n}" ]; do
    bloc="$(openssl rand -base64 48 2>/dev/null || true)"
    if [ -z "${bloc}" ]; then
      bloc="$(LC_ALL=C tr -dc 'A-Za-z0-9' < <(head -c 512 /dev/urandom))"
    fi
    accumule="${accumule}${bloc//[^A-Za-z0-9]/}"
  done
  printf '%s' "${accumule:0:n}"
}

echo "Génération des mots de passe de la base…"
generer 32 > "${SECRETS}/db_root_password"
generer 32 > "${SECRETS}/db_app_password"
chmod 600 "${SECRETS}/db_root_password" "${SECRETS}/db_app_password"

# --- Administrateur initial --------------------------------------------- #
echo
echo "Administrateur initial de l'app — créé par bootstrap() si la table users"
echo "est vide, avec changement de mot de passe exigé à la première connexion."
read -r -p "  Nom complet : " ADMIN_NOM
read -r -p "  Email        : " ADMIN_EMAIL
[ -n "${ADMIN_NOM}" ] && [ -n "${ADMIN_EMAIL}" ] || { echo "Nom et email requis." >&2; exit 1; }
case "${ADMIN_EMAIL}" in *@*.*) ;; *) echo "Email invalide." >&2; exit 1 ;; esac
ADMIN_MDP="$(generer 16)"

MDP_APP="$(cat "${SECRETS}/db_app_password")"

cat > "${SECRETS}/secrets.toml" <<TOML
# Généré par deploy/stack/bootstrap-secrets.sh — NE PAS VERSIONNER.
# Monté en lecture seule sur /app/.streamlit/secrets.toml.

[mysql]
# Nom du conteneur de base : son nom d'hôte sur le réseau tcpayment-internal.
host = "tcpayment-db"
port = 3306
user = "suivi_app"
password = "${MDP_APP}"
database = "suivi_tangerine"

# Le réseau tcpayment-internal est marqué internal et la base ne publie aucun
# port : le trafic ne quitte jamais la pile. Chiffrer n'ajouterait rien.
ssl_mode = "disabled"

[bootstrap_admin]
nom = "${ADMIN_NOM}"
email = "${ADMIN_EMAIL}"
password = "${ADMIN_MDP}"
TOML
chmod 600 "${SECRETS}/secrets.toml"

echo
echo "Secrets écrits dans ${SECRETS} (600) :"
ls -l "${SECRETS}"
echo
echo "┌──────────────────────────────────────────────────────────────────────┐"
echo "│  À NOTER MAINTENANT — première connexion à l'app                     │"
echo "│                                                                      │"
printf  "│  Email          : %-50s │\n" "${ADMIN_EMAIL}"
printf  "│  Mot de passe   : %-50s │\n" "${ADMIN_MDP}"
echo "│                                                                      │"
echo "│  Il sera exigé de le changer dès la première connexion.              │"
echo "│  Les mots de passe de la base, eux, n'ont pas à être connus :        │"
echo "│  l'app et MySQL les lisent dans les fichiers ci-dessus.              │"
echo "└──────────────────────────────────────────────────────────────────────┘"
