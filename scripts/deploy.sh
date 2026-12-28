#!/usr/bin/env bash
# 服务器端一键部署：git pull + 按变更增量 compose build/up
# GitHub Actions 与 SSH 手动部署均直接调用本脚本。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# 启用 BuildKit，确保 Dockerfile 中的 --mount=type=cache 与高效上下文传输生效
export DOCKER_BUILDKIT=1
export COMPOSE_DOCKER_CLI_BUILD=1

if [[ ! -f .env ]]; then
  echo "ERROR: missing $ROOT/.env — copy .env.example and set DATABASE_URL" >&2
  exit 1
fi

STATE_FILE="$ROOT/.deploy_last_rev"
LAST_REV=""
if [[ -f "$STATE_FILE" ]]; then
  candidate="$(tr -d '[:space:]' < "$STATE_FILE")"
  if [[ -n "$candidate" ]] && git cat-file -e "${candidate}^{commit}" 2>/dev/null; then
    LAST_REV="$candidate"
  fi
fi

if [[ "${SKIP_GIT_PULL:-0}" != "1" ]]; then
  echo "==> git pull (ff-only)"
  git fetch origin main
  git checkout main
  git pull --ff-only origin main
else
  echo "==> skip git pull (SKIP_GIT_PULL=1)"
fi

CUR_REV="$(git rev-parse HEAD)"
WORKTREE_DIRTY=0
if [[ -n "$(git status --porcelain -- backend frontend requirements.txt Dockerfile.backend init_db.sql docker-compose.yml .dockerignore)" ]]; then
  WORKTREE_DIRTY=1
fi

NEED_FRONTEND=0
NEED_BACKEND=0

if [[ -n "${DEPLOY_SERVICES:-}" ]]; then
  echo "==> target services overridden by DEPLOY_SERVICES=${DEPLOY_SERVICES}"
  for svc in ${DEPLOY_SERVICES//,/ }; do
    case "$svc" in
      frontend) NEED_FRONTEND=1 ;;
      backend)  NEED_BACKEND=1 ;;
      *) echo "ERROR: unknown service in DEPLOY_SERVICES: $svc" >&2; exit 1 ;;
    esac
  done
elif [[ "${DEPLOY_FORCE_BUILD:-0}" == "1" ]]; then
  echo "==> force full build (DEPLOY_FORCE_BUILD=1)"
  NEED_FRONTEND=1
  NEED_BACKEND=1
elif [[ -z "$LAST_REV" ]]; then
  echo "==> no previous deploy marker (.deploy_last_rev); building frontend and backend"
  NEED_FRONTEND=1
  NEED_BACKEND=1
elif [[ "$WORKTREE_DIRTY" == "1" ]]; then
  echo "==> local uncommitted changes detected; building frontend and backend"
  NEED_FRONTEND=1
  NEED_BACKEND=1
elif [[ "$LAST_REV" != "$CUR_REV" ]]; then
  CHANGED_FILES="$(git diff --name-only "$LAST_REV" "$CUR_REV")"
  echo "==> changes since ${LAST_REV:0:7}..${CUR_REV:0:7}:"
  sed 's/^/    /' <<< "$CHANGED_FILES"
  if grep -qE '^(frontend/|docker-compose\.yml$)' <<< "$CHANGED_FILES"; then
    NEED_FRONTEND=1
  fi
  if grep -qE '^(backend/|requirements\.txt$|Dockerfile\.backend$|init_db\.sql$|\.dockerignore$|docker-compose\.yml$)' <<< "$CHANGED_FILES"; then
    NEED_BACKEND=1
  fi
else
  echo "==> commit unchanged (${CUR_REV:0:7})"
fi

# 兜底：若服务镜像尚未存在，强制补齐构建（手动指定 DEPLOY_SERVICES 时不额外扩展）
if [[ -z "${DEPLOY_SERVICES:-}" ]]; then
  if [[ "$NEED_FRONTEND" == "0" && -z "$(docker compose images -q frontend 2>/dev/null || true)" ]]; then
    echo "==> frontend image missing; scheduling build"
    NEED_FRONTEND=1
  fi
  if [[ "$NEED_BACKEND" == "0" && -z "$(docker compose images -q backend 2>/dev/null || true)" ]]; then
    echo "==> backend image missing; scheduling build"
    NEED_BACKEND=1
  fi
fi

# 小规格云主机：并行 build 会把 1～2 核打满并拖慢已在跑的容器。
# 默认串行（frontend → backend）+ nice；DEPLOY_PARALLEL=1 可恢复并行。
NICE_CMD=(nice -n "${DEPLOY_NICE:-10}")
if ! command -v nice >/dev/null 2>&1; then
  NICE_CMD=()
fi

BUILD_TARGETS=()
if [[ "$NEED_FRONTEND" == "1" ]]; then
  BUILD_TARGETS+=("frontend")
fi
if [[ "$NEED_BACKEND" == "1" ]]; then
  BUILD_TARGETS+=("backend")
fi

if (( ${#BUILD_TARGETS[@]} == 0 )); then
  echo "==> no image rebuild needed (skip docker compose build)"
elif (( ${#BUILD_TARGETS[@]} == 1 )); then
  echo "==> docker compose build ${BUILD_TARGETS[0]} (incremental)"
  "${NICE_CMD[@]}" docker compose build "${BUILD_TARGETS[0]}"
elif [[ "${DEPLOY_PARALLEL:-0}" == "1" ]]; then
  echo "==> docker compose build (parallel; DEPLOY_PARALLEL=1)"
  "${NICE_CMD[@]}" docker compose build "${BUILD_TARGETS[@]}"
else
  echo "==> docker compose build (serial: ${BUILD_TARGETS[*]})"
  for svc in "${BUILD_TARGETS[@]}"; do
    "${NICE_CMD[@]}" docker compose build "$svc"
  done
fi

echo "==> docker compose up -d --remove-orphans"
docker compose up -d --remove-orphans

if [[ -z "${DEPLOY_SERVICES:-}" && "$WORKTREE_DIRTY" == "0" ]]; then
  printf '%s\n' "$CUR_REV" > "$STATE_FILE"
fi

echo "==> status"
docker compose ps
echo "OK: deploy finished at $(date -Iseconds)"
