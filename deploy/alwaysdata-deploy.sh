#!/usr/bin/env bash
set -euo pipefail

expected_sha="${1:?expected commit SHA required}"
if [[ ! "$expected_sha" =~ ^[0-9a-f]{40}$ ]]; then
  echo 'Invalid commit SHA' >&2
  exit 2
fi

cd "$HOME/synapse"
# Temporary aggregate diagnostics for the reported site outage. These commands
# do not read user messages or print file names.
echo "Disk diagnosis (KiB)"
quota -s 2>/dev/null || echo "Account quota command unavailable"
for entry in "$HOME" "$HOME/synapse/media" "$HOME/synapse/.venv" "$HOME/synapse/.git" "$HOME/.cache" "$HOME/synapse/db" "$HOME/synapse/dist" "$HOME/admin/logs"; do
  case "$entry" in
    "$HOME") label=account_home ;;
    "$HOME/synapse/media") label=media ;;
    "$HOME/synapse/.venv") label=virtualenv ;;
    "$HOME/synapse/.git") label=git ;;
    "$HOME/.cache") label=cache ;;
    "$HOME/synapse/db") label=db_files ;;
    "$HOME/synapse/dist") label=builds ;;
    *) label=logs ;;
  esac
  if [[ -d "$entry" ]]; then
    size="$(timeout 90 du -skx -- "$entry" 2>/dev/null | cut -f1)" || size=unavailable
    if [[ "$label" == account_home ]]; then account_home_kib="$size"; fi
    echo "$label $size"
  fi
done
if [[ "$(git branch --show-current)" != dev ]]; then
  echo 'Server checkout is not on dev' >&2
  exit 1
fi
if ! git diff --quiet || ! git diff --cached --quiet; then
  echo 'Server checkout has tracked local changes; refusing to overwrite them' >&2
  exit 1
fi

git fetch origin dev
fetched_sha="$(git rev-parse FETCH_HEAD)"
if [[ "$fetched_sha" != "$expected_sha" ]]; then
  echo "origin/dev moved to $fetched_sha while deploying $expected_sha; a newer run will deploy it" >&2
  exit 1
fi

if ! git diff --quiet HEAD FETCH_HEAD -- requirements.txt; then
  if [[ ! -x .venv/bin/python ]]; then
    echo 'Server Python virtualenv is missing at $HOME/synapse/.venv' >&2
    exit 1
  fi
  requirements_file="$(mktemp "$HOME/admin/tmp/synapse-requirements.XXXXXX")"
  trap 'rm -f "$requirements_file"' EXIT
  git show FETCH_HEAD:requirements.txt > "$requirements_file"
  .venv/bin/python -m pip install --disable-pip-version-check --no-input --no-cache-dir \
    -r "$requirements_file"
  echo 'Server dependencies updated'
fi

git merge --ff-only FETCH_HEAD
test "$(git rev-parse HEAD)" = "$expected_sha"
echo "Checked out $expected_sha"

# Aggregate sizes only; this read-only diagnostic does not print file names.
if [[ -x .venv/bin/python ]]; then
  marker="$HOME/synapse/media/.manual-safe-cleanup-20261227.stamp"
  if [[ ! -e "$marker" && "${account_home_kib:-}" =~ ^[0-9]+$ ]]; then
    if timeout 90 .venv/bin/python deploy/storage-diagnostic.py --clear-safe "$account_home_kib"; then
      touch "$marker"
    else
      echo "Safe cleanup unavailable"
    fi
  else
    timeout 60 .venv/bin/python deploy/storage-diagnostic.py || echo "db_diagnosis_unavailable timeout"
  fi
  # One-time owner-requested removal, oldest confirmed chat photos/videos first.
  # Keep the application rows so clients report unavailable media correctly.
  old_media_marker="$HOME/synapse/media/.manual-old-media-20261227.stamp"
  if [[ ! -e "$old_media_marker" && "${account_home_kib:-}" =~ ^[0-9]+$ ]]; then
    if timeout 180 .venv/bin/python deploy/cleanup-old-chat-media.py "$account_home_kib"; then
      touch "$old_media_marker"
    else
      echo "Old media cleanup unavailable"
    fi
  fi
  for item in "$HOME" "$HOME/synapse/media"; do
    label=account_after
    [[ "$item" == "$HOME/synapse/media" ]] && label=media_after
    measured="$(timeout 90 du -skx -- "$item" 2>/dev/null | cut -f1)" || measured=unavailable
    echo "$label $measured"
  done
fi

# Incremental fetches can leave many copies of the APK as loose objects.
# Only pack loose objects, keep all refs/history and skip large temporary packs.
loose_kib="$(git count-objects -v | awk '$1 == "size:" {print $2}')"
if [[ "$loose_kib" =~ ^[0-9]+$ ]] && (( loose_kib > 8192 )); then
  pack_opts=(-c pack.threads=1 -c pack.windowMemory=16m -c core.deltaBaseCacheLimit=4m)
  estimated="$(nice -n 15 git "${pack_opts[@]}" pack-objects --all --reflog \
    --unpacked --incremental --stdout </dev/null | wc -c)" || estimated=0
  # 22 MiB permits the verified 19 MiB pack on this account while leaving
  # room for the running site. Repacking removes only objects it packed.
  if (( estimated > 32 && estimated < 22 * 1024 * 1024 )); then
    nice -n 15 git "${pack_opts[@]}" repack -dl
    git fsck --connectivity-only --no-dangling
    echo "Media maintenance: incremental Git pack verified"
  fi
fi

# Old deploys cached downloaded distributions in addition to the installed
# packages. Only clear pip's own cache in this site's account.
pip_cache="$HOME/.cache/pip"
if [[ -x .venv/bin/python && -d "$pip_cache" &&
      "$(realpath "$pip_cache")" == "$HOME/.cache/pip" ]]; then
  .venv/bin/python -m pip --cache-dir "$pip_cache" cache purge >/dev/null 2>&1 ||
    echo "Skipped pip cache cleanup"
fi

# Expose health checks only. Paths, log contents and account statistics do
# not belong in the public build log.
if [[ -f media/.cache-trim-v5.stamp ]] &&
   [[ -n "$(find media/.cache-trim-v5.stamp -mmin -20 -print -quit)" ]]; then
  echo "Media maintenance: recent pass"
else
  echo "Media maintenance: waiting for the first pass"
fi
if timeout 90 du -skx --exclude="$PWD/media" -- "$HOME" >/dev/null 2>&1; then
  echo "Media maintenance: account scan verified"
else
  echo "Media maintenance: check account scan fallback"
fi
