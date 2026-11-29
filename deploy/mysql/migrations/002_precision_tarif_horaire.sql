-- 002 — Précision du tarif horaire (HF-01)
--
-- Un TJM de 333 USD donne un tarif horaire de 41,625 USD. Stocké sur deux
-- décimales, il devient 41,62 ou 41,63, et 8 heures facturées font 332,96 ou
-- 333,04 au lieu de 333. Les colonnes de TARIF passent donc à six décimales.
--
-- Un TJM à deux décimales divisé par 8 compte au plus cinq décimales
-- (1/800 = 0,00125) : six suffisent toujours et laissent une marge.
--
-- Les colonnes de MONTANT restent sur deux décimales : seul le montant final
-- est arrondi au centime, jamais le tarif en amont.
--
-- Élargir la précision est une opération non destructive : 41.62 devient
-- 41.620000, et aucune valeur existante ne change. Les factures émises
-- conservent exactement leurs montants.
--
-- Réexécutable : la précision courante est lue dans information_schema avant
-- toute modification.

SET @base := DATABASE();

-- ── users.tjm_heure ────────────────────────────────────────────────────── #
SET @sql := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @base AND TABLE_NAME = 'users'
      AND COLUMN_NAME = 'tjm_heure' AND NUMERIC_SCALE = 6) = 0,
  'ALTER TABLE `users` MODIFY COLUMN `tjm_heure` DECIMAL(14,6) NULL',
  'DO 0');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- ── entries.taux_applique ──────────────────────────────────────────────── #
SET @sql := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @base AND TABLE_NAME = 'entries'
      AND COLUMN_NAME = 'taux_applique' AND NUMERIC_SCALE = 6) = 0,
  'ALTER TABLE `entries` MODIFY COLUMN `taux_applique` DECIMAL(14,6) NOT NULL',
  'DO 0');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- ── invoice_labor.taux ─────────────────────────────────────────────────── #
-- Les lignes déjà figées gardent leur valeur : seule la précision du type
-- change, pas le contenu.
SET @sql := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @base AND TABLE_NAME = 'invoice_labor'
      AND COLUMN_NAME = 'taux' AND NUMERIC_SCALE = 6) = 0,
  'ALTER TABLE `invoice_labor` MODIFY COLUMN `taux` DECIMAL(14,6) NOT NULL',
  'DO 0');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SELECT '002 appliquée' AS resultat;
