#!/bin/sh
# Création de la base et de l'utilisateur applicatif, à la première
# initialisation du conteneur MySQL.
#
# L'entrypoint de l'image officielle exécute ce répertoire une seule fois, sur
# un répertoire de données vide, après avoir démarré un serveur temporaire et
# posé le mot de passe root. La base étant neuve, c'est exactement ce qu'il
# faut : aucune migration, aucune reprise.
#
# Les mots de passe sont lus dans /run/secrets, jamais passés en argument :
# argv est lisible par tout processus du conteneur.
set -eu

BASE="${SUIVI_DB_NAME:-suivi_tangerine}"
UTILISATEUR="${SUIVI_DB_USER:-suivi_app}"
MDP_APP="$(cat /run/secrets/db_app_password)"

# Les mots de passe sont générés en [A-Za-z0-9] par bootstrap-secrets.sh :
# ni apostrophe ni antislash à échapper dans la chaîne SQL ci-dessous.
case "${MDP_APP}" in
  *\'*|*\\*)
    echo "db_app_password contient une apostrophe ou un antislash." >&2
    echo "Le régénérer avec bootstrap-secrets.sh, qui s'en tient à [A-Za-z0-9]." >&2
    exit 1
    ;;
esac

echo "[init] création de ${BASE} et de ${UTILISATEUR}…"

MYSQL_PWD="$(cat /run/secrets/db_root_password)" \
mysql --protocol=socket -uroot --default-character-set=utf8mb4 <<SQL
-- utf8mb4_unicode_ci : insensible à la casse et aux accents, et portable si
-- la base devait un jour changer de moteur.
CREATE DATABASE IF NOT EXISTS \`${BASE}\`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

-- '%' et non 'localhost' : l'app se connecte depuis un autre conteneur, donc
-- depuis une autre adresse du réseau Docker interne. Ce réseau n'étant pas
-- routé depuis l'extérieur, '%' n'élargit rien au-delà de la pile.
CREATE USER IF NOT EXISTS '${UTILISATEUR}'@'%' IDENTIFIED BY '${MDP_APP}';

-- Droits bornés à cette seule base. CREATE, ALTER, INDEX et REFERENCES sont
-- nécessaires : bootstrap() appelle create_all(), qui crée les 11 tables et
-- leurs clés étrangères au premier lancement de l'app.
-- DROP est exclu — create_all() ne supprime jamais rien.
GRANT SELECT, INSERT, UPDATE, DELETE,
      CREATE, ALTER, INDEX, REFERENCES
  ON \`${BASE}\`.*
  TO '${UTILISATEUR}'@'%';

FLUSH PRIVILEGES;
SQL

echo "[init] terminé."
