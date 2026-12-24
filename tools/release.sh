#!/usr/bin/env bash
# Publish a release that is already tagged and built.
#
#     bash tools/release.sh 0.31.0
#     bash tools/release.sh 0.31.0-kroger.1 --prerelease
#
# It reads which commit the tag names, here and on GitHub, which must be the
# same one. It waits for a Tests run of that commit to succeed and stops if
# none does, so a red commit is never published. Then it finds the required
# package runs built from the tag at that commit, waits for them if they are
# still going, reads each run's commit again just before downloading its
# artifacts, checks every file against the checksums the runs published, and
# then creates the release with the notes at .release/notes-<version>.md. If
# any file the release carries did not come down, both Mac disk images
# included, it stops and names it, and nothing is published.
# tools/release_runs.py decides which run each workflow may give.
#
# Windows is signed on the maintainer's signing PC by tools/windows_sign.py,
# which leaves the signed files with its record in
# .release/windows-signing/<version>/final. The Windows files come from that
# record and never from a Windows package run, once the record is checked
# to be for exactly the tag's commit, every file against it. With no
# record, or one for any other commit, nothing is published. A tag's own
# Windows package run is unsigned since Azure signing ended, and its
# installer would be refused by every copy that checks an update, so there
# is no falling back to it, and no release without Windows either: a
# release goes out with every download or not at all.
#
# A suffixed prerelease, such as 0.31.0-kroger.1, ships Mac and Server
# only, and its Downloads section names no Windows or Ubuntu file. Signing takes
# plain N.N.N versions alone, as the signing PC's job check and the
# workflow's names do, and widening all of them for a prerelease was not
# worth it.
#
# Beside the packages it puts PaperPull Server's setup files, compose.yaml
# and the security profile from the tag itself, as one zip, gives every file
# a label that says what it is for, and ends the notes with a Downloads
# section unless they have one (tools/release_assets.py does all three).
#
# The workflows deliberately publish nothing on their own, so this is the
# one step that makes a build public, and a person runs it. Publishing the
# release is also what has the Server image workflow publish that release's
# server image, once the image has passed its checks.
set -euo pipefail

VERSION="${1:-}"
shift || true
EXTRA=("$@")
if [ -z "$VERSION" ]; then
  echo "usage: bash tools/release.sh <version> [--prerelease]" >&2
  exit 2
fi
# A suffixed version ships with no Windows files, which only a prerelease
# may. Published as a stable release, it would also move the Server image's
# latest tag, so it is refused rather than made a prerelease unasked.
PRERELEASE=0
DRAFT=0
for arg in ${EXTRA[@]+"${EXTRA[@]}"}; do
  [ "$arg" = "--prerelease" ] && PRERELEASE=1
  [ "$arg" = "--draft" ] && DRAFT=1
done
case "$VERSION" in
  *-*)
    if [ "$PRERELEASE" = 0 ]; then
      echo "$VERSION has a suffix, so it is a prerelease, and ships with no Windows files. Run it again with --prerelease. Nothing was published." >&2
      exit 2
    fi ;;
esac

# The GitHub CLI is installed for Windows, and the bash this runs under is
# not always the one that has it on its PATH. Started from cmd, `bash` can
# be the WSL one, whose PATH is a Linux PATH with no gh on it at all. So
# look for it rather than assuming, and say where to get it if it is
# genuinely not installed.
GH="${GH:-}"
if [ -z "$GH" ]; then
  if command -v gh >/dev/null 2>&1; then
    GH="$(command -v gh)"
  else
    for candidate in \
      "/c/Program Files/GitHub CLI/gh.exe" \
      "/c/Program Files (x86)/GitHub CLI/gh.exe" \
      "/mnt/c/Program Files/GitHub CLI/gh.exe" \
      "/mnt/c/Program Files (x86)/GitHub CLI/gh.exe" \
      "${LOCALAPPDATA:-/nonexistent}/Programs/GitHub CLI/gh.exe" \
      "${LOCALAPPDATA:-/nonexistent}/Microsoft/WinGet/Links/gh.exe"
    do
      if [ -x "$candidate" ]; then GH="$candidate"; break; fi
    done
  fi
fi
if [ -z "$GH" ]; then
  echo "the GitHub CLI is not on this shell's PATH and is not where it installs to." >&2
  echo "install it from https://cli.github.com, or set GH to its full path and run again." >&2
  exit 2
fi
"$GH" auth status >/dev/null 2>&1 || {
  echo "the GitHub CLI is not signed in. run: \"$GH\" auth login" >&2
  exit 2
}

# Under WSL that CLI is a Windows program, and a Windows program cannot
# follow /mnt/c. Handed one, it wrote 326 MB of artifacts into a folder
# called mnt off the root of the drive and reported nothing wrong, and the
# upload then had nothing to upload. Every path it is given is translated
# now. Git Bash does that translation itself, so there it is left alone.
GH_WANTS_WINDOWS_PATHS=0
case "$GH" in
  /mnt/*) command -v wslpath >/dev/null 2>&1 && GH_WANTS_WINDOWS_PATHS=1 ;;
esac
winpath() {
  if [ "$GH_WANTS_WINDOWS_PATHS" = 1 ]; then wslpath -w "$1"; else printf '%s' "$1"; fi
}

TAG="v$VERSION"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$HERE/.release/$VERSION"
NOTES="$HERE/.release/notes-$VERSION.md"

cd "$HERE"
[ -f "$NOTES" ] || { echo "no notes at $NOTES" >&2; exit 2; }
SHA="$(git rev-parse --verify --quiet "refs/tags/$TAG^{commit}")" || { echo "no tag $TAG" >&2; exit 2; }

# tools/release_assets.py makes the server's zip, the labels and the
# Downloads section. The checkout's own Python first, since a Windows shell
# often has no python on its PATH. A Windows Python run from WSL is handed
# Windows paths, as gh is.
PY="${PY:-}"
if [ -z "$PY" ]; then
  for candidate in "$HERE/gui/.venv/Scripts/python.exe" "$HERE/gui/.venv/bin/python" \
                   "$(command -v python3 || true)" "$(command -v python || true)"; do
    if [ -n "$candidate" ] && [ -x "$candidate" ]; then PY="$candidate"; break; fi
  done
fi
[ -n "$PY" ] || { echo "no Python found for tools/release_assets.py. Set PY to one and run again." >&2; exit 2; }
PY_WANTS_WINDOWS_PATHS=0
case "$PY" in
  /mnt/*) command -v wslpath >/dev/null 2>&1 && PY_WANTS_WINDOWS_PATHS=1 ;;
esac
pypath() {
  if [ "$PY_WANTS_WINDOWS_PATHS" = 1 ]; then wslpath -w "$1"; else printf '%s' "$1"; fi
}
ASSETS_PY="$(pypath "$HERE/tools/release_assets.py")"
RUNS_PY="$(pypath "$HERE/tools/release_runs.py")"
SIGN_PY="$(pypath "$HERE/tools/windows_sign.py")"

# The tag a release is made from is GitHub's, so a tag moved here and not
# pushed, or pushed again from another commit, would publish one commit's
# files under another's name.
REMOTE_SHA="$("$GH" api "repos/{owner}/{repo}/commits/refs/tags/$TAG" --jq .sha | tr -d '\r')" \
  || { echo "GitHub has no tag $TAG" >&2; exit 1; }
[ "$REMOTE_SHA" = "$SHA" ] \
  || { echo "$TAG is $SHA here and $REMOTE_SHA on GitHub, so nothing was published" >&2; exit 1; }

# The run of the named workflow that passed for exactly this commit, waited
# for while it is still going. Its commit is read again by its own id at the
# end, the one the files are about to come from.
take_run() {
  local name="$1" runs verdict head
  while :; do
    runs="$("$GH" run list --workflow "$name" --commit "$SHA" --limit 50 \
            --json databaseId,name,headSha,headBranch,event,status,conclusion | tr -d '\r')" \
      || { echo "gh could not list the $name runs, so nothing was taken. Run this again." >&2; return 1; }
    verdict="$(printf '%s' "$runs" | "$PY" "$RUNS_PY" pick "$name" "$SHA" "$TAG" | tr -d '\r')" \
      || return 1
    [ "$verdict" = "wait" ] || break
    sleep 20
  done
  head="$("$GH" run view "$verdict" --json headSha --jq .headSha | tr -d '\r')" \
    || { echo "gh could not read $name run $verdict, so nothing was taken. Run this again." >&2; return 1; }
  [ "$head" = "$SHA" ] || { echo "$name run $verdict is for $head, and $TAG is $SHA" >&2; return 1; }
  printf '%s' "$verdict"
}

SIGNED="$HERE/.release/windows-signing/$VERSION/final"
WINDOWS=1
case "$VERSION" in *-*) WINDOWS=0 ;; esac
if [ "$WINDOWS" = 0 ]; then
  echo "$VERSION is a suffixed prerelease, which ships Mac and Server only, with no Windows files."
elif [ ! -f "$SIGNED/record.json" ]; then
  echo "no Windows signing record in .release/windows-signing/$VERSION/final, so nothing was published." >&2
  echo "sign the Windows package first: python tools/windows_sign.py sign $VERSION" >&2
  exit 1
fi
if [ "$WINDOWS" = 1 ]; then
  # Taken once into a folder of this run's own, checked there and published
  # from there, so a signing folder put back meanwhile is never what goes up.
  TAKEN="$(mktemp -d)"
  trap 'rm -rf "$TAKEN"' EXIT
  chmod 700 "$TAKEN"
  cp -R "$SIGNED" "$TAKEN/final"
  # A record made before sign kept its stage's manifest beside it.
  if [ ! -f "$TAKEN/final/stage-manifest.json" ] && [ -f "$SIGNED/../unsigned/manifest.json" ]; then
    cp "$SIGNED/../unsigned/manifest.json" "$TAKEN/final/stage-manifest.json"
  fi
  SIGNED="$TAKEN/final"
  "$PY" "$SIGN_PY" check-record "$VERSION" "$SHA" "$(pypath "$SIGNED")" \
    || { echo "the Windows signing record in .release/windows-signing/$VERSION/final is not $TAG's, so nothing was published" >&2; exit 1; }
fi
PACKAGES=("macOS package")
UBUNTU_ARTIFACT="$("$PY" "$ASSETS_PY" ubuntu-artifact "$VERSION" | tr -d '\r')"

echo "waiting for the Tests run and the package runs on $TAG ($SHA) ..."
id="$(take_run "Tests")" || { echo "stopped before anything was downloaded or published" >&2; exit 1; }
echo "  Tests run $id: success"
rm -rf "$WORK/Windows package"
if [ "$WINDOWS" = 1 ]; then
  mkdir -p "$WORK/Windows package/signed"
  cp "$SIGNED/PaperPull-$VERSION-setup.exe" "$SIGNED/PaperPull-$VERSION.zip" "$SIGNED/SHA256SUMS.txt" \
     "$WORK/Windows package/signed/"
  echo "  Windows: signed on the signing PC, record checked for $SHA"
fi
for name in "${PACKAGES[@]}"; do
  id="$(take_run "$name")" || { echo "stopped before anything was published" >&2; exit 1; }
  echo "  $name run $id: success"
  rm -rf "$WORK/$name"; mkdir -p "$WORK/$name"
  "$GH" run download "$id" -D "$(winpath "$WORK/$name")" >/dev/null
  # A download that landed somewhere else says nothing, so it is caught
  # here rather than at the end with an empty folder to upload.
  [ -n "$(find "$WORK/$name" -type f -print -quit)" ] \
    || { echo "$name downloaded no file into $WORK/$name" >&2; exit 1; }
done

rm -rf "$WORK/flat"; mkdir -p "$WORK/flat"
for f in "$WORK"/*/*/PaperPull-"$VERSION"-setup.exe \
         "$WORK"/*/*/PaperPull-"$VERSION".zip \
         "$WORK"/*/*/PaperPull-"$VERSION"-arm64.dmg \
         "$WORK"/*/*/PaperPull-"$VERSION"-x86_64.dmg; do
  [ -f "$f" ] && cp "$f" "$WORK/flat/"
done

UBUNTU_RUN=""
if [ -n "$UBUNTU_ARTIFACT" ]; then
  UBUNTU_RUN="$(take_run "Ubuntu package")" || exit 1
  UBUNTU_API="repos/{owner}/{repo}/actions/runs/$UBUNTU_RUN"
  before="$("$GH" api "$UBUNTU_API" --jq '[.head_sha,.head_branch,.event,.status,.conclusion,.run_attempt] | join(" ")' | tr -d '\r')"
  case "$before" in
    "$SHA $TAG push completed success "*) UBUNTU_ATTEMPT="${before##* }" ;;
    *) echo "the Ubuntu workflow run changed before download" >&2; exit 1 ;;
  esac
  [[ "$UBUNTU_ATTEMPT" =~ ^[1-9][0-9]*$ ]] || exit 1
  dir="$WORK/Ubuntu package"
  rm -rf "$dir"; mkdir -p "$dir"
  artifact="$("$GH" api "$UBUNTU_API/artifacts" --jq '.artifacts[] | select(.expired == false) | .name' | tr -d '\r')"
  [ "$artifact" = "$UBUNTU_ARTIFACT" ] || { echo "the expected Ubuntu artifact is missing, duplicated or expired" >&2; exit 1; }
  "$GH" run download "$UBUNTU_RUN" --name "$UBUNTU_ARTIFACT" -D "$(winpath "$dir/$UBUNTU_ARTIFACT")" >/dev/null
  after="$("$GH" api "$UBUNTU_API" --jq '[.head_sha,.head_branch,.event,.status,.conclusion,.run_attempt] | join(" ")' | tr -d '\r')"
  [ "$before" = "$after" ] || { echo "the Ubuntu workflow run changed during download" >&2; exit 1; }
  UBUNTU_DIGEST="$("$PY" "$ASSETS_PY" ubuntu "$VERSION" "$SHA" "$UBUNTU_RUN" "$UBUNTU_ATTEMPT" \
    "$(pypath "$dir")" "$(pypath "$WORK/flat")" | tr -d '\r')" || exit 1
fi

# Each platform's files are checked against that platform's own checksums,
# the Windows files against the signing record's list and each Mac file
# against the list its own run published, so one platform's list never
# stands for another's. The Windows run wrote its list with carriage
# returns on the ends of the lines, which made every name in it a name no
# file has, so the line endings come off, and a file no list of its own
# platform names stops the release by name.
echo "checking the files against the checksums the runs published ..."
check_platform() {
  local name="$1" dir="$WORK/$1" f base line lines=""
  local files
  files="$(find "$dir" -type f \( -name "PaperPull-$VERSION-setup.exe" -o -name "PaperPull-$VERSION.zip" \
            -o -name "PaperPull-$VERSION-*.dmg" \) 2>/dev/null)"
  [ -n "$files" ] || { echo "$name brought no file to publish" >&2; return 1; }
  cat /dev/null > "$WORK/flat/.sums"
  while IFS= read -r sums; do
    [ -n "$sums" ] && tr -d '\r' < "$sums" >> "$WORK/flat/.sums"
  done <<SUMSLIST
$(find "$dir" -type f -name "SHA256SUMS.txt")
SUMSLIST
  while IFS= read -r f; do
    base="$(basename "$f")"
    line="$(awk -v n="$base" '$NF == n || $NF == "*" n {print; exit}' "$WORK/flat/.sums")"
    [ -n "$line" ] || { echo "$base has no checksum from the $name run's own SHA256SUMS.txt" >&2; return 1; }
    lines="$lines$line"$'\n'
  done <<FILES
$files
FILES
  printf '%s' "$lines" > "$WORK/flat/.sums"
  (cd "$WORK/flat" && sha256sum -c .sums) || { echo "$name's files do not match its checksums" >&2; return 1; }
  rm -f "$WORK/flat/.sums"
}
PLATFORMS=("${PACKAGES[@]}")
[ "$WINDOWS" = 1 ] && PLATFORMS=("Windows package" "${PLATFORMS[@]}")
for name in "${PLATFORMS[@]}"; do
  check_platform "$name" || { echo "stopped before publishing $TAG" >&2; exit 1; }
done

# PaperPull Server has no package. Its image goes to the container registry
# from the Server image workflow, and a person needs compose.yaml and the
# security profile beside it, taken here from the tag itself.
"$PY" "$ASSETS_PY" kit "$VERSION" "$(pypath "$WORK/flat")" >/dev/null

# Every file the release carries, named one by one, in the order the Assets
# list shows them. A run can succeed and still leave one out, and the notes
# name every file, so one that did not come down stops the release here,
# by name, rather than letting it go out without it.
NAMES="$("$PY" "$ASSETS_PY" assets "$VERSION" "$(pypath "$WORK/flat")" | tr -d '\r')" \
  || { echo "stopped before publishing $TAG" >&2; exit 1; }

# Each file goes up as path#label, and the label is what the Assets list
# shows, what the file is for and then its name.
ASSETS=()
while IFS= read -r name; do
  [ -n "$name" ] || continue
  label="$("$PY" "$ASSETS_PY" label "$name" "$VERSION" | tr -d '\r')"
  ASSETS+=("$(winpath "$WORK/flat/$name")#$label")
done <<NAMESLIST
$NAMES
NAMESLIST
[ "${#ASSETS[@]}" -gt 0 ] || { echo "nothing to upload from $WORK/flat" >&2; exit 1; }
ls -1 "$WORK/flat"

# The notes as written, ending with what each download is for.
"$PY" "$ASSETS_PY" notes "$VERSION" "$(pypath "$NOTES")" "$(pypath "$WORK/notes.md")"

if [ -n "$UBUNTU_RUN" ]; then
  printf '\nUbuntu build and checksum from the [build run](https://github.com/rheeloaded/paperpull/actions/runs/%s/attempts/%s) for this [source commit](https://github.com/rheeloaded/paperpull/tree/%s).\n' \
    "$UBUNTU_RUN" "$UBUNTU_ATTEMPT" "$SHA" >> "$WORK/notes.md"
  if "$GH" release view "$TAG" >/dev/null 2>&1; then
    echo "$TAG already has a release. The existing assets were left in place." >&2
    exit 1
  fi
  "$GH" release create "$TAG" --title "PaperPull $VERSION" --notes-file "$(winpath "$WORK/notes.md")" \
    ${EXTRA[@]+"${EXTRA[@]}"} --draft --verify-tag "${ASSETS[@]}"
  endpoint="$("$GH" release view "$TAG" --json apiUrl --jq .apiUrl | tr -d '\r')"
  case "$endpoint" in
    https://api.github.com/repos/*/releases/[0-9]*) ;;
    *) echo "could not identify the draft release. It remains a draft." >&2; exit 1 ;;
  esac
  "$GH" api "${endpoint#https://api.github.com/}" |
    "$PY" "$ASSETS_PY" verify-release "$VERSION" "$UBUNTU_DIGEST" draft
  if [ "$DRAFT" = 1 ]; then
    echo "$TAG is a verified draft."
    exit 0
  fi
  "$GH" release edit "$TAG" --draft=false
  "$GH" api "${endpoint#https://api.github.com/}" | "$PY" "$ASSETS_PY" verify-release "$VERSION" "$UBUNTU_DIGEST" public
else
  echo "publishing $TAG ..."
  "$GH" release create "$TAG" --title "PaperPull $VERSION" --notes-file "$(winpath "$WORK/notes.md")" \
    ${EXTRA[@]+"${EXTRA[@]}"} "${ASSETS[@]}"
fi
"$GH" release view "$TAG" --json isDraft,isPrerelease,assets \
  --jq '{draft: .isDraft, prerelease: .isPrerelease, assets: [.assets[] | "\(.name) shown as \(.label)"]}'
rm -rf "$WORK"
echo "done. https://github.com/rheeloaded/paperpull/releases/tag/$TAG"
echo "the Server image workflow now builds, checks and publishes ghcr.io/rheeloaded/paperpull-server:$VERSION, see"
echo "  \"$GH\" run list --workflow \"Server image\" --event release --limit 1"
