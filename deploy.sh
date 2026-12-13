#!/usr/bin/env bash
# Publish the already-built site to the gh-pages branch.
set -euo pipefail
cd "$(dirname "$0")"
repo="${1:-lucashuizinga/miniuden}"
[[ -s site/map.json && -s site/index.html && -s site/openstreetmap-uden.geojson.gz ]] || {
  echo "Run ./build.sh before deploying." >&2
  exit 1
}
remote="https://github.com/${repo}.git"
publish="$(mktemp -d)"
trap 'rm -rf "$publish"' EXIT
git -C "$publish" init --quiet -b gh-pages
git -C "$publish" remote add origin "$remote"
git -C "$publish" config http.version HTTP/1.1
git -C "$publish" config --add credential.helper ""
git -C "$publish" config --add credential.helper '!gh auth git-credential'
# Resolve the branch through GitHub so network/authentication errors fail the deploy.
branches="$(gh api "repos/$repo/branches" --paginate --jq '.[].name')"
if printf '%s\n' "$branches" | grep -Fxq gh-pages; then
  git -C "$publish" fetch --quiet --depth=1 origin gh-pages
  git -C "$publish" reset --quiet --hard FETCH_HEAD
  git -C "$publish" rm -r --quiet --ignore-unmatch .
fi
cp -R site/. "$publish/"
git -C "$publish" add -A
if ! git -C "$publish" diff --cached --quiet; then
  git -C "$publish" commit --quiet -m "Publish Mini Uden map"
  git -C "$publish" push origin HEAD:refs/heads/gh-pages
fi
if ! gh api "repos/$repo/pages" --silent 2>/dev/null; then
  # GitHub can enable Pages automatically when gh-pages first arrives.
  gh api -X POST "repos/$repo/pages" -f 'source[branch]=gh-pages' -f 'source[path]=/' --silent \
    || gh api "repos/$repo/pages" --silent
fi
gh api "repos/$repo/pages" --jq .html_url
