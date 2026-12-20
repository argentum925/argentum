#!/usr/bin/env bash
#
# Copyright (c) 2019-present The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.

export LC_ALL=C.UTF-8

export CI_IMAGE_NAME_TAG="docker.io/ubuntu:24.04"

# Only install BCC tracing packages in CI. Container has to match the host for BCC to work.
if [[ "${INSTALL_BCC_TRACING_TOOLS}" == "true" ]]; then
  # Required for USDT functional tests to run
  BPFCC_PACKAGE="bpfcc-tools linux-headers-$(uname --kernel-release)"
  export CI_CONTAINER_CAP="--privileged -v /sys/kernel:/sys/kernel:rw"
else
  BPFCC_PACKAGE=""
  export CI_CONTAINER_CAP="--cap-add SYS_PTRACE"  # If run with (ASan + LSan), the container needs access to ptrace (https://github.com/google/sanitizers/issues/764)
fi

export CONTAINER_NAME=ci_native_asan
# arg: the functional tests compute argentum's scrypt proof of work with digibyte_scrypt. python3-dev is
# there for the case that pip has to build it from source. Ubuntu 24.04 marks its Python as externally
# managed, so pip installs there only with --break-system-packages (as in 00_setup_env_mac_native.sh).
export PACKAGES="systemtap-sdt-dev clang-17 llvm-17 libclang-rt-17-dev python3-zmq python3-pip python3-dev qtbase5-dev qttools5-dev-tools libevent-dev libboost-dev libminiupnpc-dev libnatpmp-dev libzmq3-dev libqrencode-dev libsqlite3-dev ${BPFCC_PACKAGE}"
export PIP_PACKAGES="--break-system-packages digibyte_scrypt"
export NO_DEPENDS=1
export BUILD_BDB_5129=true
export BDB_CONFIGURE_EXTRA="CC=clang-17 CXX=clang++-17"
export GOAL="install"
export DIGIBYTE_CONFIG="--enable-c++20 --enable-usdt --enable-zmq --with-bdb BDB_CFLAGS=-I${BASE_ROOT_DIR}/db5/include BDB_LIBS='-L${BASE_ROOT_DIR}/db5/lib -ldb_cxx-5.1' --with-gui=qt5 \
CPPFLAGS='-DARENA_DEBUG -DDEBUG_LOCKORDER' \
--with-sanitizers=address,float-divide-by-zero,integer,undefined \
CC='clang-17 -ftrivial-auto-var-init=pattern' CXX='clang++-17 -ftrivial-auto-var-init=pattern'"
