#!/bin/bash
# ============================================================
# publish.sh — ONOFRE Viewer (v2, escala Europa)
# Executa el notebook ONOFRE, genera els frames pel visor web,
# neteja els runs antics (nomès es fa servir "latest"), i publica
# els canvis al repo (que GitHub Pages serveix).
#
# Accepta un paràmetre opcional amb l'hora del run (0 o 12):
#   ./publish.sh        -> run de les 00Z (per defecte)
#   ./publish.sh 12     -> run de les 12Z
#
# Les rutes de dades es llegeixen d'onofre.env (fora del git).
# Sense onofre.env, el notebook fa servir les rutes d'abans de la migració.
# ============================================================
set -euo pipefail

RUN_HOUR="${1:-0}"
export ONOFRE_RUN_HOUR="$RUN_HOUR"

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
NOTEBOOK="$REPO_DIR/notebooks/GRAF_2026_amb_export.ipynb"
VENV_DIR="/home/pguarque/graf_env"
LOG_DIR="$REPO_DIR/logs"
LOG_FILE="$LOG_DIR/publish_$(date -u +'%Y%m%d_%H%M')_${RUN_HOUR}Z.log"

if [ -f "$REPO_DIR/onofre.env" ]; then
  set -a; source "$REPO_DIR/onofre.env"; set +a
fi
export ONOFRE_REPO="$REPO_DIR"

mkdir -p "$LOG_DIR"
exec > >(tee -a "$LOG_FILE") 2>&1

echo "════════════════════════════════════════════════════"
echo "  Run iniciat: $(date -u +'%Y-%m-%d %H:%M:%SZ')  (run ICON-EU: ${RUN_HOUR}Z)"
echo "  Repo: $REPO_DIR"
echo "════════════════════════════════════════════════════"

cd "$REPO_DIR"
git pull --ff-only

# ── 1. Executa el notebook (genera els frames dins docs/data/) ──────────────
source "$VENV_DIR/bin/activate"

jupyter nbconvert \
    --to notebook --execute \
    --ExecutePreprocessor.timeout=7200 \
    --output "/tmp/GRAF_2026_executed_${RUN_HOUR}Z.ipynb" \
    "$NOTEBOOK"

echo "✓ Notebook executat correctament (run ${RUN_HOUR}Z)."

# ── 2. Neteja runs antics — el visor nomès llegeix "latest/", la resta és
#       brossa acumulada. Sense això, el repo creix sense control (~100+MB
#       per dia a escala Europa). ────────────────────────────────────────────
BEFORE_SIZE=$(du -sh "$REPO_DIR/docs/data" 2>/dev/null | cut -f1)
#       docs/data/models/ (AROME, WRF) l'escriu actualitza_dev.sh: no s'hi toca
#       (docs/data és un muntatge d'outputs/onofre, són la mateixa carpeta).
find "$REPO_DIR/docs/data" -mindepth 2 -maxdepth 2 -type d ! -name 'latest_00' ! -name 'latest_12' ! -path "$REPO_DIR/docs/data/models/*" -exec rm -rf {} +
AFTER_SIZE=$(du -sh "$REPO_DIR/docs/data" 2>/dev/null | cut -f1)
echo "✓ Runs antics netejats. Mida docs/data: $BEFORE_SIZE → $AFTER_SIZE"

# ── 2b. Retenció: a l'estat de l'ONOFRE només els últims 7 dies (com l'ICON-EU)
find "${ONOFRE_ESTAT:-/home/pguarque/prova_ICON_simu}" -maxdepth 1 -type f \
     \( -name "onofre_fm_*.nc" -o -name "ONOFRE_rothermel_*.nc" \) -mtime +7 -delete
echo "✓ Retenció de 7 dies aplicada a ${ONOFRE_ESTAT:-/home/pguarque/prova_ICON_simu}"

# ── 2c. Còpia a outputs/ (la nova plataforma llegeix d'allà). Transitori:
#       mentre convisquin GitHub Pages i la plataforma, les dades van als dos llocs.
#       outputs/onofre/models/ (AROME, WRF) l'escriu actualitza_dev.sh: no s'hi toca.
ONOFRE_WEB_OUT="${ONOFRE_WEB_OUT:-/home/labfire/visors/outputs/onofre}"
if [ -n "$(ls -A "$REPO_DIR/docs/data" 2>/dev/null)" ]; then
    rsync -rlt --omit-dir-times --delete --exclude "/models/" "$REPO_DIR/docs/data/" "$ONOFRE_WEB_OUT/" || echo "⚠ La còpia a $ONOFRE_WEB_OUT ha fallat" >&2
    echo "✓ Dades copiades a $ONOFRE_WEB_OUT"
else
    echo "⚠ docs/data buida: no es copia res a $ONOFRE_WEB_OUT" >&2
fi

# ── 3. Publica al repo ───────────────────────────────────────────────────────
cd "$REPO_DIR"
git add docs/data
if git diff --cached --quiet; then
    echo "Sense canvis, no cal fer commit."
else
    git commit -m "Actualització automàtica ${RUN_HOUR}Z $(date -u +'%Y-%m-%d %H:%MZ')"
    git push
    echo "✓ Publicat a GitHub Pages."
fi

echo "════════════════════════════════════════════════════"
echo "  Run acabat: $(date -u +'%Y-%m-%d %H:%M:%SZ')"
echo "════════════════════════════════════════════════════"
