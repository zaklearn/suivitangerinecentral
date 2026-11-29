#!/usr/bin/env bash
# Inspection du VPS avant toute modification. Ce script ne change RIEN :
# il ne fait que lire, pour que la suite ne repose sur aucune supposition.
#
#   bash deploy/mysql/00_inspect.sh
#
# Reporte la sortie telle quelle : elle donne le nom du conteneur, le moteur
# et sa version, le réseau Docker et les ports publiés, qui conditionnent
# tous les scripts suivants.
set -uo pipefail

titre() { printf '\n\033[1m=== %s ===\033[0m\n' "$1"; }

titre "1. Conteneurs en cours d'exécution"
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'

titre "2. Conteneurs dont l'image ressemble à MySQL ou MariaDB"
# shellcheck disable=SC2016
docker ps -a --format '{{.Names}}\t{{.Image}}' | grep -Ei 'mysql|mariadb|percona' \
  || echo "Aucun conteneur MySQL/MariaDB trouvé. La base est-elle installée hors Docker ?
  Vérifier alors :  systemctl status mysql mariadb 2>/dev/null; command -v mysqld"

titre "3. Moteur et version"
# MYSQL_CONTAINER peut être forcé si le nom n'est pas détecté automatiquement.
CONTENEUR="${MYSQL_CONTAINER:-$(docker ps --format '{{.Names}}\t{{.Image}}' \
  | grep -Ei 'mysql|mariadb|percona' | head -1 | cut -f1)}"
if [ -n "${CONTENEUR}" ]; then
  echo "Conteneur retenu : ${CONTENEUR}"
  docker exec "${CONTENEUR}" sh -c 'mysqld --version 2>/dev/null || mariadbd --version 2>/dev/null' \
    || echo "  (binaire serveur non trouvé dans le conteneur)"
  echo "--- variables utiles (nécessite le mot de passe root) ---"
  echo "docker exec -it ${CONTENEUR} mysql -uroot -p -e \\"
  echo "  \"SELECT VERSION(), @@version_comment, @@character_set_server, @@collation_server, @@have_ssl, @@require_secure_transport;\""
else
  echo "Aucun conteneur retenu — définir MYSQL_CONTAINER=<nom> et relancer."
fi

titre "4. Réseaux Docker du conteneur de base"
if [ -n "${CONTENEUR}" ]; then
  docker inspect -f '{{range $net, $conf := .NetworkSettings.Networks}}{{$net}} (IP {{$conf.IPAddress}}){{"\n"}}{{end}}' \
    "${CONTENEUR}"
fi

titre "5. Ports publiés par le conteneur de base"
if [ -n "${CONTENEUR}" ]; then
  docker inspect -f '{{json .NetworkSettings.Ports}}' "${CONTENEUR}"
  echo
  echo "Un port publié sur 0.0.0.0 rend la base joignable depuis Internet."
  echo "Publié sur 127.0.0.1 seulement, elle ne l'est pas."
fi

titre "6. Volume de données du conteneur de base"
if [ -n "${CONTENEUR}" ]; then
  docker inspect -f '{{range .Mounts}}{{.Type}} {{.Name}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}' \
    "${CONTENEUR}"
fi

titre "7. Réseaux Docker existants (pour rattacher l'app, option B)"
docker network ls

titre "8. Conteneur Traefik et son réseau"
TRAEFIK="$(docker ps --format '{{.Names}}\t{{.Image}}' | grep -Ei 'traefik' | head -1 | cut -f1)"
if [ -n "${TRAEFIK}" ]; then
  echo "Conteneur Traefik : ${TRAEFIK}"
  docker inspect -f '{{range $net, $conf := .NetworkSettings.Networks}}{{$net}}{{"\n"}}{{end}}' "${TRAEFIK}"
  echo "--- resolver(s) ACME déclaré(s) dans la commande du conteneur ---"
  docker inspect -f '{{json .Config.Cmd}}' "${TRAEFIK}" | tr ',' '\n' | grep -i 'certificatesresolvers' \
    || echo "  (aucun resolver dans Cmd : il est probablement dans un fichier de configuration statique)"
  echo "--- entryPoints déclarés ---"
  docker inspect -f '{{json .Config.Cmd}}' "${TRAEFIK}" | tr ',' '\n' | grep -i 'entrypoints' \
    || echo "  (aucun entryPoint dans Cmd : voir le fichier de configuration statique)"
else
  echo "Aucun conteneur Traefik trouvé."
fi

titre "9. Ports en écoute sur l'hôte"
(ss -tlnp 2>/dev/null || netstat -tlnp 2>/dev/null) | grep -E 'LISTEN' | sort -u

titre "10. Pare-feu"
ufw status verbose 2>/dev/null || echo "ufw absent ou inaccessible (essayer : sudo ufw status verbose)"

titre "11. Ressources disponibles"
free -h | head -2
df -h / /var/lib/docker 2>/dev/null | sort -u

printf '\n\033[1mÀ reporter :\033[0m nom du conteneur de base, moteur + version,\n'
printf 'réseau(x) Docker, ports publiés, réseau de Traefik, resolver ACME, état de ufw.\n'
