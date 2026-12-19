#!/usr/bin/env bash
#
# Copyright (c) 2020-2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.

export LC_ALL=C.UTF-8

# arg: this tree took this job from Core as a 32-bit build (00_setup_env_i686_multiprocess.sh,
# HOST=i686-pc-linux-gnu, clang -m32). argentum cannot be built for a 32-bit host: src/crypto/haraka.h stops
# the build on purpose, because VerusHash needs a 64-bit u64. So the job runs on the 64-bit build machine,
# and keeps its multiprocess and --v2transport coverage.
export CONTAINER_NAME=ci_native_multiprocess
export CI_IMAGE_NAME_TAG="docker.io/amd64/ubuntu:22.04"
# arg: the functional tests compute argentum's scrypt proof of work with digibyte_scrypt. python3-dev is
# there for the case that pip has to build it from source.
export PACKAGES="cmake llvm clang python3-pip python3-dev"
export PIP_PACKAGES="digibyte_scrypt"
export DEP_OPTS="DEBUG=1 MULTIPROCESS=1"
export GOAL="install"
export TEST_RUNNER_EXTRA="--v2transport"
export DIGIBYTE_CONFIG="--enable-debug CC=clang CXX=clang++ CPPFLAGS='-DBOOST_MULTI_INDEX_ENABLE_SAFE_MODE'"
export TEST_RUNNER_ENV="DIGIBYTED=argentum-node"
