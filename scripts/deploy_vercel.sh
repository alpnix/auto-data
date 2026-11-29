#!/usr/bin/env bash
# Deploy the hosted bring-your-own-key demo to Vercel (production).
#
#   scripts/deploy_vercel.sh            # project "auto-data-c2i" -> auto-data-c2i.vercel.app
#   VERCEL_PROJECT=my-copy scripts/deploy_vercel.sh
#   VERCEL_SCOPE=<team> scripts/deploy_vercel.sh   # first deploy, if your account has several teams
#   STAGE_ONLY=1 scripts/deploy_vercel.sh            # build the deploy copy, print its path, don't deploy
#
# Vercel only reads requirements.txt, and the repo's one pulls in boto3 and openpyxl for local
# runs. So this builds a clean copy in a temp dir with an allow-list of files (never .env or
# results/), swaps in deploy/requirements-vercel.txt, serves static/ from public/, and deploys
# that. No server-side API keys are set: visitors bring their own.
# Needs the Vercel CLI, logged in (`vercel login`).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROJECT="${VERCEL_PROJECT:-auto-data-c2i}"
SCOPE=(); [ -n "${VERCEL_SCOPE:-}" ] && SCOPE=(--scope "$VERCEL_SCOPE")
STAGE="$(mktemp -d)"
[ -n "${STAGE_ONLY:-}" ] || trap 'rm -rf "$STAGE"' EXIT

copy() { rsync -a --exclude '__pycache__' --exclude '*.pyc' --exclude '.DS_Store' "$ROOT/$1" "$STAGE/$(dirname "$1")/"; }
mkdir -p "$STAGE/agents/audit" "$STAGE/data/faculty" "$STAGE/data/college_audit" "$STAGE/public"
copy app.py
copy agents/__init__.py
copy agents/harness                  # the data agent + job loader
copy agents/setup                    # "own job": the setup agent
copy agents/audit/__init__.py        # the college audit's checks (not the workbook reader: no openpyxl)
copy agents/audit/validate.py
copy core
copy jobs                            # built-in jobs
copy data/faculty/faculty_dataset_100.csv
copy data/college_audit/colleges.csv
copy data/college_audit/instructions.md
copy templates
copy static
cp -R "$STAGE/static" "$STAGE/public/static"   # served by Vercel's CDN
cp "$ROOT/deploy/requirements-vercel.txt" "$STAGE/requirements.txt"
cp "$ROOT/deploy/vercel.json" "$STAGE/vercel.json"
echo "3.12" > "$STAGE/.python-version"

if [ -n "${STAGE_ONLY:-}" ]; then
  echo "$STAGE"
  exit 0
fi

# Reuse the local project link (.vercel/ is gitignored) or create it on first deploy.
if [ -f "$ROOT/.vercel/project.json" ]; then
  cp -R "$ROOT/.vercel" "$STAGE/.vercel"
else
  (cd "$STAGE" && vercel link --yes --project "$PROJECT" ${SCOPE[@]+"${SCOPE[@]}"})
  cp -R "$STAGE/.vercel" "$ROOT/.vercel"
fi

echo "Staged files:"; (cd "$STAGE" && find . -type f -not -path './.vercel/*' | sort | sed 's/^/  /')
(cd "$STAGE" && vercel deploy --prod --yes)
