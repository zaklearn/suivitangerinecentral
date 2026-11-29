"""M7 et M8 — métriques du dashboard, seuils, alertes et demandes d'extras."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import openpyxl

from core.alerts_service import (
    STATUT_ALERTE,
    STATUT_CRITIQUE,
    STATUT_EPUISE,
    STATUT_OK,
    brouillon_demande_extras,
    date_projetee_epuisement,
    depassement_a_signaler,
    exporter_vue_xlsx,
    generer_alertes,
    lister_alertes,
    marquer_alerte_traitee,
    statut_couple,
    tableau_supervision,
)
from core.entries_service import creer_entree
from core.enums import NiveauAlerte, StatutAlerte, TypeActivite, Unite
from core.integrity import calculer_consommation
from core.metrics_service import (
    avancement_par_projet,
    consommation_par_expert,
    facture_par_mois,
    kpis_factures,
    kpis_projets,
    kpis_taches,
    repartition_heures,
    timeline_livrables,
)


# --------------------------------------------------------------------------- #
# M7
# --------------------------------------------------------------------------- #
def test_kpis_taches_perimetre_expert(db, jeu, entrees):
    with db.get_session() as session:
        creer_entree(
            session, jeu["autre"], jeu["autre"], jeu["projet"], date(2026, 10, 9),
            Unite.HEURE, Decimal("8"), TypeActivite.FEDERAL,
        )
    with db.get_session() as session:
        siens = kpis_taches(session, user_id=jeu["expert"])
        tous = kpis_taches(session, user_id=None)
    assert siens["nb_entrees"] == 3
    assert siens["heures"] == Decimal("31.00")  # 7,5 + 16 + 7,5
    assert siens["jours"] == Decimal("3.88")
    assert siens["montant_facturable"] == Decimal("3100.00")
    assert tous["nb_entrees"] == 4
    assert tous["heures"] == Decimal("39.00")


def test_kpis_taches_concordent_avec_la_regle_d_integrite(db, jeu, entrees):
    """Les jours du dashboard sont ceux de la règle 5."""
    with db.get_session() as session:
        kpis = kpis_taches(session, user_id=jeu["expert"])
        couples = calculer_consommation(session, user_id=jeu["expert"])
    assert kpis["jours"] == sum(c.jours_consommes for c in couples).quantize(Decimal("0.01"))


def test_kpis_factures(db, jeu, facture_emise):
    from core.invoice_service import marquer_payee

    with db.get_session() as session:
        kpis = kpis_factures(session, user_id=jeu["expert"])
    assert kpis["par_statut"]["emise"]["nb"] == 1
    assert kpis["montant_facture"] == Decimal("2850.00")
    assert kpis["montant_en_attente"] == Decimal("2850.00")
    assert kpis["montant_paye"] == Decimal("0")

    with db.get_session() as session:
        marquer_payee(session, jeu["expert"], facture_emise)
    with db.get_session() as session:
        kpis = kpis_factures(session, user_id=jeu["expert"])
    assert kpis["montant_paye"] == Decimal("2850.00")
    assert kpis["montant_en_attente"] == Decimal("0")
    assert kpis["montant_facture"] == Decimal("2850.00")


def test_kpis_projets(db, jeu, entrees):
    with db.get_session() as session:
        kpis = kpis_projets(session)
    assert kpis["nb_projets_actifs"] == 2
    assert kpis["nb_livrables"] == 1
    assert kpis["nb_livrables_livres"] == 0


def test_avancement_par_projet(db, jeu, entrees):
    """Le dashboard lit la même référence contractuelle que la supervision."""
    with db.get_session() as session:
        lignes = {l["projet"]: l for l in avancement_par_projet(session, user_id=jeu["expert"])}
    etude = lignes["Education Reform Study"]
    # 50 JH = 400 h ; fixture : 7,5 + 16 + 7,5 = 31 h imputées.
    assert etude["heures_autorisees"] == Decimal("400")
    assert etude["heures_consommees"] == Decimal("31")
    assert etude["heures_restantes"] == Decimal("369")
    assert etude["jours_consommes"] == Decimal("3.88")
    assert etude["pct"] == Decimal("7.75")


def test_dashboard_et_supervision_concordent(db, jeu, entrees):
    """Un seul calcul alimente les deux écrans : ils ne peuvent pas diverger."""
    from core.integrity import consommation_projet

    with db.get_session() as session:
        dash = {l["project_id"]: l for l in avancement_par_projet(session)}
        sup = {l.project_id: l for l in tableau_supervision(session)}
        ref = {c.project_id: c for c in consommation_projet(session)}

    for pid in ref:
        assert dash[pid]["heures_consommees"] == ref[pid].heures_consommees
        assert sup[pid].heures_consommees == ref[pid].heures_consommees
        assert dash[pid]["heures_autorisees"] == ref[pid].heures_autorisees
        assert sup[pid].heures_autorisees == ref[pid].heures_autorisees
        assert dash[pid]["pct"] == sup[pid].pct == ref[pid].pct


def test_facture_par_mois(db, jeu, facture_emise):
    with db.get_session() as session:
        lignes = facture_par_mois(session, user_id=jeu["expert"])
    assert lignes == [
        {
            "annee": 2026, "mois": 10, "periode": "2026-10",
            "montant_emis": Decimal("2850.00"), "montant_paye": Decimal("0.00"),
        }
    ]


def test_repartition_heures(db, jeu, entrees):
    with db.get_session() as session:
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet_b"], date(2026, 10, 10),
            Unite.HEURE, Decimal("4"), TypeActivite.BD,
        )
    with db.get_session() as session:
        par_activite = {l["libelle"]: l["heures"] for l in repartition_heures(
            session, "type_activite", user_id=jeu["expert"]
        )}
        par_projet = {l["libelle"]: l["heures"] for l in repartition_heures(
            session, "projet", user_id=jeu["expert"]
        )}
    assert par_activite == {"federal": Decimal("31.00"), "bd": Decimal("4.00")}
    assert par_projet["Education Reform Study"] == Decimal("31.00")
    assert par_projet["Proposal: Literacy Baseline"] == Decimal("4.00")


def test_timeline_livrables(db, jeu, entrees):
    with db.get_session() as session:
        lignes = timeline_livrables(session, user_id=jeu["expert"])
    assert len(lignes) == 1
    assert lignes[0]["intitule"] == "Inception report"
    assert lignes[0]["echeance"] == date(2026, 11, 30)


def test_consommation_par_expert(db, jeu, entrees):
    with db.get_session() as session:
        lignes = {l["expert"]: l for l in consommation_par_expert(session)}
    jane = lignes["Jane Doe"]
    assert jane["jours_alloues"] == Decimal("24.00")  # 20 + 4
    assert jane["jours_consommes"] == Decimal("3.88")


# --------------------------------------------------------------------------- #
# M8
# --------------------------------------------------------------------------- #
def test_statut_selon_les_seuils():
    assert statut_couple(Decimal("50"), Decimal("10"), 80, 95) == STATUT_OK
    assert statut_couple(Decimal("80"), Decimal("4"), 80, 95) == STATUT_ALERTE
    assert statut_couple(Decimal("95"), Decimal("1"), 80, 95) == STATUT_CRITIQUE
    assert statut_couple(Decimal("100"), Decimal("0"), 80, 95) == STATUT_EPUISE
    # L'épuisement prime sur le pourcentage.
    assert statut_couple(Decimal("10"), Decimal("-1"), 80, 95) == STATUT_EPUISE


def test_franchissement_de_seuil_fait_basculer_le_statut(db, jeu):
    """Les seuils portent sur le volume contractuel du Task Order (CF-03).

    Le projet B vaut 10 JH = 80 h. 64 h -> 80 % ; 78 h -> 97,5 %.
    """
    with db.get_session() as session:
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet_b"], date(2026, 10, 1),
            Unite.HEURE, Decimal("64"), TypeActivite.BD,
        )
    with db.get_session() as session:
        ligne = next(
            l for l in tableau_supervision(session, project_id=jeu["projet_b"])
            if l.project_id == jeu["projet_b"]
        )
        assert ligne.heures_autorisees == Decimal("80")
        assert ligne.heures_consommees == Decimal("64")
        assert ligne.pct == Decimal("80.00")
        assert ligne.statut == STATUT_ALERTE

    with db.get_session() as session:
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet_b"], date(2026, 10, 2),
            Unite.HEURE, Decimal("14"), TypeActivite.BD,
        )
    with db.get_session() as session:
        ligne = next(
            l for l in tableau_supervision(session, project_id=jeu["projet_b"])
            if l.project_id == jeu["projet_b"]
        )
        assert ligne.heures_consommees == Decimal("78")
        assert ligne.pct == Decimal("97.50")
        assert ligne.statut == STATUT_CRITIQUE
        assert ligne.heures_restantes == Decimal("2")
        assert ligne.jh_restants == Decimal("0.25")


def test_epuisement_puis_blocage_des_saisies(db, jeu):
    """Volume épuisé : statut Épuisé, et toute saisie imputable refusée (G-07)."""
    with db.get_session() as session:
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet_b"], date(2026, 10, 1),
            Unite.HEURE, Decimal("80"), TypeActivite.BD,
        )
    with db.get_session() as session:
        ligne = next(
            l for l in tableau_supervision(session, project_id=jeu["projet_b"])
            if l.project_id == jeu["projet_b"]
        )
        assert ligne.statut == STATUT_EPUISE
        assert ligne.heures_restantes == Decimal("0")
        message = depassement_a_signaler(session, jeu["expert"], jeu["projet_b"])
        assert message and "épuisé" in message.lower()

    # Le refus est posé côté service, pas seulement signalé.
    with db.get_session() as session:
        _, erreurs = creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet_b"], date(2026, 10, 3),
            Unite.HEURE, Decimal("1"), TypeActivite.BD,
        )
        assert erreurs and "Dépassement" in erreurs[0]

    # Une tâche NON imputable reste acceptée sur un projet actif.
    with db.get_session() as session:
        entree, erreurs = creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet_b"], date(2026, 10, 4),
            Unite.HEURE, Decimal("5"), TypeActivite.ADMIN, impute_contrat=False,
        )
        assert not erreurs, erreurs
        assert entree.heures_contrat == Decimal("0")


def test_projet_sans_volume_refuse_toute_saisie_imputable(db, jeu):
    """Sans volume contractuel, une tâche imputable est refusée (A03)."""
    from core.config_service import creer_projet, definir_allocation

    with db.get_session() as session:
        projet, erreurs = creer_projet(
            session, jeu["admin"], nom="TO sans volume", budget_jours=Decimal("0")
        )
        assert not erreurs, erreurs
        definir_allocation(session, jeu["admin"], jeu["expert"], projet.id, Decimal("0"))
        pid = projet.id

    with db.get_session() as session:
        _, erreurs = creer_entree(
            session, jeu["expert"], jeu["expert"], pid, date(2026, 10, 1),
            Unite.HEURE, Decimal("2"), TypeActivite.BD,
        )
        assert erreurs and "Aucun volume contractuel" in erreurs[0]

    with db.get_session() as session:
        _, erreurs = creer_entree(
            session, jeu["expert"], jeu["expert"], pid, date(2026, 10, 1),
            Unite.HEURE, Decimal("2"), TypeActivite.BD, impute_contrat=False,
        )
        assert not erreurs, erreurs


def test_tri_par_criticite(db, jeu):
    """Les Task Orders les plus critiques remontent en tête."""
    with db.get_session() as session:
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet_b"], date(2026, 10, 1),
            Unite.HEURE, Decimal("80"), TypeActivite.BD,
        )
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 10, 1),
            Unite.HEURE, Decimal("8"), TypeActivite.FEDERAL,
        )
    with db.get_session() as session:
        lignes = tableau_supervision(session)
    assert lignes[0].statut == STATUT_EPUISE
    assert lignes[0].project_id == jeu["projet_b"]
    assert lignes[-1].statut == STATUT_OK


def test_generation_d_alertes_idempotente(db, jeu):
    """Une alerte ouverte de même niveau n'est pas redoublée."""
    with db.get_session() as session:
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet_b"], date(2026, 10, 1),
            Unite.HEURE, Decimal("80"), TypeActivite.BD,
        )
    with db.get_session() as session:
        premieres = generer_alertes(session, jeu["deputy"])
        assert len(premieres) == 1
        assert NiveauAlerte(premieres[0].niveau) is NiveauAlerte.EPUISE
        # L'alerte porte sur le Task Order, pas sur un expert.
        assert premieres[0].project_id == jeu["projet_b"]
        assert premieres[0].user_id is None
    with db.get_session() as session:
        assert generer_alertes(session, jeu["deputy"]) == []
        assert len(lister_alertes(session, StatutAlerte.OUVERTE)) == 1


def test_alerte_marquee_traitee(db, jeu):
    with db.get_session() as session:
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet_b"], date(2026, 10, 1),
            Unite.HEURE, Decimal("80"), TypeActivite.BD,
        )
    with db.get_session() as session:
        alerte = generer_alertes(session, jeu["deputy"])[0]
        alert_id = alerte.id
    with db.get_session() as session:
        assert marquer_alerte_traitee(session, jeu["deputy"], alert_id) == []
    with db.get_session() as session:
        assert lister_alertes(session, StatutAlerte.OUVERTE) == []
        assert len(lister_alertes(session, StatutAlerte.TRAITEE)) == 1


def test_projection_d_epuisement(db, jeu):
    """Rythme récent non nul et solde restant : une date est proposée."""
    with db.get_session() as session:
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date.today(),
            Unite.HEURE, Decimal("40"), TypeActivite.FEDERAL,
        )
    with db.get_session() as session:
        projetee = date_projetee_epuisement(session, jeu["projet"])
        assert projetee is not None
        assert projetee > date.today()
        # Aucune saisie récente sur le projet B : pas de projection.
        assert date_projetee_epuisement(session, jeu["projet_b"]) is None


def test_demande_d_extras_est_un_brouillon(db, jeu, entrees):
    """La demande ne modifie pas le volume autorisé (G-02)."""
    from core.integrity import consommation_projet

    with db.get_session() as session:
        avant = consommation_projet(session, jeu["projet"])[0].heures_autorisees
        texte, erreurs = brouillon_demande_extras(
            session, jeu["deputy"], jeu["expert"], jeu["projet"], Decimal("5"),
            "Charge supplémentaire sur le volet quantitatif.",
        )
    assert not erreurs
    assert "Education Reform Study" in texte
    assert "JH supplémentaires demandés : 5" in texte
    assert "n'accorde aucun JH" in texte

    with db.get_session() as session:
        apres = consommation_projet(session, jeu["projet"])[0].heures_autorisees
    assert avant == apres


def test_octroi_de_jh_supplementaires(db, jeu):
    """Seul l'octroi augmente le volume, et le volume initial est conservé."""
    from core.config_service import accorder_jh_supplementaires
    from core.integrity import consommation_projet

    with db.get_session() as session:
        projet, erreurs = accorder_jh_supplementaires(
            session, jeu["admin"], jeu["projet"], Decimal("10"), "Avenant n°1"
        )
        assert not erreurs, erreurs
        assert projet.budget_jours == Decimal("50")
        assert projet.jh_supplementaires == Decimal("10")

    with db.get_session() as session:
        c = consommation_projet(session, jeu["projet"])[0]
        assert c.jh_initiaux == Decimal("50")
        assert c.jh_supplementaires == Decimal("10")
        assert c.jh_autorises == Decimal("60")
        assert c.heures_autorisees == Decimal("480")

    # Justification obligatoire, et retrait borné par ce qui est déjà accordé.
    with db.get_session() as session:
        _, erreurs = accorder_jh_supplementaires(
            session, jeu["admin"], jeu["projet"], Decimal("5"), "  "
        )
        assert erreurs and "justification" in erreurs[0].lower()
        _, erreurs = accorder_jh_supplementaires(
            session, jeu["admin"], jeu["projet"], Decimal("-20"), "retrait excessif"
        )
        assert erreurs and "impossible" in erreurs[0].lower()


def test_deux_motifs_de_cloture(db, jeu):
    """Le statut `clos` est conservé, avec deux motifs distincts (G-08)."""
    from core.config_service import creer_projet, modifier_projet
    from core.enums import MotifCloture, StatutProjet

    with db.get_session() as session:
        a, _ = creer_projet(session, jeu["admin"], nom="TO épuisé", budget_jours=Decimal("1"))
        b, _ = creer_projet(session, jeu["admin"], nom="TO achevé", budget_jours=Decimal("1"))
        ids = (a.id, b.id)

    with db.get_session() as session:
        projet, erreurs = modifier_projet(
            session, jeu["admin"], ids[0], statut=StatutProjet.CLOS,
            motif_cloture=MotifCloture.EPUISEMENT, forcer_cloture=True,
        )
        assert not erreurs, erreurs
        assert MotifCloture(projet.motif_cloture) is MotifCloture.EPUISEMENT
        projet, erreurs = modifier_projet(
            session, jeu["admin"], ids[1], statut=StatutProjet.CLOS,
            motif_cloture=MotifCloture.ACHEVEMENT, forcer_cloture=True,
        )
        assert not erreurs, erreurs
        assert MotifCloture(projet.motif_cloture) is MotifCloture.ACHEVEMENT

    # Rouvrir efface le motif : il ne décrirait plus rien.
    with db.get_session() as session:
        projet, erreurs = modifier_projet(
            session, jeu["admin"], ids[1], statut=StatutProjet.ACTIF
        )
        assert not erreurs, erreurs
        assert projet.motif_cloture is None


def test_cloture_informe_du_solde_restant(db, jeu):
    """Avant de clôturer, le solde non consommé est annoncé (G-09)."""
    from core.config_service import avertissement_cloture

    with db.get_session() as session:
        creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 10, 1),
            Unite.HEURE, Decimal("360"), TypeActivite.FEDERAL,
        )
    with db.get_session() as session:
        messages = avertissement_cloture(session, jeu["projet"])
    joint = " ".join(messages)
    assert "40" in joint and "5" in joint, joint
    assert "aucune tâche ni facturation" in joint.lower()


def test_saisie_refusee_sur_projet_clos(db, jeu):
    """La clôture bloque les saisies côté service, pas seulement dans l'UI."""
    from core.config_service import modifier_projet
    from core.enums import MotifCloture, StatutProjet

    with db.get_session() as session:
        _, erreurs = modifier_projet(
            session, jeu["admin"], jeu["projet"], statut=StatutProjet.CLOS,
            motif_cloture=MotifCloture.ACHEVEMENT, forcer_cloture=True,
        )
        assert not erreurs, erreurs

    with db.get_session() as session:
        _, erreurs = creer_entree(
            session, jeu["expert"], jeu["expert"], jeu["projet"], date(2026, 10, 1),
            Unite.HEURE, Decimal("2"), TypeActivite.FEDERAL,
        )
        assert erreurs and "clôturé" in erreurs[0]

    # Les prestations déjà enregistrées restent facturables (B16).
    with db.get_session() as session:
        from core.invoice_service import entrees_facturables

        assert entrees_facturables(session, jeu["expert"]) == []


def test_demande_d_extras_valide_ses_entrees(db, jeu):
    with db.get_session() as session:
        _, erreurs = brouillon_demande_extras(
            session, jeu["deputy"], jeu["expert"], jeu["projet"], Decimal("0"), "x"
        )
        assert erreurs
        _, erreurs = brouillon_demande_extras(
            session, jeu["deputy"], jeu["expert"], jeu["projet"], Decimal("5"), "  "
        )
        assert erreurs
        _, erreurs = brouillon_demande_extras(
            session, jeu["deputy"], 9999, jeu["projet"], Decimal("5"), "x"
        )
        assert erreurs == ["Expert inconnu."]


def test_export_de_la_vue(db, jeu, entrees):
    with db.get_session() as session:
        lignes = tableau_supervision(session)
        flux = exporter_vue_xlsx(lignes)
    ws = openpyxl.load_workbook(flux).active
    assert ws.title == "Supervision"
    assert [c.value for c in ws[1]] == [
        "Task Order", "Statut projet", "JH initiaux", "JH accordés",
        "JH autorisés", "Heures autorisées", "Heures imputées",
        "Heures restantes", "JH restants", "%", "Situation",
    ]
    assert ws.max_row == len(lignes) + 1


def test_supervision_sur_une_periode(db, jeu, entrees):
    """Borner la période restreint la consommation observée, pas le volume."""
    with db.get_session() as session:
        complete = next(
            l for l in tableau_supervision(session) if l.project_id == jeu["projet"]
        )
        bornee = next(
            l for l in tableau_supervision(
                session, debut=date(2026, 10, 2), fin=date(2026, 10, 31)
            )
            if l.project_id == jeu["projet"]
        )
    # Fixture : 7,5 h le 01/10, 16 h le 02/10, 7,5 h le 03/10.
    assert complete.heures_consommees == Decimal("31")
    assert bornee.heures_consommees == Decimal("23.5")
    assert bornee.heures_autorisees == complete.heures_autorisees
