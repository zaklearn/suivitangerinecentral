-- ─────────────────────────────────────────────────────────────────────────
--  VARIANTE : base créée dans un conteneur MySQL PARTAGÉ, déjà en service.
--
--  L'architecture retenue le 29/11/2026 utilise une base DÉDIÉE, créée
--  automatiquement par deploy/stack/ (voir mysql/init/10-suivi-tangerine.sh).
--  Ce fichier ne sert donc que si l'on choisit un jour de loger la base dans
--  un conteneur existant — paie-db ou hbn-portfolio-db-1, par exemple.
-- ─────────────────────────────────────────────────────────────────────────

-- Création de la base et de l'utilisateur applicatif.
--
-- NE PAS exécuter ce fichier directement : il contient des marqueurs à
-- substituer. Passer par 01_create_db.sh, qui demande le mot de passe sans
-- l'afficher et sans le laisser dans l'historique du shell.
--
-- Marqueurs substitués par 01_create_db.sh :
--   __MOTDEPASSE__   mot de passe de suivi_app
--   __HOTE_CLIENT__  hôte(s) depuis lesquels suivi_app peut se connecter
--   __REQUIRE_SSL__  « REQUIRE SSL » (base exposée) ou vide (réseau privé)
--
-- Idempotent : relançable sans erreur sur une base déjà créée.

-- utf8mb4_unicode_ci plutôt que le utf8mb4_0900_ai_ci par défaut de MySQL 8 :
-- cette collation existe aussi sous MariaDB, donc le même script vaut pour les
-- deux moteurs. Les deux sont insensibles à la casse et aux accents ; elles ne
-- diffèrent que par la version de l'algorithme Unicode, sans effet ici.
CREATE DATABASE IF NOT EXISTS `suivi_tangerine`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE USER IF NOT EXISTS 'suivi_app'@'__HOTE_CLIENT__'
  IDENTIFIED BY '__MOTDEPASSE__'
  __REQUIRE_SSL__;

-- Relance sur un utilisateur existant : le mot de passe et la contrainte SSL
-- sont réalignés sur ce que demande ce script.
ALTER USER 'suivi_app'@'__HOTE_CLIENT__'
  IDENTIFIED BY '__MOTDEPASSE__'
  __REQUIRE_SSL__;

-- Droits limités à cette seule base. CREATE, ALTER, INDEX et REFERENCES sont
-- nécessaires : bootstrap() appelle create_all(), qui crée les 11 tables et
-- leurs clés étrangères au premier lancement.
-- DROP est volontairement exclu — create_all() ne supprime jamais rien. À
-- n'accorder que temporairement, si une migration future l'exige.
GRANT SELECT, INSERT, UPDATE, DELETE,
      CREATE, ALTER, INDEX, REFERENCES
  ON `suivi_tangerine`.*
  TO 'suivi_app'@'__HOTE_CLIENT__';

FLUSH PRIVILEGES;
