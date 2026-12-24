#!/usr/bin/env bash
set -euo pipefail

repository=serzhikWW/MysterySanta
remote="https://github.com/$repository.git"
installation=/opt/mysterysanta
state=/var/lib/mysterysanta-deploy
releases="$state/releases"
mirror="$state/git"

mkdir -p "$releases"
exec 9>"$state/deploy.lock"
flock -n 9 || exit 0

main_revision() {
  git ls-remote --exit-code "$remote" refs/heads/main | cut -f1
}

compose() {
  local release=$1
  shift
  docker compose --project-name mysterysanta --project-directory "$release" \
    --file "$release/docker-compose.yml" --env-file "$installation/.env" \
    --profile telegram "$@"
}

revision=$(main_revision)
[[ $revision =~ ^[0-9a-f]{40}$ ]]
release="$releases/$revision"
previous=$(readlink -f "$state/current" 2>/dev/null || true)
if [[ $previous == "$release" && -d $release ]]; then
  exit 0
fi
if [[ -f $state/failed && $(cat "$state/failed") == "$revision" ]]; then
  exit 0
fi
if [[ ! -d $previous ]]; then
  previous=$installation
fi

checks_url="https://api.github.com/repos/$repository/actions/workflows/ci.yml/runs"
ci=$(curl --fail --silent --show-error --max-time 20 --retry 2 \
  -H 'Accept: application/vnd.github+json' --get "$checks_url" \
  --data-urlencode 'branch=main' --data-urlencode 'event=push' \
  --data-urlencode "head_sha=$revision" --data-urlencode 'status=success' \
  --data-urlencode 'per_page=1' |
  python3 -c 'import json, sys; print(any(run["head_sha"] == sys.argv[1] and run["conclusion"] == "success" for run in json.load(sys.stdin)["workflow_runs"]))' "$revision")
if [[ $ci != True ]]; then
  echo "Waiting for CI on $revision"
  exit 0
fi

if [[ ! -d $mirror ]]; then
  git init --quiet --bare "$mirror"
fi
git --git-dir="$mirror" fetch --quiet --depth=1 "$remote" "$revision"
if [[ ! -d $release ]]; then
  staging=$(mktemp -d "$releases/.staging.XXXXXXXX")
  trap 'rm -rf -- "$staging"' EXIT
  git --git-dir="$mirror" archive "$revision" | tar -xf - -C "$staging"
  mv -T -- "$staging" "$release"
  trap - EXIT
fi

hostname=$(compose "$release" config --format json |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["services"]["caddy"]["environment"]["DOMAIN"])')
[[ $hostname =~ ^[[:alnum:]][[:alnum:].-]*$ ]]

web_container=$(compose "$previous" ps --all --quiet web)
previous_image=$(docker inspect --format '{{.Image}}' "$web_container")
docker image tag "$previous_image" mystery-santa:rollback
compose "$release" build web
if [[ $(main_revision) != "$revision" ]]; then
  echo "main advanced while building $revision"
  exit 0
fi

if compose "$release" up -d --no-build --wait --wait-timeout 100 &&
   curl --fail --silent --show-error --max-time 8 --retry 4 --retry-max-time 30 \
     --resolve "$hostname:443:127.0.0.1" "https://$hostname/healthz" >/dev/null; then
  ln -sfn -- "$release" "$state/current.next"
  mv -Tf -- "$state/current.next" "$state/current"
  rm -f -- "$state/failed"
  echo "Deployed $revision"

  for directory in "$releases"/*; do
    if [[ ${directory##*/} =~ ^[0-9a-f]{40}$ && $directory != "$release" && $directory != "$previous" ]]; then
      rm -rf -- "$directory"
    fi
  done
else
  printf '%s\n' "$revision" > "$state/failed"
  echo "Deployment failed, restoring the previous release" >&2
  docker image tag mystery-santa:rollback mystery-santa:latest
  compose "$previous" up -d --no-build --wait --wait-timeout 100
  exit 1
fi
