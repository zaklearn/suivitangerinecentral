-- Contrôles après création. À lancer en root :
--   docker exec -i "$MYSQL_CONTAINER" mysql -uroot -p < deploy/mysql/02_verify.sql

SELECT '--- base et collation ---' AS '';
SELECT SCHEMA_NAME, DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME
  FROM information_schema.SCHEMATA
 WHERE SCHEMA_NAME = 'suivi_tangerine';

SELECT '--- comptes suivi_app ---' AS '';
SELECT User, Host, ssl_type, plugin
  FROM mysql.user
 WHERE User = 'suivi_app';

SELECT '--- droits accordés ---' AS '';
SHOW GRANTS FOR 'suivi_app'@'%';

SELECT '--- TLS du serveur ---' AS '';
SHOW VARIABLES WHERE Variable_name IN
  ('have_ssl', 'have_openssl', 'require_secure_transport',
   'ssl_ca', 'ssl_cert', 'ssl_key', 'version', 'version_comment');

SELECT '--- tables créées par bootstrap() (vide avant le 1er lancement) ---' AS '';
SELECT TABLE_NAME, TABLE_ROWS, TABLE_COLLATION
  FROM information_schema.TABLES
 WHERE TABLE_SCHEMA = 'suivi_tangerine'
 ORDER BY TABLE_NAME;
