#!/usr/bin/env bash
# Crée la base suivi_tangerine et l'utilisateur suivi_app dans un conteneur
# MySQL PARTAGÉ, déjà en service.
#
# VARIANTE : l'architecture retenue utilise une base dédiée, que
# deploy/stack/ crée toute seule. Ce script ne sert que si l'on choisit de
# loger la base dans un conteneur existant.
#
#   MYSQL_CONTAINER=mysql bash deploy/mysql/01_create_db.sh
#   MYSQL_CONTAINER=mysql EXPOSE_PUBLIC=1 bash deploy/mysql/01_create_db.sh
#   MYSQL_CONTAINER=mysql bash deploy/mysql/01_create_db.sh --dry-run
#
# Les deux mots de passe sont demandés sans être affichés. Ils ne passent ni
# par argv — donc invisibles dans `ps` — ni par un fichier, ni par
# l'historique du shell. Rien n'est écrit sur le disque.
#
# Variables :
#   MYSQL_CONTAINER  nom du conteneur de base (obligatoire)
#   EXPOSE_PUBLIC    1 si la base est joignable depuis Internet (option A) :
#                    l'utilisateur est alors créé avec REQUIRE SSL
#   HOTE_CLIENT      hôte MySQL du compte ; défaut '%'
set -euo pipefail

cd "$(dirname "$0")"

# Substitution littérale d'un marqueur dans du texte lu sur stdin.
#
# Ni `sed`, ni `${var//motif/remplacement}` : dans les deux, « & » au sein du
# remplacement désigne le texte trouvé, si bien qu'un mot de passe contenant
# « & » produirait un SQL faux. `awk -v` ne convient pas davantage, car il
# interprète les séquences d'échappement de son argument. D'où index/substr,
# sur une valeur passée par l'environnement.
substituer() {
  local marqueur="$1"
  SUBST_MARQUEUR="${marqueur}" SUBST_VALEUR="$2" awk '
    BEGIN { marqueur = ENVIRON["SUBST_MARQUEUR"]; valeur = ENVIRON["SUBST_VALEUR"] }
    {
      sortie = ""
      while ((i = index($0, marqueur)) > 0) {
        sortie = sortie substr($0, 1, i - 1) valeur
        $0 = substr($0, i + length(marqueur))
      }
      print sortie $0
    }'
}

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
GABARIT="01_create_db.sql"
DRY_RUN=0
[ "${1:-}" = "--dry-run" ] && DRY_RUN=1

if [ -z "${MYSQL_CONTAINER:-}" ]; then
  echo "MYSQL_CONTAINER n'est pas défini." >&2
  echo "Lancer d'abord : bash 00_inspect.sh   (étape 2 : nom du conteneur)" >&2
  exit 1
fi
if [ "${DRY_RUN}" -eq 0 ] && ! docker inspect "${MYSQL_CONTAINER}" >/dev/null 2>&1; then
  echo "Conteneur introuvable : ${MYSQL_CONTAINER}" >&2
  exit 1
fi
[ -f "${GABARIT}" ] || { echo "Gabarit manquant : ${GABARIT}" >&2; exit 1; }

HOTE_CLIENT="${HOTE_CLIENT:-%}"
if [ "${EXPOSE_PUBLIC:-0}" = "1" ]; then
  REQUIRE_SSL="REQUIRE SSL"
  echo "Base exposée : l'utilisateur sera créé avec REQUIRE SSL."
else
  REQUIRE_SSL=""
  echo "Base sur réseau privé : pas de REQUIRE SSL."
  echo "  (relancer avec EXPOSE_PUBLIC=1 si la base est joignable depuis Internet)"
fi

# --- Mot de passe applicatif -------------------------------------------- #
# En dry-run on n'exécute rien : inutile de réclamer le moindre secret.
if [ "${DRY_RUN}" -eq 1 ]; then
  SQL="$(substituer __HOTE_CLIENT__ "${HOTE_CLIENT}" < "${GABARIT}")"
  SQL="$(printf '%s\n' "${SQL}" | substituer __REQUIRE_SSL__ "${REQUIRE_SSL}")"
  echo
  echo "--- SQL qui serait exécuté (mot de passe masqué) ---"
  printf '%s\n' "${SQL}" | substituer __MOTDEPASSE__ '********'
  exit 0
fi

echo
echo "Mot de passe de suivi_app."
echo "Laisser vide pour en générer un de 32 caractères (lettres et chiffres)."
read -rs -p "  mot de passe : " MOTDEPASSE; echo
if [ -z "${MOTDEPASSE}" ]; then
  MOTDEPASSE="$(generer 32)"
  echo
  echo "  Mot de passe généré — à copier maintenant dans le gestionnaire de"
  echo "  mots de passe et dans secrets.toml, il ne sera plus affiché :"
  echo
  echo "      ${MOTDEPASSE}"
  echo
else
  read -rs -p "  confirmation : " CONFIRMATION; echo
  [ "${MOTDEPASSE}" = "${CONFIRMATION}" ] || { echo "Les deux saisies diffèrent." >&2; exit 1; }
fi

# Échappement pour une chaîne SQL : l'antislash d'abord, l'apostrophe ensuite.
# Sans cela, un mot de passe contenant ' ou \ produirait du SQL invalide — ou,
# pire, du SQL valide mais différent de ce qui a été saisi.
SQL_MDP="${MOTDEPASSE//\\/\\\\}"
SQL_MDP="${SQL_MDP//\'/\\\'}"

# --- Substitution ------------------------------------------------------- #
SQL="$(substituer __HOTE_CLIENT__ "${HOTE_CLIENT}" < "${GABARIT}")"
SQL="$(printf '%s\n' "${SQL}" | substituer __REQUIRE_SSL__ "${REQUIRE_SSL}")"
SQL="$(printf '%s\n' "${SQL}" | substituer __MOTDEPASSE__ "${SQL_MDP}")"

# --- Exécution ----------------------------------------------------------- #
echo
read -rs -p "Mot de passe root MySQL : " ROOT_PW; echo
echo "Exécution dans ${MYSQL_CONTAINER}…"

# MYSQL_PWD plutôt que -p<mot de passe> : argv est lisible par tout processus
# du conteneur, une variable d'environnement de `docker exec` ne l'est pas.
if printf '%s' "${SQL}" \
  | docker exec -i -e MYSQL_PWD="${ROOT_PW}" "${MYSQL_CONTAINER}" \
      sh -c 'exec mysql -uroot --default-character-set=utf8mb4'
then
  echo
  echo "Base et utilisateur en place."
  echo "Contrôle :  docker exec -i ${MYSQL_CONTAINER} mysql -uroot -p < $(pwd)/02_verify.sql"
else
  echo "Échec. Vérifier le mot de passe root et les droits." >&2
  exit 1
fi
