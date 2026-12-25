#!/bin/sh
# Fails when something that looks like a credential is in the tracked files or in any commit.
# Usage: scripts/secret_scan.sh [extra pattern]   (the pattern is for private words that must not be written here)
set -eu
cd "$(dirname "$0")/.."
found=0
pattern='-----BEGIN [A-Z ]*PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}|vxk[A-Za-z0-9_-]{24,}|xox[bap]-[A-Za-z0-9-]{20,}|sk-[A-Za-z0-9_-]{30,}|K10[0-9a-f]{40,}::'
[ -z "${1:-}" ] || pattern="$pattern|$1"
if git grep -nIE -e "$pattern" -- . ':!scripts/secret_scan.sh'; then found=1; fi
if git log --all -p --no-color -- . ':!scripts/secret_scan.sh' | grep -nE -e "^\+.*($pattern)"; then found=1; fi
[ $found = 0 ] && echo "no credentials found in $(git ls-files | wc -l | tr -d ' ') files and $(git rev-list --all --count) commits"
exit $found
