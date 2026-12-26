#!/usr/bin/env bash
# Static-analysis check entry point. Run locally (pre-commit) and from
# CI on every push / PR. Fails on the first violation so the diff is
# small enough to fix in one round.
#
# Adding a check? Pick the smallest tool that fits and slot it here.
# Resist adding "warnings-only" steps — they always rot into noise.
set -euo pipefail

run_frontend_vitest=true
if [[ "${1:-}" == "--skip-frontend-vitest" ]]; then
  run_frontend_vitest=false
  shift
fi
if (( $# != 0 )); then
  echo "Usage: bash scripts/check.sh [--skip-frontend-vitest]" >&2
  exit 2
fi

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "${REPO_ROOT}"

# Every `step` call in the order this run will make it. The EXIT trap names the
# steps that never ran when fail-fast stops the gate; `step` refuses to run out
# of this list so the report cannot drift from the script.
PLANNED_STEPS=(
  "preflight (analyzer parsers, node deps)"
  "agent roles (.codex + .claude rendered from .agents/roles.toml)"
  "ruff (backend)"
  "mypy (backend)"
  "bandit (backend)"
  "eslint (frontend)"
  "tsc (frontend)"
  "build (@akb/client)"
  "typecheck (@akb/client)"
  "vitest (@akb/client)"
  "generated type drift (@akb/client)"
  "packed SDK consumer proof (@akb/client)"
  "build (@akb/markdown-editor)"
  "typecheck (@akb/markdown-editor)"
  "lint (@akb/markdown-editor)"
  "vitest (@akb/markdown-editor)"
  "stdio proxy + MCP Inspector contract"
)
if $run_frontend_vitest; then
  PLANNED_STEPS+=("vitest (frontend)")
fi
PLANNED_STEPS+=("detect-secrets (tracked files)")

STEP_INDEX=0
CURRENT_STEP=""

step() {
  local label="$*"
  if [ "${PLANNED_STEPS[$STEP_INDEX]:-}" != "$label" ]; then
    echo "check.sh internal error: step $((STEP_INDEX + 1)) is \"${label}\" but PLANNED_STEPS has \"${PLANNED_STEPS[$STEP_INDEX]:-<none>}\"" >&2
    exit 2
  fi
  STEP_INDEX=$((STEP_INDEX + 1))
  CURRENT_STEP="$label"
  printf '\n\033[1;36m== %s ==\033[0m\n' "$label"
}

# Fail-fast stops the gate, and the failure alone does not say what came after
# it. One line names the step that stopped the run and the steps it prevented.
cleanup_and_report() {
  local rc=$?
  rm -rf "${PREFLIGHT_TMP:-}"
  if [ "$rc" -ne 0 ]; then
    local remaining=() i not_run="none" reason
    for ((i = STEP_INDEX; i < ${#PLANNED_STEPS[@]}; i++)); do
      remaining+=("${PLANNED_STEPS[$i]}")
    done
    if [ "${#remaining[@]}" -gt 0 ]; then
      not_run="$(printf '%s, ' "${remaining[@]}")"
      not_run="${not_run%, }"
    fi
    if [ "$rc" -eq 77 ]; then
      reason="exit 77, prerequisite not met — NOT RUN"
    else
      reason="exit $rc"
    fi
    printf 'check.sh: fail-fast stopped at "%s" (%s); not run: %s\n' \
      "${CURRENT_STEP:-before the first step}" "$reason" "$not_run" >&2
  fi
  exit "$rc"
}
trap cleanup_and_report EXIT

# ─── preflight: this gate's own prerequisites ─────────────────────
# The classes below used to fail as something other than "you are missing
# a prerequisite", which is the most expensive way for a gate to be wrong.
# Missing prerequisites exit 77 (NOT RUN), never 1, so a caller can tell
# "this gate did not run" apart from "this gate found a defect".
step "preflight (analyzer parsers, node deps)"

PREFLIGHT_TMP="$(mktemp -d)"

if ! command -v node >/dev/null 2>&1; then
  echo "  ✗ node is not installed — Node.js $(cat .nvmrc 2>/dev/null || echo required) is a prerequisite for this gate (exit 77, NOT RUN)" >&2
  exit 77
fi
node --input-type=module -e '
import { readFileSync } from "node:fs";
const required = readFileSync(".nvmrc", "utf8").trim();
if (process.versions.node !== required) {
  console.error(`  ✗ Node.js ${required} is required for repository checks; found ${process.versions.node} — prerequisite unmet (exit 77, NOT RUN)`);
  process.exit(77);
}
'

# 1. The Python analyzers must be able to PARSE this repo.
#
# mypy and bandit both build their AST with the interpreter they are running
# on, so the `--python-version 3.14` passed to mypy below selects typing
# semantics — it is not a parser selector. An analyzer installed against an
# older interpreter therefore cannot read a repo that uses newer syntax, and
# the two fail in opposite, equally unhelpful ways:
#
#   mypy    stops at the first unparseable file with a `[syntax]` error that
#           reads like a defect in the source. "errors prevented further
#           checking" is the important half: on Python 3.13 that was 1 file
#           reported and the other 316 never examined.
#   bandit  skips the file, lists it under "Files skipped", and exits 0.
#           `-q` suppressed that list, so the security scan reported success
#           having silently skipped 11 files — among them auth_service,
#           admin_auth_service, keycloak_oidc, local_session_keys and
#           sso_browser_session_crypto. Exactly the surface it exists for.
#
# CI gets this right by construction (setup-python, then pip install into
# it). Nothing asserted it locally, so whichever interpreter a contributor's
# `mypy` happened to be installed against silently decided how much of the
# repo got analysed. Assert it here instead, before any analyzer runs, so
# the gate names the interpreter rather than blaming the source.
#
# The canary is the newest syntax this repo actually relies on. It is a
# behavioural assertion on purpose: a version-string comparison would still
# pass for a tool that cannot parse us, and this one cannot.
cat >"${PREFLIGHT_TMP}/canary.py" <<'CANARY'
def _canary() -> None:
    try:
        pass
    except ValueError, TypeError:  # PEP 758 — Python 3.14
        pass
CANARY

REQUIRED_PYTHON="$(sed -n 's/^requires-python *= *">=\([0-9.]*\)".*/\1/p' backend/pyproject.toml)"
: "${REQUIRED_PYTHON:=3.14}"

# Best effort, for the error message only: a pip/uv/pipx console script names
# its interpreter in its shebang.
analyzer_interpreter() {
  local bin shebang
  bin="$(command -v "$1" 2>/dev/null)" || return 0
  shebang="$(head -c 256 "$bin" 2>/dev/null | sed -n '1s/^#!//p')" || return 0
  [ -n "$shebang" ] || return 0
  "${shebang%% *}" -c 'import sys; print("%d.%d.%d at %s" % (sys.version_info[:3] + (sys.executable,)))' 2>/dev/null
}

preflight_parser_fail() {
  local tool="$1" running
  running="$(analyzer_interpreter "$tool")"
  echo >&2
  echo "  ✗ ${tool} cannot parse Python ${REQUIRED_PYTHON} syntax." >&2
  echo >&2
  echo "    backend/pyproject.toml declares requires-python = \">=${REQUIRED_PYTHON}\" and this" >&2
  echo "    repo uses syntax older interpreters cannot parse. ${tool} parses with the" >&2
  echo "    interpreter it runs on, so --python-version does not help." >&2
  echo "    Running on: ${running:-could not determine}" >&2
  echo >&2
  echo "    Reinstall it against Python ${REQUIRED_PYTHON} — the versions CI pins are in" >&2
  echo "    .github/workflows/check.yml and backend/pyproject.toml [dev]:" >&2
  echo "      uv tool install --python ${REQUIRED_PYTHON} --force mypy==2.1.0" >&2
  echo "      uv tool install --python ${REQUIRED_PYTHON} --force 'bandit[toml]==1.9.4'" >&2
  echo >&2
  echo "    Refusing to run: on the wrong interpreter mypy examines one file and" >&2
  echo "    bandit exits 0 having read nothing." >&2
  echo "    NOT RUN: prerequisite unmet (exit 77), not a failure of the code." >&2
  exit 77
}

mypy --python-version "${REQUIRED_PYTHON}" --no-error-summary \
  "${PREFLIGHT_TMP}/canary.py" >/dev/null 2>&1 || preflight_parser_fail mypy

# bandit reports an unreadable file as a skip and still exits 0, so its
# canary has to be read from the report, not the exit code.
if ! bandit "${PREFLIGHT_TMP}/canary.py" 2>&1 | grep -q '^Files skipped (0):'; then
  preflight_parser_fail bandit
fi

echo "  mypy + bandit parse Python ${REQUIRED_PYTHON}"

# 2. Node deps must be installed in every node project this gate runs in.
#
# The frontend lockfile covers the frontend/ and its
# frontend/packages/markdown-editor/ workspace member, so the nested member is
# included explicitly even without its own lock.
# packages/akb-client/ is an independent pnpm project and
# packages/akb-mcp-client/ is an independent npm project.
# Installing only some of them dies
# several steps later, inside one of the others, as something that names
# neither the package nor the missing install:
#
#     undefined
#      ERR_PNPM_RECURSIVE_EXEC_FIRST_FAIL  Command "vitest" not found
#     Error [ERR_MODULE_NOT_FOUND]: Cannot find package '@modelcontextprotocol/client'
#
# — which has already been misread once. Worse, the steps before it can PASS
# out of a global tsc on PATH, so the run appears to get further than it did
# and to have typechecked against a compiler nobody pinned.
#
# The independent-project list is derived from committed lockfiles, not
# restated. It used to be restated — two entries and a hardcoded "2" — and it
# went stale the moment a third project arrived: the preflight announced "2 of
# the 2 pnpm projects this gate runs in" while the gate ran in three, so the one
# it did not know about failed as ERR_MODULE_NOT_FOUND minutes later, which is
# precisely the failure this preflight exists to prevent. The nested frontend
# workspace member is added explicitly below because it has no lock.
#
# The independent projects are derived from their committed lockfiles; the
# nested workspace member is listed below because the frontend lockfile owns its
# install. CI installs the workspace once from frontend/ and installs each
# independent project explicitly (.github/workflows/check.yml).
node_install_command() {   # $1 = project directory
  case "$1" in
    frontend/packages/markdown-editor)
      printf '(cd %s && pnpm install --frozen-lockfile)' "$1"
      ;;
    *)
      if [ -f "$1/pnpm-lock.yaml" ]; then
        printf '(cd %s && pnpm install --frozen-lockfile)' "$1"
      else
        printf '(cd %s && npm ci)' "$1"
      fi
      ;;
  esac
}

node_projects=()
while IFS= read -r lockfile; do
  project_dir="$(dirname "${lockfile}")"
  if [ "${#node_projects[@]}" -eq 0 ]; then
    node_projects+=("${project_dir}")
  else
    case " ${node_projects[*]} " in
      *" ${project_dir} "*) ;;
      *) node_projects+=("${project_dir}");;
    esac
  fi
done < <(git ls-files | grep -E '(^|/)(pnpm-lock\.yaml|package-lock\.json)$' | sort)

# The app and common editor are frontend workspace members, not independent
# lockfile projects. Keep the nested member in the preflight so its checks
# cannot disappear merely because it has no separate lockfile.
node_projects+=("frontend/packages/markdown-editor")

if [ "${#node_projects[@]}" -eq 0 ]; then
  echo "  ✗ found no committed node lockfiles — this preflight is measuring the wrong tree (exit 77, NOT RUN)" >&2
  exit 77
fi

missing_installs=()
for node_project in "${node_projects[@]}"; do
  [ -d "${node_project}/node_modules" ] || missing_installs+=("${node_project}")
done
if [ "${#missing_installs[@]}" -ne 0 ]; then
  echo >&2
  echo "  ✗ node_modules missing in ${#missing_installs[@]} of the ${#node_projects[@]} node projects this gate runs in:" >&2
  for node_project in "${missing_installs[@]}"; do
    echo "      ${node_project}" >&2
  done
  echo >&2
  echo "    All of them are required — frontend workspace members share its lockfile;" >&2
  echo "    independent projects keep their own lockfiles and package managers:" >&2
  for node_project in "${missing_installs[@]}"; do
    echo "      $(node_install_command "${node_project}")" >&2
  done
  echo >&2
  echo "    Refusing to run: without them eslint/tsc/vitest/node either fail without" >&2
  echo "    naming their package or silently resolve to a global toolchain." >&2
  echo "    NOT RUN: prerequisite unmet (exit 77), not a failure of the code." >&2
  exit 77
fi
echo "  node deps present in ${#node_projects[@]} node projects"

# ─── coding-agent roles ────────────────────────────────────────────
# .codex/ and .claude/ are rendered from .agents/roles.toml so both agents
# read one contract. A hand edit to a rendered file, or a source edit without
# a re-render, is a second contract nobody reads; fail on it here.
step "agent roles (.codex + .claude rendered from .agents/roles.toml)"
python scripts/agent-roles.py --check

# ─── backend: ruff (lint) ──────────────────────────────────────────
step "ruff (backend)"
ruff check backend/

# ─── backend: mypy (types) ─────────────────────────────────────────
# `--python-version 3.14` matches pyproject.toml's `requires-python` and the
# CI runner's `actions/setup-python` pin, so the typing semantics analysed
# here are the ones we ship against — third-party stubs can otherwise
# disagree between runtimes, which is the bug shape we hit in 0.6.4 (local:
# 18 errors, CI: green).
#
# It does NOT make this step independent of the active interpreter, and the
# comment that used to claim it did is why that went unnoticed for so long:
# mypy parses with the running interpreter's `ast`, so on an older one this
# flag is accepted and the file still fails to parse. The preflight above is
# what actually pins the parser; this flag pins the type system.
step "mypy (backend)"
(cd backend && mypy --python-version 3.14 app/ mcp_server/)

# ─── backend: bandit (security) ────────────────────────────────────
# Gate at medium severity — low-level findings on `random`, `try/except
# pass`, etc. would drown out the real signals. The pyproject [tool.bandit]
# section explains the two skipped tests (B104, B608).
#
# Run without `-q` and assert the skip list is empty, rather than trusting
# the exit code. bandit exits 0 for a file it could not read, so "found no
# issues" and "read no files" are indistinguishable by status alone — and
# `-q` suppressed the "Files skipped" line that was the only evidence. The
# preflight above removes the syntax cause specifically; this removes the
# whole class, because a file skipped for permissions or encoding is just
# as unscanned. Any skip is a failure here: unscanned is not clean.
step "bandit (backend)"
bandit_report="$(cd backend && bandit -r app/ mcp_server/ -c pyproject.toml --severity-level medium 2>&1)" || {
  printf '%s\n' "${bandit_report}" >&2
  exit 1
}
bandit_skipped="$(printf '%s\n' "${bandit_report}" | sed -n 's/^Files skipped (\([0-9]*\)):.*/\1/p')"
if [ "${bandit_skipped:-0}" != "0" ]; then
  printf '%s\n' "${bandit_report}" >&2
  echo >&2
  echo "  ✗ bandit skipped ${bandit_skipped} file(s) and still exited 0 — listed above." >&2
  echo "    A skipped file is unscanned, not clean." >&2
  exit 1
fi
echo "  0 files skipped,$(printf '%s\n' "${bandit_report}" | sed -n 's/^[[:space:]]*Total lines of code:\(.*\)/\1/p') lines scanned"

# ─── frontend: eslint (lint) ──────────────────────────────────────
step "eslint (frontend)"
(cd frontend && npx --no-install eslint src)

# ─── frontend: tsc --noEmit (type) ────────────────────────────────
# `frontend/` has its own tsconfig; running tsc from inside the dir
# picks it up automatically. node_modules must already be installed —
# CI installs the frontend workspace before this script so its nested
# markdown-editor package is built and linked for the frontend checks.
step "tsc (frontend)"
(cd frontend && npx --no-install tsc --noEmit)

# ─── @akb/client: build + typecheck + vitest + generated-type drift ──
# `packages/akb-client` now carries its own pnpm install, tsc, and vitest —
# it no longer borrows frontend's tsc binary. `pnpm run build` emits dist/,
# which both the drift-check scripts and the published package consume, so
# it must run before vitest (whose codegen guards spawn against dist/) and
# before the drift check.
step "build (@akb/client)"
(cd packages/akb-client && pnpm run build)

step "typecheck (@akb/client)"
(cd packages/akb-client && pnpm run typecheck)

step "vitest (@akb/client)"
(cd packages/akb-client && pnpm exec vitest run)

step "generated type drift (@akb/client)"
(cd packages/akb-client && pnpm run codegen:check)

step "packed SDK consumer proof (@akb/client)"
(cd packages/akb-client && pnpm run proof:packed)

# ─── shared Markdown editor package ───────────────────────────────
# The package owns the exact Tiptap versions and its minimum static/unit proof.
step "build (@akb/markdown-editor)"
(cd frontend/packages/markdown-editor && pnpm run build)

step "typecheck (@akb/markdown-editor)"
(cd frontend/packages/markdown-editor && pnpm run typecheck)

step "lint (@akb/markdown-editor)"
(cd frontend/packages/markdown-editor && pnpm run lint)

step "vitest (@akb/markdown-editor)"
(cd frontend/packages/markdown-editor && pnpm run test)

# ─── stdio proxy + MCP Inspector developer contract ──────────────
# The package owns its exact Inspector devDependency, command, and focused
# redaction/cleanup regression. The live HTTP+stdio smoke is invoked by the
# existing isolated E2E runtime gate.
step "stdio proxy + MCP Inspector contract"
(cd packages/akb-mcp-client && npm test)

# ─── frontend: vitest (unit + RTL + MSW) ──────────────────────────
# CI runs the frontend app's Vitest suite in a separate job.
if "$run_frontend_vitest"; then
  step "vitest (frontend)"
  (cd frontend && pnpm run test)
fi

# ─── secrets: detect-secrets ──────────────────────────────────────
# Catches accidental commits of API keys, JWTs, AWS credentials, etc.
# Baseline at .secrets.baseline pins the known-acceptable matches
# (placeholder tokens in docs, test fixtures, k8s manifest defaults).
# `detect-secrets-hook` exits non-zero if a tracked file contains
# a high-entropy string that isn't in the baseline.
step "detect-secrets (tracked files)"
if command -v detect-secrets-hook >/dev/null 2>&1; then
  # Scope: git-tracked files only — skips node_modules, .venv, dist, etc.
  # for free, and prevents the scan from drowning in third-party noise.
  # The generated MSW worker also carries an integrity checksum.
  # All pnpm-lock.yaml files are excluded because package integrity hashes
  # (sha512-… base64) are expected high-entropy data, not secrets.
  # backend/CHANGELOG.md is excluded because a baseline entry cannot survive it:
  # a changelog grows at the TOP, so every release shifts the recorded
  # line_number and the next run demands the baseline be regenerated. Its one
  # finding is the local test DSN this repo documents everywhere
  # (backend/tests/** carry the same string by design), quoted inside a fenced
  # block that shows how to run a suite. Rewriting a published release note to
  # satisfy the scanner would be the wrong trade.
  git ls-files -z -- . ':(exclude,glob)**/pnpm-lock.yaml' ':!frontend/public/mockServiceWorker.js' ':!backend/CHANGELOG.md' |
    xargs -0 detect-secrets-hook --baseline .secrets.baseline
else
  echo "  ! detect-secrets not installed — pipx install detect-secrets (prerequisite unmet, exit 77, NOT RUN)" >&2
  exit 77
fi

printf '\n\033[1;32mAll checks passed.\033[0m\n'
