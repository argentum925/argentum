#!/usr/bin/env bash
#
# Copyright (c) 2019-present The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.

export LC_ALL=C.UTF-8

export CONTAINER_NAME=ci_native_nowallet_libdigibytekernel
export CI_IMAGE_NAME_TAG="docker.io/ubuntu:22.04"
# Use minimum supported python3.9 (or best-effort 3.10) and clang-10 (or best-effort clang-11), see doc/dependencies.md
# arg: the functional tests compute argentum's scrypt proof of work with digibyte_scrypt. python3-dev is
# there for the case that pip has to build it from source.
export PACKAGES="python3-zmq python3-pip python3-dev clang-11 llvm-11 libc++abi-11-dev libc++-11-dev"
export PIP_PACKAGES="digibyte_scrypt"
export DEP_OPTS="NO_WALLET=1 CC=clang-11 CXX='clang++-11 -stdlib=libc++'"
export GOAL="install"
export DIGIBYTE_CONFIG="--enable-reduce-exports --enable-experimental-util-chainstate --with-experimental-kernel-lib --enable-shared"
