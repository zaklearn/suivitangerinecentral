"""HOTFIX V2 — précision du tarif, concurrence, atomicité, migrations.

Les scénarios de concurrence MySQL ne sont pas validés ici : SQLite sérialise
les transactions en écriture, `FOR UPDATE` y est un no-op, et aucun moteur
MySQL n'est accessible dans cet environnement. Ce qui EST vérifié : que le
SQL émis sous dialecte MySQL porte bien les verrous attendus, et que
l'atomicité applicative tient — ces deux points, eux, sont testables partout.
"""
from __future__ import annotations

import subprocess
from datetime import date
from decimal import Decimal

import openpyxl
from sqlalchemy import select
from sqlalchemy.dialects import mysql

from core.config_service import tarif_horaire_propose
from core.entries_service import creer_entree, modifier_entree
from core.enums import StatutFacture, TypeActivite, Unite
from core.integrity import expr_heures, heures_consommees_projet, solde_contractuel
from core.invoice_export import FORMAT_TAUX, generer_facture
from core.invoice_service import (
    attacher_entrees,
    creer_brouillon,
    emettre,
    entrees_facturables,
)
from core.models import Entry, Invoice, Project, User
from core.pdf import libreoffice_disponible, xlsx_vers_pdf


# --------------------------------------------------------------------------- #
# HF-01 — précision du tarif horaire
# --------------------------------------------------------------------------- #
def test_tarif_horaire_propose_sans_arrondi():
    """TJM / 8 est exact, et n'est pas arrondi au centime en amont."""
    assert tarif_horaire_propose("333") == Decimal("41.625")
    assert tarif_horaire_propose("400") == Decimal("50")
    assert tarif_horaire_propose("333.33") == Decimal("41.66625")
    assert tarif_horaire_propose("-1") is None
    assert tarif_horaire_propose("abc") is None


def test_tjm_333_donne_333_pour_huit_heures(db, jeu):
    """Test obligatoire du hotfix : TJM 333, tarif 41,625, 8 h = 333 USD."""
    from core.auth import modifier_utilisateur

    taux = tarif_horaire_propose("333")
    with db.get_session() as session:
        modifier_utilisateur(
            session, jeu["admin"], jeu["expert"],
            tjm_jour=Decimal("333"), tjm_heure=taux,
        )
    with db.get_session() as session:
        # La précision survit à l'aller-retour en base.
        assert Decimal(session.get(User, jeu["expert"]).tjm_heure) == Decimal("41.625")

    with db.get_session() as session:
        entree, erreurs = creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 10, 1),
            Unite.HEURE, Decimal("8"), TypeActivite.FEDERAL, note_livrable="8 heures",
        )
        assert not erreurs, erreurs
        assert Decimal(entree.taux_applique) == Decimal("41.625")
        # Seul le montant est arrondi au centime, et il tombe juste.
        assert entree.montant == Decimal("333.00")
        entry_id = entree.id

    with db.get_session() as session:
        facture, erreurs = creer_brouillon(
            session, jeu["expert"], jeu["expert"], date(2026, 10, 1),
            date(2026, 10, 31), [entry_id],
        )
        assert not erreurs, erreurs
        invoice_id = facture.id
    with db.get_session() as session:
        facture, erreurs = emettre(session, jeu["expert"], invoice_id, date(2026, 10, 31))
        assert not erreurs, erreurs
        assert facture.sous_total_labor == Decimal("333.00")
        assert facture.total_net == Decimal("333.00")
        ligne = facture.labor_lines[0]
        assert Decimal(ligne.taux) == Decimal("41.625")
        assert ligne.montant == Decimal("333.00")
        flux, _ = generer_facture(session, invoice_id)

    octets = flux.getvalue()
    ws = openpyxl.load_workbook(flux).active
    assert ws["E16"].value == 8
    assert abs(ws["F16"].value - 41.625) < 1e-9
    # Le format du modèle afficherait $41,63 en regard d'un montant calculé
    # sur 41,625 : la facture serait visiblement incohérente.
    assert ws["F16"].number_format == FORMAT_TAUX
    assert ws["G16"].value.startswith("=IF(ISBLANK(")

    if libreoffice_disponible():
        pdf = xlsx_vers_pdf(octets, "hf01")
        texte = subprocess.run(
            ["pdftotext", "-layout", "-", "-"], input=pdf.getvalue(),
            capture_output=True, check=False,
        ).stdout.decode(errors="ignore")
        if texte:
            assert "$333.00" in texte
            assert "41.625" in texte


# --------------------------------------------------------------------------- #
# HF-02 — concurrence contractuelle
# --------------------------------------------------------------------------- #
def test_le_sql_mysql_verrouille_projet_et_entrees(db, jeu):
    """Le verrou porte sur le projet ET sur l'agrégation des tâches.

    Un `FOR UPDATE` sur la seule ligne du projet ne suffit pas : sous MySQL en
    REPEATABLE READ, une agrégation ordinaire est servie depuis l'instantané
    de la transaction. La lecture des tâches doit donc être verrouillante,
    seule façon d'obtenir la dernière version committée.
    """
    dialecte = mysql.dialect()

    sql_projet = str(
        select(Project).where(Project.id == 1).with_for_update().compile(dialect=dialecte)
    )
    assert "FOR UPDATE" in sql_projet

    sql_entrees = str(
        select(Entry.id, expr_heures(True))
        .where(Entry.project_id == 1)
        .with_for_update()
        .compile(dialect=dialecte)
    )
    assert "FOR UPDATE" in sql_entrees
    assert "impute_contrat" in sql_entrees


def test_solde_contractuel_verrouille_les_deux_lectures(db, jeu, entrees, monkeypatch):
    """`verrouiller=True` propage le verrou jusqu'à l'agrégation des tâches."""
    vus: list[bool] = []
    original = heures_consommees_projet

    def espion(session, project_id, exclure_entry_id=None, verrouiller=False):
        vus.append(verrouiller)
        return original(session, project_id, exclure_entry_id, verrouiller)

    monkeypatch.setattr("core.integrity.heures_consommees_projet", espion)

    with db.get_session() as session:
        solde_contractuel(session, jeu["projet"], verrouiller=True)
        solde_contractuel(session, jeu["projet"], verrouiller=False)
    assert vus == [True, False]


def test_consommation_identique_avec_ou_sans_verrou(db, jeu, entrees):
    """Les deux chemins de lecture donnent le même total."""
    with db.get_session() as session:
        sans = heures_consommees_projet(session, jeu["projet"], verrouiller=False)
        avec = heures_consommees_projet(session, jeu["projet"], verrouiller=True)
    assert sans == avec == Decimal("31")


def test_octroi_de_jh_refuse_de_passer_sous_le_consomme(db, jeu, entrees):
    """Le volume autorisé est modifié sous verrou, et reste cohérent."""
    from core.config_service import accorder_jh_supplementaires

    with db.get_session() as session:
        # 31 h imputées ; retirer tout le volume initial serait incohérent.
        _, erreurs = accorder_jh_supplementaires(
            session, jeu["admin"], jeu["projet"], Decimal("-50"), "retrait total"
        )
        assert erreurs and "impossible" in erreurs[0].lower()


# --------------------------------------------------------------------------- #
# HF-03 — facturation atomique
# --------------------------------------------------------------------------- #
def test_rattachement_refuse_ne_laisse_rien_de_partiel(db, jeu, entrees):
    """Un refus sur la dernière tâche n'en rattache aucune.

    La boucle écrivait au fur et à mesure, et renvoyer une liste d'erreurs est
    un retour normal, suivi d'un commit : les premières tâches restaient donc
    rattachées à une facture jamais voulue.
    """
    with db.get_session() as session:
        hors, erreurs = creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 11, 20),
            Unite.HEURE, Decimal("4"), TypeActivite.FEDERAL,
        )
        assert not erreurs, erreurs
        facture, erreurs = creer_brouillon(
            session, jeu["expert"], jeu["expert"], date(2026, 10, 1), date(2026, 10, 31)
        )
        assert not erreurs, erreurs
        invoice_id, hors_id = facture.id, hors.id

    with db.get_session() as session:
        # Les deux premières sont éligibles, la troisième est hors période.
        erreurs = attacher_entrees(
            session, jeu["expert"], invoice_id, [entrees[0], entrees[1], hors_id]
        )
        assert erreurs and "période" in erreurs[0]

    with db.get_session() as session:
        for entry_id in entrees + [hors_id]:
            assert session.get(Entry, entry_id).invoice_id is None
        facture = session.get(Invoice, invoice_id)
        assert facture.sous_total_labor == Decimal("0")


def test_brouillon_echoue_ne_laisse_aucun_brouillon(db, jeu, entrees):
    """Une création de brouillon refusée ne laisse pas de facture parasite."""
    with db.get_session() as session:
        avant = len(list(session.scalars(select(Invoice))))

    with db.get_session() as session:
        hors, _ = creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 11, 20),
            Unite.HEURE, Decimal("4"), TypeActivite.FEDERAL,
        )
        hors_id = hors.id

    with db.get_session() as session:
        facture, erreurs = creer_brouillon(
            session, jeu["expert"], jeu["expert"], date(2026, 10, 1),
            date(2026, 10, 31), [hors_id],
        )
        assert facture is None
        assert erreurs

    with db.get_session() as session:
        apres = len(list(session.scalars(select(Invoice))))
        assert apres == avant
        assert session.get(Entry, hors_id).invoice_id is None


def test_tache_non_rattachable_a_deux_factures(db, jeu, entrees):
    """La seconde facture qui réclame une tâche déjà prise la refuse."""
    with db.get_session() as session:
        f1, erreurs = creer_brouillon(
            session, jeu["expert"], jeu["expert"], date(2026, 10, 1),
            date(2026, 10, 31), [entrees[0]],
        )
        assert not erreurs, erreurs
        f2, erreurs = creer_brouillon(
            session, jeu["expert"], jeu["expert"], date(2026, 10, 1), date(2026, 10, 31)
        )
        assert not erreurs, erreurs
        id2 = f2.id

    with db.get_session() as session:
        erreurs = attacher_entrees(session, jeu["expert"], id2, [entrees[0]])
        assert erreurs and "déjà rattachée" in erreurs[0]

    with db.get_session() as session:
        assert session.get(Entry, entrees[0]).invoice_id == f1.id


def test_emission_recontrole_un_brouillon_modifie(db, jeu, brouillon, entrees):
    """Une tâche devenue non facturable après montage bloque l'émission."""
    with db.get_session() as session:
        _, erreurs = modifier_entree(
            session, jeu["expert"], entrees[0], facturable=False
        )
        assert not erreurs, erreurs

    with db.get_session() as session:
        facture, erreurs = emettre(session, jeu["expert"], brouillon, date(2026, 10, 31))
        assert facture is None
        assert erreurs and "non facturable" in erreurs[0]

    with db.get_session() as session:
        facture = session.get(Invoice, brouillon)
        assert StatutFacture(facture.statut) is StatutFacture.BROUILLON
        assert facture.numero is None
        assert facture.labor_lines == []


def test_conflit_de_numerotation_ne_perd_ni_lignes_ni_statut(db, jeu, brouillon, monkeypatch):
    """Un premier numéro déjà pris est repris, sans tout annuler.

    `session.rollback()` annulait la transaction entière — donc les lignes
    figées et le statut qui venaient d'être posés. Un point de reprise autour
    de la seule attribution du numéro les préserve.
    """
    import core.invoice_service as service

    # Une facture occupe déjà le numéro que la première tentative demandera.
    with db.get_session() as session:
        session.add(Invoice(user_id=jeu["autre"], numero="COLLISION-001"))

    appels = {"n": 0}
    reel = service.prochain_numero

    def numero_en_conflit(session, user_id, annee):
        appels["n"] += 1
        if appels["n"] == 1:
            return "COLLISION-001"
        return reel(session, user_id, annee)

    monkeypatch.setattr(service, "prochain_numero", numero_en_conflit)

    with db.get_session() as session:
        facture, erreurs = emettre(session, jeu["expert"], brouillon, date(2026, 10, 31))
        assert not erreurs, erreurs

    assert appels["n"] >= 2, "le conflit n'a pas été rejoué"
    with db.get_session() as session:
        facture = session.get(Invoice, brouillon)
        assert StatutFacture(facture.statut) is StatutFacture.EMISE
        assert facture.numero == "TC-JD-2026-001"
        # Les lignes figées et les totaux ont survécu au conflit.
        assert len(facture.labor_lines) == 3
        assert facture.sous_total_labor == Decimal("3100.00")
        assert facture.date_emission == date(2026, 10, 31)


def test_pas_de_double_facturation_apres_emission(db, jeu, facture_emise, entrees):
    """Une tâche facturée n'est ni reproposée ni rattachable."""
    with db.get_session() as session:
        assert entrees_facturables(session, jeu["expert"]) == []
        autre, erreurs = creer_brouillon(
            session, jeu["expert"], jeu["expert"], date(2026, 10, 1), date(2026, 10, 31)
        )
        assert not erreurs, erreurs
        erreurs = attacher_entrees(session, jeu["expert"], autre.id, [entrees[0]])
        assert erreurs and "déjà rattachée" in erreurs[0]
