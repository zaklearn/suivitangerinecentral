"""Migrations SQL — mode lecture seule et compatibilité MySQL 8.4.

Le script est éprouvé avec un `docker` et un `mysql` simulés, qui consignent
tout ce qui leur est soumis : c'est ce qui permet de vérifier que `--dry-run`
n'écrit vraiment rien, sans serveur MySQL.
"""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parent.parent
MIGRATIONS = RACINE / "deploy" / "mysql" / "migrations"

FAUX_MYSQL = """#!/bin/sh
# Consigne arguments et entrée standard, puis répond le minimum utile.
{
  echo "--- ARGS: $*"
  if [ ! -t 0 ]; then cat; fi
} >> "$JOURNAL_SQL"
case "$*" in
  *information_schema*) echo 0 ;;
  *) : ;;
esac
exit 0
"""

FAUX_DOCKER = """#!/bin/sh
case "$1" in
  inspect) exit 0 ;;
  exec)
    shift
    while [ $# -gt 0 ]; do
      case "$1" in
        -i|-t|-it) shift ;;
        -e) shift 2 ;;
        *) break ;;
      esac
    done
    shift                      # nom du conteneur
    [ "$1" = "sh" ] && shift
    [ "$1" = "-c" ] && shift
    exec sh -c "$@"
    ;;
esac
exit 1
"""


@pytest.fixture()
def bac_a_sable(tmp_path):
    """PATH contenant un `docker` et un `mysql` simulés, et un journal SQL."""
    binaires = tmp_path / "bin"
    binaires.mkdir()
    journal = tmp_path / "sql.log"
    journal.touch()
    for nom, contenu in (("docker", FAUX_DOCKER), ("mysql", FAUX_MYSQL)):
        chemin = binaires / nom
        chemin.write_text(contenu)
        chemin.chmod(chemin.stat().st_mode | stat.S_IEXEC)

    env = dict(os.environ)
    env["PATH"] = f"{binaires}:{env['PATH']}"
    env["JOURNAL_SQL"] = str(journal)
    env["MYSQL_CONTAINER"] = "tcpayment-db"
    env["BASE"] = "suivi_tangerine"
    env["SECRET_ROOT"] = str(tmp_path / "absent")
    env["MYSQL_ROOT_PASSWORD"] = "simule"
    return env, journal


def lancer(env, *args):
    return subprocess.run(
        ["bash", str(MIGRATIONS / "apply.sh"), *args],
        capture_output=True, text=True, env=env, cwd=str(MIGRATIONS), check=False,
    )


def test_dry_run_est_strictement_en_lecture_seule(bac_a_sable):
    """Aucune écriture, même quand schema_migrations n'existe pas encore.

    Le script créait le journal avant de regarder le mode : un `--dry-run` sur
    une base intacte y laissait donc une table.
    """
    env, journal = bac_a_sable
    resultat = lancer(env, "--dry-run")
    assert resultat.returncode == 0, resultat.stderr

    sql = journal.read_text().upper()
    assert "CREATE TABLE" not in sql
    assert "INSERT" not in sql
    assert "ALTER TABLE" not in sql
    assert "DROP" not in sql
    # Et il a bien lu : la présence du journal est vérifiée dans le catalogue.
    assert "INFORMATION_SCHEMA" in sql

    # Les deux migrations sont annoncées comme restant à appliquer.
    assert "001_socle_horaire_contractuel.sql" in resultat.stdout
    assert "002_precision_tarif_horaire.sql" in resultat.stdout
    assert "À APPLIQUER" in resultat.stdout


def test_application_cree_le_journal_et_envoie_les_migrations(bac_a_sable):
    """Hors dry-run, le journal est créé et chaque fichier est soumis."""
    env, journal = bac_a_sable
    resultat = lancer(env)
    assert resultat.returncode == 0, resultat.stderr

    sql = journal.read_text()
    assert "CREATE TABLE IF NOT EXISTS `schema_migrations`" in sql
    assert "INSERT INTO schema_migrations" in sql
    # Le contenu des migrations est bien passé au serveur.
    assert "jh_supplementaires" in sql
    assert "timesheet_selections" in sql
    assert "DECIMAL(14,6)" in sql


@pytest.mark.parametrize(
    "fichier",
    sorted(p.name for p in MIGRATIONS.glob("[0-9]*.sql")),
)
def test_aucune_syntaxe_mariadb(fichier):
    """`ADD COLUMN IF NOT EXISTS` n'existe pas sous MySQL 8.4."""
    contenu = (MIGRATIONS / fichier).read_text()
    sans_commentaires = "\n".join(
        ligne for ligne in contenu.splitlines() if not ligne.strip().startswith("--")
    )
    assert "ADD COLUMN IF NOT EXISTS" not in sans_commentaires
    assert "MODIFY COLUMN IF EXISTS" not in sans_commentaires
    # Les ajouts conditionnels passent par information_schema.
    if "ADD COLUMN" in sans_commentaires or "MODIFY COLUMN" in sans_commentaires:
        assert "information_schema.COLUMNS" in sans_commentaires


@pytest.mark.parametrize(
    "fichier",
    sorted(p.name for p in MIGRATIONS.glob("[0-9]*.sql")),
)
def test_migrations_sans_destruction(fichier):
    """Une migration n'efface ni ne vide quoi que ce soit."""
    contenu = "\n".join(
        ligne for ligne in (MIGRATIONS / fichier).read_text().splitlines()
        if not ligne.strip().startswith("--")
    ).upper()
    for interdit in ("DROP TABLE", "DROP COLUMN", "TRUNCATE", "DELETE FROM", "UPDATE "):
        assert interdit not in contenu, f"{fichier} contient {interdit}"
