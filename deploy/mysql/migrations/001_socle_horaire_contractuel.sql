-- 001 — Socle horaire et contractuel (sprint de finalisation)
--
-- Ajoute ce dont les correctifs CF-02, CF-04, CF-05, CF-08 et CF-09 ont
-- besoin. Réexécutable sans effet : chaque ajout est précédé d'un contrôle
-- dans information_schema.
--
-- MySQL 8.4 : la syntaxe `ADD COLUMN IF NOT EXISTS` est propre à MariaDB et
-- n'existe pas ici. D'où les blocs PREPARE / EXECUTE conditionnels.
--
-- Ne modifie AUCUNE donnée existante, et ne touche à aucune facture émise.
-- Les colonnes arrivent avec une valeur par défaut qui reproduit le
-- comportement antérieur :
--   * projects.jh_supplementaires = 0   -> volume autorisé inchangé
--   * entries.impute_contrat      = 1   -> consommation inchangée (G-02)
--   * projects.motif_cloture      = NULL pour les projets déjà clos
--   * invoice_labor.entry_id      = NULL pour les lignes déjà figées

SET @base := DATABASE();

-- ── projects.jh_supplementaires ────────────────────────────────────────── #
SET @sql := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @base AND TABLE_NAME = 'projects'
      AND COLUMN_NAME = 'jh_supplementaires') = 0,
  'ALTER TABLE `projects`
     ADD COLUMN `jh_supplementaires` DECIMAL(10,2) NOT NULL DEFAULT 0
     AFTER `budget_jours`',
  'DO 0');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- ── projects.motif_cloture ─────────────────────────────────────────────── #
SET @sql := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @base AND TABLE_NAME = 'projects'
      AND COLUMN_NAME = 'motif_cloture') = 0,
  'ALTER TABLE `projects`
     ADD COLUMN `motif_cloture` ENUM(''epuisement'',''achevement'') NULL
     AFTER `statut`',
  'DO 0');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- ── entries.impute_contrat ─────────────────────────────────────────────── #
-- Défaut 1 : toutes les tâches existantes restent imputables, ce qui laisse
-- les soldes historiques intacts (arbitrage G-02, option a).
SET @sql := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @base AND TABLE_NAME = 'entries'
      AND COLUMN_NAME = 'impute_contrat') = 0,
  'ALTER TABLE `entries`
     ADD COLUMN `impute_contrat` TINYINT(1) NOT NULL DEFAULT 1
     AFTER `facturable`',
  'DO 0');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- ── invoice_labor.entry_id ─────────────────────────────────────────────── #
-- Volontairement SANS clé étrangère : la ligne figée est un document émis et
-- doit survivre à la disparition de la tâche d'origine.
SET @sql := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @base AND TABLE_NAME = 'invoice_labor'
      AND COLUMN_NAME = 'entry_id') = 0,
  'ALTER TABLE `invoice_labor`
     ADD COLUMN `entry_id` INT NULL AFTER `item`,
     ADD INDEX `ix_invoice_labor_entry_id` (`entry_id`)',
  'DO 0');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- ── alerts.user_id devient NULL ────────────────────────────────────────── #
-- Une alerte contractuelle porte sur un Task Order, tous experts confondus.
-- Les alertes existantes gardent leur user_id.
SET @sql := IF(
  (SELECT IS_NULLABLE FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @base AND TABLE_NAME = 'alerts'
      AND COLUMN_NAME = 'user_id') = 'NO',
  'ALTER TABLE `alerts` MODIFY COLUMN `user_id` INT NULL',
  'DO 0');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- ── timesheet_selections ───────────────────────────────────────────────── #
-- Mémorise la dernière sélection mensuelle (CF-08). entry_id NULL marque une
-- sélection enregistrée mais vide, à distinguer d'une absence de sélection.
CREATE TABLE IF NOT EXISTS `timesheet_selections` (
  `id`         INT NOT NULL AUTO_INCREMENT,
  `user_id`    INT NOT NULL,
  `annee`      INT NOT NULL,
  `mois`       INT NOT NULL,
  `entry_id`   INT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_ts_sel` (`user_id`, `annee`, `mois`, `entry_id`),
  KEY `ix_timesheet_selections_user_id` (`user_id`),
  CONSTRAINT `fk_ts_sel_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

SELECT '001 appliquée' AS resultat;
