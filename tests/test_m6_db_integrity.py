"""M6 — critères d'acceptation : bootstrap, snapshots, intégrité."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.entries_service import creer_entree
from core.enums import TypeActivite, Unite
from core.integrity import arrondi_money, calculer_consommation, verifier_integrite
from core.models import Config, Entry, Invoice


def test_bootstrap_idempotent(db):
    """Deux appels n'ajoutent ni config ni admin en double."""
    premier = db.bootstrap()
    second = db.bootstrap()
    assert premier["config_creee"] is False  # déjà créée par la fixture
    assert second["config_creee"] is False
    with db.get_session() as session:
        assert session.get(Config, 1) is not None


def test_health_check(db):
    assert db.health_check() is True


def test_saisie_en_jours_refusee(db, jeu):
    """La saisie est exclusivement horaire : 1 JH = 8 heures (G-01).

    Remplace l'ancien test qui validait la saisie en jours et le figeage de
    `heures_par_jour_snap`. Les entrées historiques en jours restent lisibles,
    mais plus aucune n'est créée.
    """
    with db.get_session() as session:
        entree, erreurs = creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 10, 1),
            Unite.JOUR, Decimal("2"), TypeActivite.FEDERAL,
        )
        assert entree is None
        assert erreurs and "exclusivement en heures" in erreurs[0]

    # L'équivalent horaire est accepté, et produit le même montant.
    with db.get_session() as session:
        entree, erreurs = creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 10, 1),
            Unite.HEURE, Decimal("16"), TypeActivite.FEDERAL,
        )
        assert not erreurs, erreurs
        assert entree.taux_applique == Decimal("100")
        assert entree.heures_par_jour_snap is None
        assert entree.montant == Decimal("1600.00")
        assert entree.heures_timesheet == Decimal("16")
        assert entree.heures_contrat == Decimal("16")


def test_entree_heure_sans_snapshot_heures(db, jeu):
    with db.get_session() as session:
        entree, erreurs = creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 10, 2),
            Unite.HEURE, Decimal("7.5"), TypeActivite.FEDERAL,
        )
        assert not erreurs, erreurs
        assert entree.taux_applique == Decimal("100")
        assert entree.heures_par_jour_snap is None
        assert entree.montant == Decimal("750.00")
        assert entree.heures_timesheet == Decimal("7.5")


def test_snapshot_du_tarif_survit_au_changement_de_tjm(db, jeu):
    """Changer le TJM ne retouche aucune tâche déjà saisie.

    Le snapshot de taux reste la garantie d'immuabilité. `heures_par_jour`
    n'est plus un paramètre : 1 JH = 8 heures est une constante métier.
    """
    from core.auth import modifier_utilisateur

    with db.get_session() as session:
        entree, erreurs = creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 10, 3),
            Unite.HEURE, Decimal("8"), TypeActivite.FEDERAL,
        )
        assert not erreurs, erreurs
        entry_id = entree.id

    with db.get_session() as session:
        modifier_utilisateur(
            session, jeu["admin"], jeu["expert"], tjm_heure=Decimal("150")
        )

    with db.get_session() as session:
        entree = session.get(Entry, entry_id)
        assert entree.taux_applique == Decimal("100")
        assert entree.montant == Decimal("800.00")
        assert entree.heures_timesheet == Decimal("8")


def test_integrite_detecte_et_repare_un_montant(db, jeu):
    """La règle 1 repère un montant incohérent et le recalcule."""
    with db.get_session() as session:
        entree, _ = creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 10, 4),
            Unite.HEURE, Decimal("4"), TypeActivite.FEDERAL,
        )
        entry_id = entree.id

    with db.get_session() as session:
        session.get(Entry, entry_id).montant = Decimal("1.00")

    with db.get_session() as session:
        rapport = verifier_integrite(session, reparer=False)
        assert not rapport.ok
        assert any(a.regle == "1-montant" for a in rapport.anomalies)
        assert rapport.nb_reparees == 0

    with db.get_session() as session:
        rapport = verifier_integrite(session, reparer=True)
        assert rapport.nb_reparees >= 1

    with db.get_session() as session:
        assert session.get(Entry, entry_id).montant == Decimal("400.00")
        assert verifier_integrite(session).ok


def test_integrite_signale_un_total_de_facture_faux_sans_reparer(db, jeu, facture_emise):
    """Une facture émise est signalée, jamais réparée."""
    with db.get_session() as session:
        session.get(Invoice, facture_emise).total_net = Decimal("1.00")

    with db.get_session() as session:
        rapport = verifier_integrite(session, reparer=True)
        anomalies = [a for a in rapport.anomalies if a.regle == "4-totaux-facture"]
        assert anomalies
        assert all(not a.reparee for a in anomalies)
        assert session.get(Invoice, facture_emise).total_net == Decimal("1.00")


def test_invoice_labor_inchangee_apres_changement_de_tjm(db, jeu, facture_emise):
    """Le TJM peut changer : les lignes figées de la facture ne bougent pas."""
    from core.auth import modifier_utilisateur

    with db.get_session() as session:
        avant = [
            (l.item, Decimal(l.quantite), Decimal(l.taux), Decimal(l.montant))
            for l in session.get(Invoice, facture_emise).labor_lines
        ]
        assert avant

    with db.get_session() as session:
        modifier_utilisateur(session, jeu["admin"], jeu["expert"], tjm_heure=Decimal("999"))

    with db.get_session() as session:
        apres = [
            (l.item, Decimal(l.quantite), Decimal(l.taux), Decimal(l.montant))
            for l in session.get(Invoice, facture_emise).labor_lines
        ]
    assert apres == avant


def test_consommation_contractuelle_en_heures(db, jeu):
    """La consommation se tient en heures, et les JH en sont dérivés (CF-03).

    Remplace l'ancien test de l'option C : la référence n'est plus
    l'allocation individuelle en jours, mais le volume contractuel du Task
    Order en heures.
    """
    from core.integrity import consommation_projet

    with db.get_session() as session:
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 10, 5),
            Unite.HEURE, Decimal("16"), TypeActivite.FEDERAL,
        )
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 10, 6),
            Unite.HEURE, Decimal("12"), TypeActivite.FEDERAL,
        )

    with db.get_session() as session:
        conso = consommation_projet(session, jeu["projet"])
        assert len(conso) == 1
        c = conso[0]
        # Projet de 50 JH = 400 h ; 16 + 12 = 28 h imputées.
        assert c.heures_autorisees == Decimal("400")
        assert c.heures_consommees == Decimal("28")
        assert c.heures_restantes == Decimal("372")
        assert c.jh_consommes == Decimal("3.50")
        assert c.pct == Decimal("7.00")

    # Le suivi par couple (expert, projet) subsiste pour l'affectation (G-03).
    with db.get_session() as session:
        couples = calculer_consommation(session, user_id=jeu["expert"], project_id=jeu["projet"])
        assert len(couples) == 1
        assert couples[0].jours_consommes == Decimal("3.50")
        assert couples[0].jours_alloues == Decimal("20")


def test_imputation_independante_de_la_facturabilite(db, jeu):
    """Les quatre combinaisons imputable x facturable sont représentables (G-02)."""
    from core.integrity import consommation_projet

    combinaisons = [(True, True), (True, False), (False, True), (False, False)]
    with db.get_session() as session:
        for index, (impute, facturable) in enumerate(combinaisons, start=1):
            entree, erreurs = creer_entree(
                session, jeu["expert"], jeu["expert"], jeu["projet"],
                date(2026, 10, index), Unite.HEURE, Decimal("2"),
                TypeActivite.FEDERAL, facturable=facturable, impute_contrat=impute,
            )
            assert not erreurs, (impute, facturable, erreurs)
            assert entree.impute_contrat is impute
            assert entree.facturable is facturable

    with db.get_session() as session:
        c = consommation_projet(session, jeu["projet"])[0]
        # Seules les deux tâches imputables consomment : 2 x 2 h.
        assert c.heures_consommees == Decimal("4")


def test_arrondi_money_half_up():
    assert arrondi_money(Decimal("1.005")) == Decimal("1.01")
    assert arrondi_money(Decimal("2.344")) == Decimal("2.34")
