#!/bin/sh
# Copyright (c) 2017-2019 The Bitcoin Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.

# Install libdb 5.1.29 (Berkeley DB), the backend of every legacy argentum
# wallet.dat. Distributions ship 5.3 or later, which cannot open those wallets,
# so build 5.1.29 from source and point configure at it. A depends build
# compiles the same version automatically and needs none of this.

export LC_ALL=C
set -e

if [ -z "${1}" ]; then
  echo "Usage: $0 <base-dir> [<extra-bdb-configure-flag> ...]"
  echo
  echo "Must specify a single argument: the directory in which db5 will be built."
  echo "This is probably \`pwd\` if you're at the root of the argentum repository."
  exit 1
fi

expand_path() {
  cd "${1}" && pwd -P
}

BDB_PREFIX="$(expand_path ${1})/db5"; shift;
BDB_VERSION='db-5.1.29.NC'
BDB_HASH='08238e59736d1aacdd47cfb8e68684c695516c37f4fbe1b8267dde58dc3a576c'
BDB_URL="https://download.oracle.com/berkeley-db/${BDB_VERSION}.tar.gz"

check_exists() {
  command -v "$1" >/dev/null
}

sha256_check() {
  # Args: <sha256_hash> <filename>
  #
  if check_exists sha256sum; then
    echo "${1}  ${2}" | sha256sum -c
  elif check_exists sha256; then
    if [ "$(uname)" = "FreeBSD" ]; then
      sha256 -c "${1}" "${2}"
    else
      echo "${1}  ${2}" | sha256 -c
    fi
  else
    echo "${1}  ${2}" | shasum -a 256 -c
  fi
}

fetch_once() {
  # Args: <url> <filename>
  #
  # It's acceptable that we don't require SSL here because we manually verify
  # content hashes below.
  #
  # --location: savannah.gnu.org answers the config.guess/config.sub URLs with a 301,
  # and without it curl writes the redirect page instead of the file.
  # --fail: without it an HTTP error page is written as the file, so a server-side
  # failure surfaces as a confusing hash mismatch instead of a download error.
  if check_exists curl; then
    curl --insecure --location --fail --retry 5 "${1}" -o "${2}"
  else
    wget --no-check-certificate "${1}" -O "${2}"
  fi
}

http_get() {
  # Args: <urls> <filename> <sha256_hash>
  #
  # <urls> may hold several space-separated URLs, tried in order within each
  # attempt: the sha256 pin is the only authority on content, so a mirror is as
  # good as the primary whenever the bytes match.
  #
  # Retries on a hash mismatch as well as on a transport error: savannah's gitweb
  # intermittently serves "404 - No such project" for a valid path, and curl does not
  # retry a 404. Three attempts over every URL, then give up loudly.
  if [ -f "${2}" ]; then
    echo "File ${2} already exists; not downloading again"
    sha256_check "${3}" "${2}"
    return
  fi

  _attempt=1
  while [ "${_attempt}" -le 3 ]; do
    # shellcheck disable=SC2086
    for _url in ${1}; do
      rm -f "${2}"
      if fetch_once "${_url}" "${2}" && sha256_check "${3}" "${2}"; then
        return
      fi
      echo "Attempt ${_attempt} to fetch ${2} from ${_url} failed; trying next source..." >&2
    done
    _attempt=$((_attempt + 1))
    sleep 2
  done

  echo "ERROR: could not fetch a hash-matching ${2} after 3 attempts over: ${1}" >&2
  exit 1
}

mkdir -p "${BDB_PREFIX}"
http_get "${BDB_URL}" "${BDB_VERSION}.tar.gz" "${BDB_HASH}"
tar -xzf ${BDB_VERSION}.tar.gz -C "$BDB_PREFIX"
cd "${BDB_PREFIX}/${BDB_VERSION}/"

# BDB 5.1.29 defines a static function __atomic_compare_exchange, which collides with the
# GCC/Clang builtin of that name (reserved since GCC 4.7). Rename it and its macro call
# site. This is the same fix depends applies (patches/bdb/bdb_5.1.29_atomic.patch), and the
# same one upstream applies to 4.8, adapted to 5.1.29's src/dbinc/atomic.h layout.
patch --ignore-whitespace -p1 << 'EOF'
--- a/src/dbinc/atomic.h
+++ b/src/dbinc/atomic.h
@@ -144,7 +144,7 @@
 #define	atomic_inc(env, p)	__atomic_inc(p)
 #define	atomic_dec(env, p)	__atomic_dec(p)
 #define	atomic_compare_exchange(env, p, o, n)	\
-	__atomic_compare_exchange((p), (o), (n))
+	__atomic_compare_exchange_db((p), (o), (n))
 static inline int __atomic_inc(db_atomic_t *p)
 {
 	int	temp;
@@ -176,7 +176,7 @@
  * http://gcc.gnu.org/onlinedocs/gcc-4.1.0/gcc/Atomic-Builtins.html
  * which configure could be changed to use.
  */
-static inline int __atomic_compare_exchange(
+static inline int __atomic_compare_exchange_db(
 	db_atomic_t *p, atomic_value_t oldval, atomic_value_t newval)
 {
 	atomic_value_t was;
EOF

# The packaged config.guess and config.sub predate every current platform triplet and
# make configure fail outright on newer hosts. Replace them with modern versions.
#
# Savannah's gitweb rate-limits aggressively and can be unreachable for hours at a
# time, so each file also names a mirror: the gnulib tree carries the byte-identical
# blobs (gnulib syncs them from config.git), and the sha256 pins above each fetch are
# the only authority on content, so the source host is immaterial.
CONFIG_GUESS_URL='https://git.savannah.gnu.org/gitweb/?p=config.git;a=blob_plain;f=config.guess;hb=4550d2f15b3a7ce2451c1f29500b9339430c877f'
CONFIG_GUESS_URL_MIRROR='https://raw.githubusercontent.com/coreutils/gnulib/83f83c91604e1272cb4fe0bf707081ca7a8905a5/build-aux/config.guess'
CONFIG_GUESS_HASH='c8f530e01840719871748a8071113435bdfdf75b74c57e78e47898edea8754ae'
CONFIG_SUB_URL='https://git.savannah.gnu.org/gitweb/?p=config.git;a=blob_plain;f=config.sub;hb=4550d2f15b3a7ce2451c1f29500b9339430c877f'
CONFIG_SUB_URL_MIRROR='https://raw.githubusercontent.com/coreutils/gnulib/83f83c91604e1272cb4fe0bf707081ca7a8905a5/build-aux/config.sub'
CONFIG_SUB_HASH='3969f7d5f6967ccc6f792401b8ef3916a1d1b1d0f0de5a4e354c95addb8b800e'

rm -f "dist/config.guess"
rm -f "dist/config.sub"

http_get "${CONFIG_GUESS_URL} ${CONFIG_GUESS_URL_MIRROR}" dist/config.guess "${CONFIG_GUESS_HASH}"
http_get "${CONFIG_SUB_URL} ${CONFIG_SUB_URL_MIRROR}" dist/config.sub "${CONFIG_SUB_HASH}"
chmod +x dist/config.guess dist/config.sub

cd build_unix/

# BDB's configure tests are old C that recent compilers reject as errors. These are the flags
# depends/packages/bdb.mk uses. They go in CPPFLAGS because setting CFLAGS would drop BDB's
# default optimization.
CPPFLAGS="${CPPFLAGS:-} -Wno-error=implicit-function-declaration -Wno-error=format-security -Wno-error=implicit-int" \
"${BDB_PREFIX}/${BDB_VERSION}/dist/configure" \
  --enable-cxx --disable-shared --disable-replication --with-pic --prefix="${BDB_PREFIX}" \
  "${@}"

make install

echo
echo "db5 (5.1.29) build complete."
echo
# shellcheck disable=SC2016
echo 'When compiling argentumd, run `./configure` in the following way:'
echo
echo "  export BDB_PREFIX='${BDB_PREFIX}'"
# shellcheck disable=SC2016
echo '  ./configure --with-bdb BDB_LIBS="-L${BDB_PREFIX}/lib -ldb_cxx-5.1" BDB_CFLAGS="-I${BDB_PREFIX}/include" ...'
echo
echo 'No --with-incompatible-bdb is needed: 5.1.29 is argentum'"'"'s native version.'
