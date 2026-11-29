# Image de l'app Timesheet & Facturation.
#
# Construite par deploy/stack/compose.yaml, avec le dépôt entier pour contexte
# (app/ depuis la racine de la plateforme).
#
# Base Ubuntu 24.04 et non python:3.x-slim : elle fournit LibreOffice 24.2,
# la version exacte avec laquelle le rendu PDF des deux modèles a été vérifié
# (recalcul du SUBTOTAL du timesheet, des références structurées de la facture
# et des trois correctifs de formules). La fidélité du PDF étant une exigence
# du projet, la version de LibreOffice compte davantage que celle de Python :
# le code tourne indifféremment sous 3.12 et 3.13.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    HOME=/home/app

# libreoffice-calc suffit à la conversion xlsx -> pdf, et --no-install-recommends
# écarte la JRE : vérifié en neutralisant `java`, la conversion aboutit et
# recalcule toutes les formules. Cela épargne environ 200 Mo d'image.
# Les polices des modèles (Neue Haas Grotesk, Malgun Gothic) n'existent pas
# sous Linux ; liberation et dejavu fournissent les substituts métriquement
# proches qui ont servi aux vérifications de rendu.
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 \
        python3-venv \
        libreoffice-calc \
        fonts-liberation \
        fonts-dejavu-core \
        tzdata \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv "${VIRTUAL_ENV}"

WORKDIR /app

# Les dépendances d'abord : le cache de cette couche survit aux changements de code.
COPY requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

COPY app.py pytest.ini ./
COPY core/ ./core/
COPY ui/ ./ui/
COPY templates/ ./templates/
COPY .streamlit/config.toml ./.streamlit/config.toml

# Utilisateur non privilégié. LibreOffice écrit son profil dans le répertoire
# temporaire fourni par core/pdf.py, mais exige un HOME accessible en écriture.
RUN useradd --create-home --home-dir /home/app --shell /usr/sbin/nologin app \
    && chown -R app:app /app /home/app
USER app

EXPOSE 8501

# /_stcore/health est le point de santé de Streamlit.
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4).status == 200 else 1)"

# CORS et la protection XSRF restent aux valeurs par défaut : l'app est servie
# sur un seul domaine, l'origine du navigateur correspond donc à l'hôte, et les
# désactiver n'apporterait rien d'autre qu'un affaiblissement.
CMD ["streamlit", "run", "app.py", \
     "--server.port=8501", \
     "--server.address=0.0.0.0", \
     "--server.headless=true", \
     "--browser.gatherUsageStats=false"]
