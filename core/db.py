"""M6 — Connexion, sessions et bootstrap de la base MySQL.

La configuration vient exclusivement de `st.secrets` en exécution Streamlit :

    [mysql]
    host = "..."
    port = 3306
    user = "suivi_app"
    password = "..."
    database = "suivi_tangerine"
    ssl_mode = "verify-ca"          # optionnel, voir ci-dessous
    ca_cert = \"\"\"-----BEGIN CERTIFICATE-----
    ...
    -----END CERTIFICATE-----\"\"\"

    [bootstrap_admin]
    nom = "Admin"
    email = "admin@example.org"
    password = "..."

`ssl_mode` suit la terminologie MySQL et décide de ce qui est vérifié :

* `disabled`        — TCP en clair. Acceptable **uniquement** quand la base
                      n'est joignable que par un réseau privé (conteneurs sur
                      le même réseau Docker, ou tunnel).
* `require`         — chiffré, mais le certificat serveur n'est pas vérifié :
                      protège de l'écoute passive, pas d'un intercepteur.
* `verify-ca`       — chaîne du certificat vérifiée, nom d'hôte non vérifié.
                      C'est le mode des certificats auto-signés que MySQL
                      génère lui-même, dont le CN ne porte aucun nom de domaine.
* `verify-identity` — chaîne **et** nom d'hôte vérifiés. Le mode le plus strict ;
                      exige un certificat émis pour le nom d'hôte utilisé.

Par défaut : `verify-identity` si `ca_cert` est fourni, `disabled` sinon — ce
qui reproduit exactement le comportement antérieur.

Sans `ca_cert`, les modes `verify-*` s'appuient sur le magasin de certificats
du système.

Aucun secret n'est écrit en dur. Pour les tests et l'outillage hors Streamlit,
`APP_DATABASE_URL` permet de pointer une base locale (SQLite ou MySQL).
"""
from __future__ import annotations

import atexit
import os
import ssl
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker

from core.enums import HEURES_PAR_JOUR, Role
from core.models import Base, Config, User
from core.security import hash_password

_engine: Engine | None = None
_SessionFactory: sessionmaker[Session] | None = None
_ca_tmpfile: str | None = None


# --------------------------------------------------------------------------- #
# Secrets
# --------------------------------------------------------------------------- #
def _secrets() -> Any:
    """`st.secrets` si Streamlit est disponible et configuré, sinon None."""
    try:
        import streamlit as st
    except ModuleNotFoundError:  # pragma: no cover - Streamlit est une dépendance
        return None
    try:
        # Accès défensif : lève si aucun fichier secrets.toml n'existe.
        _ = st.secrets  # noqa: B018
        return st.secrets
    except Exception:
        return None


def _ecrire_ca(ca_cert: str) -> str:
    """Matérialise le certificat CA dans un fichier temporaire.

    PyMySQL attend un chemin, pas un contenu. Le fichier est créé avec les
    droits restreints du répertoire temporaire et supprimé à la sortie.
    """
    global _ca_tmpfile
    if _ca_tmpfile and Path(_ca_tmpfile).exists():
        return _ca_tmpfile
    fd, chemin = tempfile.mkstemp(prefix="mysql-ca-", suffix=".pem")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(ca_cert.strip() + "\n")
    os.chmod(chemin, 0o600)
    _ca_tmpfile = chemin
    atexit.register(lambda: Path(chemin).unlink(missing_ok=True))
    return chemin


MODES_SSL = ("disabled", "require", "verify-ca", "verify-identity")


def _bundle_ca_systeme() -> str:
    """Chemin du magasin de certificats du système.

    Utilisé par les modes `verify-*` quand aucun `ca_cert` n'est fourni, par
    exemple pour un certificat Let's Encrypt, dont l'autorité est déjà connue
    du système.
    """
    chemin = ssl.get_default_verify_paths().cafile
    if chemin and Path(chemin).exists():
        return chemin
    try:
        import certifi

        return certifi.where()
    except ModuleNotFoundError:
        pass
    raise RuntimeError(
        "Aucun magasin de certificats système trouvé : renseignez `ca_cert` "
        "dans la section [mysql], ou installez `certifi`."
    )


def construire_ssl_args(ssl_mode: str, ca_cert: str | None) -> dict:
    """`connect_args` PyMySQL correspondant à un mode SSL.

    PyMySQL ne vérifie le nom d'hôte que si un fichier CA est passé — et le
    vérifie alors par défaut. C'est pourquoi `verify-ca` doit désactiver
    explicitement `check_hostname`, et pourquoi les modes `verify-*` sans
    `ca_cert` pointent le magasin du système plutôt que de ne rien passer.
    """
    mode = (ssl_mode or "").strip().lower()
    if mode not in MODES_SSL:
        raise RuntimeError(
            f"ssl_mode inconnu : {ssl_mode!r}. Valeurs admises : "
            + ", ".join(MODES_SSL)
        )
    if mode == "disabled":
        return {}
    if mode == "require":
        # Sans fichier CA, PyMySQL chiffre sans rien vérifier.
        return {"ssl": {}}
    ca = _ecrire_ca(ca_cert) if ca_cert else _bundle_ca_systeme()
    return {
        "ssl": {
            "ca": ca,
            "check_hostname": mode == "verify-identity",
        }
    }


def _url_et_connect_args() -> tuple[str, dict]:
    """Construit l'URL SQLAlchemy et les `connect_args` SSL."""
    url_env = os.environ.get("APP_DATABASE_URL")
    if url_env:
        return url_env, {}

    secrets = _secrets()
    section = None
    if secrets is not None:
        try:
            section = secrets["mysql"]
        except Exception:
            section = None
    if section is None:
        raise RuntimeError(
            "Configuration base absente : renseignez [mysql] dans "
            ".streamlit/secrets.toml (voir .streamlit/secrets.toml.example) "
            "ou la variable d'environnement APP_DATABASE_URL."
        )

    ca_cert = section.get("ca_cert")
    if ca_cert is not None and not str(ca_cert).strip():
        # Un ca_cert laissé vide dans le fichier ne doit pas valoir « fourni ».
        ca_cert = None
    # Par défaut : le comportement antérieur — vérification complète quand un
    # certificat est fourni, pas de TLS quand il n'y en a pas.
    ssl_mode = section.get("ssl_mode") or ("verify-identity" if ca_cert else "disabled")

    # URL.create échappe les caractères réservés : un mot de passe fort
    # contenant @ : / ? # ne casse pas l'URL de connexion.
    url = URL.create(
        "mysql+pymysql",
        username=section["user"],
        password=section["password"],
        host=section["host"],
        port=int(section.get("port") or 3306),
        database=section["database"],
        query={"charset": "utf8mb4"},
    ).render_as_string(hide_password=False)

    return url, construire_ssl_args(ssl_mode, ca_cert)


# --------------------------------------------------------------------------- #
# Engine / sessions
# --------------------------------------------------------------------------- #
def configure_engine(url: str, connect_args: dict | None = None) -> Engine:
    """Force l'engine (tests, scripts). Remplace l'engine courant."""
    global _engine, _SessionFactory
    kwargs: dict = {"pool_pre_ping": True, "future": True}
    if url.startswith("sqlite"):
        # Même connexion partagée pour une base mémoire pilotée par les tests.
        kwargs.pop("pool_pre_ping")
    _engine = create_engine(url, connect_args=connect_args or {}, **kwargs)
    _SessionFactory = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def get_engine() -> Engine:
    """Engine global, créé à la demande."""
    global _engine
    if _engine is None:
        url, connect_args = _url_et_connect_args()
        configure_engine(url, connect_args)
    assert _engine is not None
    return _engine


def reset_engine() -> None:
    """Oublie l'engine courant (tests)."""
    global _engine, _SessionFactory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionFactory = None


@contextmanager
def get_session() -> Iterator[Session]:
    """Session transactionnelle : commit en sortie normale, rollback sinon."""
    get_engine()
    assert _SessionFactory is not None
    session = _SessionFactory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def health_check() -> bool:
    """`True` si la base répond."""
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# Bootstrap
# --------------------------------------------------------------------------- #
def bootstrap() -> dict:
    """Crée les tables manquantes puis sème `config` et l'admin initial.

    Idempotent : deux appels successifs ne produisent aucun doublon et ne
    réécrivent aucune valeur existante.
    """
    engine = get_engine()
    Base.metadata.create_all(engine)

    rapport = {"config_creee": False, "admin_cree": False, "admin_email": None}
    with get_session() as session:
        if session.get(Config, 1) is None:
            session.add(Config(id=1))
            rapport["config_creee"] = True

        premier_user = session.scalars(select(User.id).limit(1)).first()
        if premier_user is None:
            graine = _graine_admin()
            if graine is not None:
                nom, email, mot_de_passe = graine
                session.add(
                    User(
                        nom=nom,
                        email=email,
                        hash_mdp=hash_password(mot_de_passe),
                        role=Role.ADMIN,
                        actif=True,
                        must_change_pwd=True,
                    )
                )
                rapport["admin_cree"] = True
                rapport["admin_email"] = email
    return rapport


def _graine_admin() -> tuple[str, str, str] | None:
    """Lit `st.secrets["bootstrap_admin"]`, sinon les variables d'environnement."""
    secrets = _secrets()
    section = None
    if secrets is not None:
        try:
            section = secrets["bootstrap_admin"]
        except Exception:
            section = None
    if section is not None:
        return (
            section.get("nom", "Administrateur"),
            section["email"],
            section["password"],
        )
    email = os.environ.get("BOOTSTRAP_ADMIN_EMAIL")
    mot_de_passe = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD")
    if email and mot_de_passe:
        return os.environ.get("BOOTSTRAP_ADMIN_NOM", "Administrateur"), email, mot_de_passe
    return None


def get_config(session: Session) -> Config:
    """Ligne de configuration unique, créée au besoin."""
    config = session.get(Config, 1)
    if config is None:
        config = Config(id=1)
        session.add(config)
        session.flush()
    return config


def heures_par_jour(session: Session) -> Decimal:
    """Facteur de conversion JH <-> heures : la constante metier, 8.

    `config.heures_par_jour` subsiste en base pour que les entrees
    historiques restent interpretables via leur propre snapshot, mais ce
    facteur n est plus reglable : 1 jour-homme = 8 heures (G-01/G-07).
    """
    return HEURES_PAR_JOUR
