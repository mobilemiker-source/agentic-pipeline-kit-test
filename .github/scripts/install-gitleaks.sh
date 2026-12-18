#!/usr/bin/env bash
# Install the gitleaks command-line scanner (MIT licence) at a pinned version, after checking its checksum.
#
# This uses the CLI, not the gitleaks-action wrapper: the wrapper needs a paid or free licence key
# for repositories owned by an organization; the CLI does not.
#
# Checked on 5 December 2026 against the real release 8.30.1: the file names below
# (gitleaks_<version>_linux_x64.tar.gz and gitleaks_<version>_checksums.txt) exist and this script
# installed it. Not yet run on a GitHub runner. If a later release renames the files, this script
# stops with a clear message.
#
# Environment: GITLEAKS_VERSION, for example 8.xx.y, no leading "v" (a repository variable; a person chooses it).
set -euo pipefail

version="${GITLEAKS_VERSION:-}"
if [ -z "$version" ]; then
  echo "::error::Set the repository variable GITLEAKS_VERSION to the gitleaks release you have chosen (for example 8.xx.y, no leading v). The secret-scan check stays red until you do."
  exit 1
fi
case "$version" in
  [0-9]*.[0-9]*.[0-9]*) ;;
  *) echo "::error::GITLEAKS_VERSION must look like 8.xx.y (no leading v). Got: $version"; exit 1 ;;
esac

base="https://github.com/gitleaks/gitleaks/releases/download/v${version}"
tarball="gitleaks_${version}_linux_x64.tar.gz"
sums="gitleaks_${version}_checksums.txt"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

curl -fsSL --retry 3 -o "$work/$tarball" "$base/$tarball" || { echo "::error::Could not download $base/$tarball. Check GITLEAKS_VERSION and the release's file names."; exit 1; }
curl -fsSL --retry 3 -o "$work/$sums" "$base/$sums" || { echo "::error::Could not download $base/$sums."; exit 1; }

expected="$(grep " ${tarball}\$" "$work/$sums" | awk '{print $1}' || true)"
if [ -z "$expected" ]; then
  echo "::error::No checksum for $tarball in $sums."
  exit 1
fi
actual="$(sha256sum "$work/$tarball" | awk '{print $1}')"
if [ "$expected" != "$actual" ]; then
  echo "::error::Checksum mismatch for $tarball. Refusing to install."
  exit 1
fi

mkdir -p "$HOME/.local/bin"
tar -xzf "$work/$tarball" -C "$work" gitleaks
install -m 0755 "$work/gitleaks" "$HOME/.local/bin/gitleaks"
if [ -n "${GITHUB_PATH:-}" ]; then echo "$HOME/.local/bin" >> "$GITHUB_PATH"; fi
"$HOME/.local/bin/gitleaks" version
