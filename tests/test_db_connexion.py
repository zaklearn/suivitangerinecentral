"""Construction de l'URL de connexion et des options SSL (M6).

Ces tests ne joignent aucune base : ils vérifient la traduction des secrets
en URL SQLAlchemy et en `connect_args` PyMySQL.
"""
from __future__ import annotations

import ssl
from pathlib import Path

import pytest

from core import db as module_db

SECRETS_BASE = {
    "host": "mysql.hbnfactory.cloud",
    "port": 3306,
    "user": "suivi_app",
    "password": "motdepasse-simple",
    "database": "suivi_tangerine",
}

PEM = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"


@pytest.fixture()
def secrets(monkeypatch):
    """Remplace st.secrets et neutralise APP_DATABASE_URL, prioritaire."""
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)

    def poser(_retirer: tuple[str, ...] = (), **surcharges):
        valeurs = {**SECRETS_BASE, **surcharges}
        for cle in _retirer:
            valeurs.pop(cle, None)
        monkeypatch.setattr(module_db, "_secrets", lambda: {"mysql": valeurs})
        return valeurs

    return poser


# --------------------------------------------------------------------------- #
# Modes SSL
# --------------------------------------------------------------------------- #
def test_modes_admis():
    assert module_db.MODES_SSL == ("disabled", "require", "verify-ca", "verify-identity")


def test_disabled_ne_passe_aucune_option_tls():
    assert module_db.construire_ssl_args("disabled", None) == {}


def test_require_chiffre_sans_verifier():
    """Sans fichier CA, PyMySQL chiffre et ne vérifie rien."""
    assert module_db.construire_ssl_args("require", None) == {"ssl": {}}


def test_verify_ca_desactive_la_verification_du_nom_d_hote():
    """PyMySQL vérifie le nom d'hôte dès qu'un CA est passé : il faut l'éteindre.

    C'est ce qui permet d'utiliser le certificat auto-signé que MySQL génère
    lui-même, dont le CN ne porte aucun nom de domaine.
    """
    args = module_db.construire_ssl_args("verify-ca", PEM)
    assert args["ssl"]["check_hostname"] is False
    assert Path(args["ssl"]["ca"]).read_text().startswith("-----BEGIN CERTIFICATE-----")


def test_verify_identity_verifie_le_nom_d_hote():
    args = module_db.construire_ssl_args("verify-identity", PEM)
    assert args["ssl"]["check_hostname"] is True
    assert Path(args["ssl"]["ca"]).exists()


def test_verify_sans_ca_utilise_le_magasin_du_systeme():
    args = module_db.construire_ssl_args("verify-identity", None)
    assert args["ssl"]["ca"] == (
        ssl.get_default_verify_paths().cafile or args["ssl"]["ca"]
    )
    assert Path(args["ssl"]["ca"]).exists()


def test_mode_inconnu_refuse():
    with pytest.raises(RuntimeError, match="ssl_mode inconnu"):
        module_db.construire_ssl_args("verify_all", None)


# --------------------------------------------------------------------------- #
# Valeurs par défaut — compatibilité avec la configuration Aiven existante
# --------------------------------------------------------------------------- #
def test_defaut_sans_ca_cert_reste_en_clair(secrets):
    """Comportement antérieur : pas de certificat, pas de TLS."""
    secrets()
    _, connect_args = module_db._url_et_connect_args()
    assert connect_args == {}


def test_defaut_avec_ca_cert_verifie_tout(secrets):
    """Comportement antérieur : un certificat fourni valait vérification complète."""
    secrets(ca_cert=PEM)
    _, connect_args = module_db._url_et_connect_args()
    assert connect_args["ssl"]["check_hostname"] is True
    assert Path(connect_args["ssl"]["ca"]).exists()


def test_ca_cert_vide_compte_comme_absent(secrets):
    """Un ca_cert laissé vide dans le fichier ne doit pas activer la vérification."""
    secrets(ca_cert="\n   \n")
    _, connect_args = module_db._url_et_connect_args()
    assert connect_args == {}


def test_ssl_mode_explicite_prime(secrets):
    secrets(ca_cert=PEM, ssl_mode="verify-ca")
    _, connect_args = module_db._url_et_connect_args()
    assert connect_args["ssl"]["check_hostname"] is False

    secrets(ca_cert=PEM, ssl_mode="disabled")
    _, connect_args = module_db._url_et_connect_args()
    assert connect_args == {}


@pytest.mark.parametrize("mode", ["VERIFY-CA", " verify-ca ", "Verify-Ca"])
def test_ssl_mode_insensible_a_la_casse_et_aux_espaces(secrets, mode):
    secrets(ca_cert=PEM, ssl_mode=mode)
    _, connect_args = module_db._url_et_connect_args()
    assert connect_args["ssl"]["check_hostname"] is False


# --------------------------------------------------------------------------- #
# URL
# --------------------------------------------------------------------------- #
def test_url_de_base(secrets):
    secrets()
    url, _ = module_db._url_et_connect_args()
    assert url == (
        "mysql+pymysql://suivi_app:motdepasse-simple@"
        "mysql.hbnfactory.cloud:3306/suivi_tangerine?charset=utf8mb4"
    )


@pytest.mark.parametrize(
    "mot_de_passe",
    [
        "a@b:c/d",          # @ et / casseraient le découpage de l'URL
        "p#ss?word",        # # et ? ouvriraient fragment et query string
        "with spaces and %",
        "Cl3f!$&'()*+,;=",
    ],
)
def test_mot_de_passe_a_caracteres_reserves(secrets, mot_de_passe):
    """Un mot de passe fort ne doit pas casser l'URL de connexion."""
    secrets(password=mot_de_passe)
    url, _ = module_db._url_et_connect_args()

    from sqlalchemy.engine import make_url

    relu = make_url(url)
    assert relu.password == mot_de_passe
    assert relu.username == "suivi_app"
    assert relu.host == "mysql.hbnfactory.cloud"
    assert relu.database == "suivi_tangerine"


def test_port_absent_retombe_sur_3306(secrets):
    secrets(_retirer=("port",))
    url, _ = module_db._url_et_connect_args()
    assert ":3306/" in url


def test_port_vide_retombe_sur_3306(secrets):
    """Une clé laissée vide dans le fichier de secrets ne doit pas tout casser."""
    for vide in (None, ""):
        secrets(port=vide)
        url, _ = module_db._url_et_connect_args()
        assert ":3306/" in url


def test_app_database_url_reste_prioritaire(monkeypatch):
    """Les tests et l'outillage hors Streamlit continuent de court-circuiter."""
    monkeypatch.setenv("APP_DATABASE_URL", "sqlite:///tmp/x.db")
    monkeypatch.setattr(module_db, "_secrets", lambda: {"mysql": SECRETS_BASE})
    url, connect_args = module_db._url_et_connect_args()
    assert url == "sqlite:///tmp/x.db"
    assert connect_args == {}


def test_secrets_absents_message_explicite(monkeypatch):
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    monkeypatch.setattr(module_db, "_secrets", lambda: None)
    with pytest.raises(RuntimeError, match=r"\[mysql\]"):
        module_db._url_et_connect_args()
