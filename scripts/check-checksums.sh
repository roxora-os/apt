#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
# Copyright (c) 2026 Ga Hing Woo <gahing@gahingwoo.com>
#
# Check the signed checksums of Roxora's releases in a repository directory
# (scripts/checksums.py), as a user checks a download.
#
#   scripts/check-checksums.sh <repository directory> <keyring.gpg>
#
# Every tag of checksums/index.txt has SHA256SUMS and SHA256SUMS.asc, and
# the signature verifies with <keyring.gpg>: with each of gpgv and Sequoia's
# sqv that is installed (at least one; the check containers of Ubuntu 26.10
# have only sqv, those of 24.04 and 26.04 only gpgv). A copy of
# SHA256SUMS with one byte added must fail both. There is no other
# directory under checksums/, and at least one tag.

set -euo pipefail

dir="${1:?usage: $0 <repository directory> <keyring.gpg>}"
keyring="${2:?usage: $0 <repository directory> <keyring.gpg>}"
index="${dir}/checksums/index.txt"

[[ -f "${index}" ]] || {
	echo "check-checksums.sh: no ${index}" >&2
	exit 1
}
mapfile -t tags < "${index}"
[[ ${#tags[@]} -gt 0 ]] || {
	echo "check-checksums.sh: ${index} lists no release" >&2
	exit 1
}
listed="$(printf '%s\n' "${tags[@]}" | sort)"
present="$(find "${dir}/checksums" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort)"
[[ "${listed}" == "${present}" ]] || {
	echo "check-checksums.sh: index.txt lists ${listed//$'\n'/ }, the directories are ${present//$'\n'/ }" >&2
	exit 1
}

verifiers=()
for v in gpgv sqv; do
	if command -v "${v}" > /dev/null; then
		verifiers+=("${v}")
		"${v}" --version | sed -n 1p
	fi
done
[[ ${#verifiers[@]} -gt 0 ]] || {
	echo "check-checksums.sh: neither gpgv nor sqv is installed" >&2
	exit 1
}

verify() { # <verifier> <signature> <file>
	case "$1" in
		gpgv) gpgv --keyring "${keyring}" "$2" "$3" ;;
		sqv) sqv --keyring "${keyring}" "$2" "$3" ;;
	esac
}

tmp="$(mktemp -d)"
for tag in "${tags[@]}"; do
	[[ "${tag}" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
		echo "check-checksums.sh: ${tag} is not a release tag" >&2
		exit 1
	}
	sums="${dir}/checksums/${tag}/SHA256SUMS"
	sig="${sums}.asc"
	for f in "${sums}" "${sig}"; do
		[[ -s "${f}" ]] || {
			echo "check-checksums.sh: ${f} is missing" >&2
			exit 1
		}
	done
	head -1 "${sig}" | grep -qx -e '-----BEGIN PGP SIGNATURE-----' || {
		echo "check-checksums.sh: ${sig} is not an ASCII-armored signature" >&2
		exit 1
	}
	cp "${sums}" "${tmp}/tampered"
	printf ' ' >> "${tmp}/tampered"
	for v in "${verifiers[@]}"; do
		if ! verify "${v}" "${sig}" "${sums}" > "${tmp}/log" 2>&1; then
			cat "${tmp}/log"
			echo "check-checksums.sh: ${v}: ${sig} does not verify" >&2
			exit 1
		fi
		if verify "${v}" "${sig}" "${tmp}/tampered" > /dev/null 2>&1; then
			echo "check-checksums.sh: ${v}: ${sig} verifies a changed SHA256SUMS" >&2
			exit 1
		fi
		echo "${tag}: ${v}: good signature, $(wc -l < "${sums}") lines; a changed copy is refused"
	done
done
rm -rf "${tmp}"
