"""M8 — Supervision : consommation, seuils, alertes et demandes d'extras.

Lecture seule sur les données d'autrui : rien ici ne modifie une entrée ou une
facture. Les seules écritures sont la table `alerts` et le journal d'audit.

Le calcul de consommation est celui de la règle d'intégrité n°5 (option C), de
sorte que supervision, dashboard et contrôle d'intégrité donnent le même
chiffre.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.audit import journaliser
from core.db import get_config
from core.enums import NiveauAlerte, StatutAlerte
from core.enums import HEURES_PAR_JOUR
from core.integrity import consommation_projet, expr_heures
from core.models import Alert, Entry, Project, User

CENT = Decimal("0.01")

STATUT_OK = "OK"
STATUT_ALERTE = "Alerte"
STATUT_CRITIQUE = "Critique"
STATUT_EPUISE = "Épuisé"

# Ordre de criticité, du plus grave au plus bénin.
ORDRE_CRITICITE = {STATUT_EPUISE: 0, STATUT_CRITIQUE: 1, STATUT_ALERTE: 2, STATUT_OK: 3}

NIVEAU_PAR_STATUT = {
    STATUT_EPUISE: NiveauAlerte.EPUISE,
    STATUT_CRITIQUE: NiveauAlerte.CRITIQUE,
    STATUT_ALERTE: NiveauAlerte.ALERTE,
}


@dataclass
class LigneSupervision:
    """Une ligne du tableau de supervision : un Task Order.

    Le volume contractuel étant global au projet (G-03), la ligne porte sur
    le projet et non sur un couple expert/projet. Le détail par expert
    reste disponible par `consommation_par_expert()`.

    Tout est tenu en heures ; les JH sont dérivés à l'affichage.
    """

    project_id: int
    projet: str
    statut_projet: str
    jh_initiaux: Decimal
    jh_supplementaires: Decimal
    heures_autorisees: Decimal
    heures_consommees: Decimal
    heures_restantes: Decimal
    jh_autorises: Decimal
    jh_consommes: Decimal
    jh_restants: Decimal
    pct: Decimal
    statut: str
    nb_entrees: int = 0

    @property
    def en_alerte(self) -> bool:
        return self.statut != STATUT_OK

def statut_couple(
    pct: Decimal, jours_restants: Decimal, seuil_alerte: int, seuil_critique: int
) -> str:
    """Statut d'un couple selon les seuils de la configuration.

    L'épuisement prime : un couple sans jour restant est épuisé, quel que soit
    son pourcentage (un projet sans allocation l'est d'emblée dès la première
    saisie).
    """
    if jours_restants <= 0:
        return STATUT_EPUISE
    if pct >= Decimal(seuil_critique):
        return STATUT_CRITIQUE
    if pct >= Decimal(seuil_alerte):
        return STATUT_ALERTE
    return STATUT_OK


def tableau_supervision(
    session: Session,
    user_id: int | None = None,
    project_id: int | None = None,
    debut: date | None = None,
    fin: date | None = None,
) -> list[LigneSupervision]:
    """Tableau de supervision par Task Order, trié par criticité.

    `user_id` restreint la liste aux projets où l'expert a des entrées ; il
    ne restreint pas la consommation, qui est contractuelle et globale.
    """
    config = get_config(session)
    seuil_alerte = int(config.seuil_alerte_pct)
    seuil_critique = int(config.seuil_critique_pct)

    projets_vus: set[int] | None = None
    if user_id is not None:
        projets_vus = {
            pid
            for (pid,) in session.execute(
                select(Entry.project_id).where(Entry.user_id == user_id).distinct()
            )
        }

    bornee = debut is not None or fin is not None
    heures_periode: dict[int, Decimal] = {}
    if bornee:
        heures_periode = _heures_imputees_sur_periode(session, debut, fin)

    lignes: list[LigneSupervision] = []
    for c in consommation_projet(session, project_id):
        if projets_vus is not None and c.project_id not in projets_vus:
            continue
        # Borner la période restreint la CONSOMMATION observée, pas le
        # volume autorisé : un contrat n'est pas daté au mois.
        consommees = (
            heures_periode.get(c.project_id, Decimal("0")) if bornee else c.heures_consommees
        )
        restantes = c.heures_autorisees - consommees
        pct = (
            (consommees / c.heures_autorisees * 100).quantize(CENT)
            if c.heures_autorisees > 0
            else (Decimal("100") if consommees > 0 else Decimal("0"))
        )
        lignes.append(
            LigneSupervision(
                project_id=c.project_id,
                projet=c.project_nom,
                statut_projet=c.statut,
                jh_initiaux=c.jh_initiaux,
                jh_supplementaires=c.jh_supplementaires,
                heures_autorisees=c.heures_autorisees,
                heures_consommees=consommees,
                heures_restantes=restantes,
                jh_autorises=c.jh_autorises,
                jh_consommes=(consommees / HEURES_PAR_JOUR).quantize(CENT),
                jh_restants=(restantes / HEURES_PAR_JOUR).quantize(CENT),
                pct=pct,
                statut=statut_couple(pct, restantes, seuil_alerte, seuil_critique),
                nb_entrees=c.nb_entrees,
            )
        )
    return sorted(lignes, key=lambda l: (ORDRE_CRITICITE[l.statut], -l.pct, l.projet))


def _heures_imputees_sur_periode(
    session: Session, debut: date | None, fin: date | None
) -> dict[int, Decimal]:
    """Heures imputées par projet sur une période bornée."""
    requete = select(Entry.project_id, func.coalesce(func.sum(expr_heures(True)), 0)).group_by(
        Entry.project_id
    )
    if debut is not None:
        requete = requete.where(Entry.date_entry >= debut)
    if fin is not None:
        requete = requete.where(Entry.date_entry <= fin)
    return {pid: Decimal(str(h or 0)) for pid, h in session.execute(requete)}

def bandeau_alertes(session: Session) -> list[LigneSupervision]:
    """Couples en Alerte, Critique ou Épuisé, les plus graves d'abord."""
    return [ligne for ligne in tableau_supervision(session) if ligne.en_alerte]


# --------------------------------------------------------------------------- #
# Projection d'épuisement
# --------------------------------------------------------------------------- #
def date_projetee_epuisement(
    session: Session, project_id: int, fenetre_jours: int = 30
) -> date | None:
    """Extrapolation de la date d'épuisement, sur le rythme récent.

    Renvoie `None` sans rythme exploitable, sans volume défini, ou si le
    volume est déjà épuisé.
    """
    conso = consommation_projet(session, project_id)
    if not conso:
        return None
    c = conso[0]
    if c.heures_autorisees <= 0 or c.heures_restantes <= 0:
        return None

    aujourdhui = date.today()
    depuis = aujourdhui - timedelta(days=fenetre_jours)
    recentes = session.scalar(
        select(func.coalesce(func.sum(expr_heures(True)), 0)).where(
            Entry.project_id == project_id, Entry.date_entry >= depuis
        )
    )
    heures_recentes = Decimal(str(recentes or 0))
    if heures_recentes <= 0:
        return None

    rythme = heures_recentes / Decimal(fenetre_jours)
    jours_avant = int((c.heures_restantes / rythme).to_integral_value())
    if jours_avant > 1825:
        return None
    return aujourdhui + timedelta(days=jours_avant)

# --------------------------------------------------------------------------- #
# Alertes
# --------------------------------------------------------------------------- #
def generer_alertes(session: Session, auteur_id: int | None) -> list[Alert]:
    """Enregistre une alerte par Task Order ayant franchi un seuil.

    Idempotent par projet et par niveau : une alerte ouverte de même niveau
    n'est pas redoublée, pour ne pas réinonder la table à chaque ouverture
    de l'écran. `user_id` reste nul : l'alerte porte sur le contrat.
    """
    nouvelles: list[Alert] = []
    ouvertes = {
        (a.project_id, NiveauAlerte(a.niveau))
        for a in session.scalars(select(Alert).where(Alert.statut == StatutAlerte.OUVERTE))
    }
    for ligne in bandeau_alertes(session):
        niveau = NIVEAU_PAR_STATUT[ligne.statut]
        if (ligne.project_id, niveau) in ouvertes:
            continue
        alerte = Alert(
            project_id=ligne.project_id,
            user_id=None,
            niveau=niveau,
            pct=ligne.pct,
            jours_restants=ligne.jh_restants,
            message=(
                f"{ligne.projet} : {ligne.heures_consommees} h imputées sur "
                f"{ligne.heures_autorisees} h autorisées ({ligne.pct} %), "
                f"{ligne.heures_restantes} h restantes "
                f"({ligne.jh_restants} JH) — {ligne.statut}."
            ),
            statut=StatutAlerte.OUVERTE,
        )
        session.add(alerte)
        nouvelles.append(alerte)
    if nouvelles:
        session.flush()
        journaliser(
            session, auteur_id, "alerts_generate", "alerts", None, {"nb": len(nouvelles)}
        )
    return nouvelles

def marquer_alerte_traitee(
    session: Session, auteur_id: int | None, alert_id: int
) -> list[str]:
    alerte = session.get(Alert, alert_id)
    if alerte is None:
        return ["Alerte inconnue."]
    alerte.statut = StatutAlerte.TRAITEE
    session.flush()
    journaliser(session, auteur_id, "alert_handled", "alerts", alert_id)
    return []


def lister_alertes(
    session: Session, statut: StatutAlerte | str | None = StatutAlerte.OUVERTE
) -> list[Alert]:
    requete = select(Alert).order_by(Alert.created_at.desc(), Alert.id.desc())
    if statut is not None:
        requete = requete.where(Alert.statut == StatutAlerte(statut))
    return list(session.scalars(requete))


def depassement_a_signaler(session: Session, user_id: int, project_id: int) -> str | None:
    """Message à afficher à la saisie quand le solde contractuel est tendu.

    Purement informatif : le refus, lui, est posé par
    `entries_service.valider_entree()`, c'est-à-dire côté service (G-07).
    """
    conso = consommation_projet(session, project_id)
    if not conso:
        return None
    c = conso[0]
    if c.heures_autorisees <= 0:
        return (
            f"Aucun volume contractuel défini sur {c.project_nom} : toute "
            "saisie imputable sera refusée tant que les JH du Task Order ne "
            "sont pas renseignés."
        )
    if c.heures_restantes <= 0:
        return (
            f"Volume contractuel épuisé sur {c.project_nom} : "
            f"{c.heures_consommees} h imputées sur {c.heures_autorisees} h. "
            "Toute nouvelle saisie imputable sera refusée — faire accorder "
            "des JH supplémentaires, ou marquer la tâche non imputable."
        )
    config = get_config(session)
    if c.pct >= Decimal(int(config.seuil_alerte_pct)):
        return (
            f"{c.project_nom} : {c.pct} % du volume contractuel consommé, "
            f"{c.heures_restantes} h ({c.jh_restants} JH) restantes."
        )
    return None

# --------------------------------------------------------------------------- #
# 8.4 Demande d'extras — brouillon uniquement, aucun envoi
# --------------------------------------------------------------------------- #
def brouillon_demande_extras(
    session: Session,
    auteur_id: int | None,
    user_id: int,
    project_id: int,
    jours_demandes: Decimal | float | str,
    justification: str,
) -> tuple[str, list[str]]:
    """Rédige le texte d'une demande de JH supplémentaires. Rien n'est envoyé.

    Et rien n'est accordé : seul `config_service.accorder_jh_supplementaires()`
    augmente le volume autorisé (G-02). Une demande reste une demande.
    """
    expert = session.get(User, user_id)
    projet = session.get(Project, project_id)
    if expert is None:
        return "", ["Expert inconnu."]
    if projet is None:
        return "", ["Projet inconnu."]
    try:
        jours = Decimal(str(jours_demandes))
    except Exception:
        return "", ["Le nombre de jours demandés doit être numérique."]
    if jours <= 0:
        return "", ["Le nombre de jours demandés doit être strictement positif."]
    if not str(justification or "").strip():
        return "", ["La justification est obligatoire."]

    conso = consommation_projet(session, project_id)
    c = conso[0] if conso else None
    projection = date_projetee_epuisement(session, project_id)

    numero = f" (n° {projet.numero})" if projet.numero else ""
    lignes = [
        f"Objet : demande de JH supplémentaires — {projet.nom} ({expert.nom})",
        "",
        f"Task Order      : {projet.nom}{numero}",
        f"Demandeur       : {expert.nom}",
    ]
    if c is not None:
        lignes += [
            f"JH initiaux     : {c.jh_initiaux}",
            f"JH accordés     : {c.jh_supplementaires}",
            f"Total autorisé  : {c.jh_autorises} JH = {c.heures_autorisees} h",
            f"Heures imputées : {c.heures_consommees} h ({c.pct} %)",
            f"Heures restantes: {c.heures_restantes} h ({c.jh_restants} JH)",
        ]
    lignes += [
        (
            f"Épuisement proj.: {projection.isoformat()}"
            if projection
            else "Épuisement proj.: non estimable sur le rythme récent"
        ),
        "",
        f"JH supplémentaires demandés : {jours}",
        "",
        "Justification :",
        justification.strip(),
        "",
        "Demande à relire et à transmettre manuellement — ce brouillon n'a pas",
        "été envoyé, et n'accorde aucun JH. L'octroi se fait dans Configuration.",
    ]
    journaliser(
        session, auteur_id, "extras_request_draft", "projects", project_id,
        {"user_id": user_id, "jours_demandes": jours},
    )
    return "\n".join(lignes) + "\n", []

def exporter_vue_xlsx(lignes: list[LigneSupervision]) -> BytesIO:
    """Export de la vue de supervision. Classeur simple, sans modèle imposé."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    workbook = Workbook()
    ws = workbook.active
    ws.title = "Supervision"
    ws.append([
        "Task Order", "Statut projet", "JH initiaux", "JH accordés",
        "JH autorisés", "Heures autorisées", "Heures imputées",
        "Heures restantes", "JH restants", "%", "Situation",
    ])
    for cellule in ws[1]:
        cellule.font = Font(bold=True)
    for ligne in lignes:
        ws.append([
            ligne.projet,
            ligne.statut_projet,
            float(ligne.jh_initiaux),
            float(ligne.jh_supplementaires),
            float(ligne.jh_autorises),
            float(ligne.heures_autorisees),
            float(ligne.heures_consommees),
            float(ligne.heures_restantes),
            float(ligne.jh_restants),
            float(ligne.pct),
            ligne.statut,
        ])
    for index, largeur in enumerate([30, 14, 12, 12, 13, 17, 15, 16, 12, 8, 12], start=1):
        ws.column_dimensions[ws.cell(row=1, column=index).column_letter].width = largeur
    ws.freeze_panes = "A2"

    flux = BytesIO()
    workbook.save(flux)
    flux.seek(0)
    return flux
