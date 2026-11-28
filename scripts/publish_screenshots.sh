#!/usr/bin/env bash
# Publish PR screenshots and print the Markdown to paste into the PR
# (see CONTRIBUTING.md, "Screenshots").
#
# The PNGs go to the orphan `pr-screenshots` branch under `<branch>/`, never to
# `main`, so binaries stay out of the code history. Links are pinned to the
# screenshots commit, so re-publishing never changes an older PR's images.
#
# Usage: scripts/publish_screenshots.sh [DIR]
#   DIR defaults to out/screenshots/<current branch> (screenshot_ui.mjs's default).
set -euo pipefail

ASSETS_BRANCH=pr-screenshots
REMOTE=${REMOTE:-origin}

branch=$(git rev-parse --abbrev-ref HEAD)
slug=$(printf '%s' "$branch" | sed -E 's/[^A-Za-z0-9._-]+/-/g')
dir=${1:-out/screenshots/$slug}
shopt -s nullglob
pngs=("$dir"/*.png)
if [ ${#pngs[@]} -eq 0 ]; then
  echo "no PNGs in $dir; run: node scripts/screenshot_ui.mjs" >&2
  exit 1
fi

repo=$(git remote get-url "$REMOTE" | sed -E 's#\.git$##; s#^.*github\.com[:/]##')
head_sha=$(git rev-parse --short HEAD)

work=$(mktemp -d)
# Name of the temporary local branch used only when creating the assets branch.
scratch_branch="$ASSETS_BRANCH-publish-$$"
cleanup() {
  git worktree remove --force "$work" >/dev/null 2>&1 || rm -rf "$work"
  git worktree prune >/dev/null 2>&1 || true
  git branch -D "$scratch_branch" >/dev/null 2>&1 || true
}
trap cleanup EXIT

if git ls-remote --exit-code --heads "$REMOTE" "$ASSETS_BRANCH" >/dev/null 2>&1; then
  git fetch -q --depth=1 "$REMOTE" "$ASSETS_BRANCH"
  git worktree add -q --detach "$work" FETCH_HEAD
else
  git worktree add -q --detach "$work" HEAD
  git -C "$work" checkout -q --orphan "$scratch_branch"
  git -C "$work" rm -rq --cached .
  git -C "$work" clean -fdxq
  printf '# PR screenshots\n\nStudio screenshots referenced from pull requests; one folder per branch.\nPublished by `scripts/publish_screenshots.sh`. Never merged into `main`.\n' \
    >"$work/README.md"
fi

mkdir -p "$work/$slug"
rm -f "$work/$slug"/*.png
cp "${pngs[@]}" "$work/$slug/"
git -C "$work" add -A .
if git -C "$work" diff --cached --quiet; then
  echo "screenshots unchanged; reusing the published commit" >&2
else
  git -C "$work" commit -qm "Screenshots for $branch @ $head_sha"
  git -C "$work" push -q "$REMOTE" "HEAD:refs/heads/$ASSETS_BRANCH"
fi
sha=$(git -C "$work" rev-parse HEAD)

echo "## Screenshots"
echo
echo "_Studio on \`$branch\` @ \`$head_sha\`._"
for png in "${pngs[@]}"; do
  name=$(basename "$png")
  echo
  echo "![${name%.png}](https://github.com/$repo/blob/$sha/$slug/$name?raw=true)"
done
