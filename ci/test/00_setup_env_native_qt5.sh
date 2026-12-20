#!/usr/bin/env bash
#
# Copyright (c) 2019-present The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.

export LC_ALL=C.UTF-8

export CONTAINER_NAME=ci_native_qt5
export CI_IMAGE_NAME_TAG="docker.io/ubuntu:22.04"
# Use minimum supported python3.9 (or best-effort 3.10) and gcc-9, see doc/dependencies.md
# arg: the functional tests compute argentum's scrypt proof of work with digibyte_scrypt. python3-dev is
# there for the case that pip has to build it from source.
export PACKAGES="gcc-9 g++-9 python3-zmq python3-pip python3-dev qtbase5-dev qttools5-dev-tools libdbus-1-dev libharfbuzz-dev"
export PIP_PACKAGES="digibyte_scrypt"
export DEP_OPTS="NO_QT=1 NO_UPNP=1 NO_NATPMP=1 DEBUG=1 ALLOW_HOST_PACKAGES=1 CC=gcc-9 CXX=g++-9"
export TEST_RUNNER_EXTRA="--previous-releases --coverage --extended --exclude feature_dbcrash"  # Run extended tests so that coverage does not fail, but exclude the very slow dbcrash
export RUN_UNIT_TESTS_SEQUENTIAL="true"
export RUN_UNIT_TESTS="false"
export GOAL="install"
export NO_WERROR=1  # -Werror=maybe-uninitialized
export DOWNLOAD_PREVIOUS_RELEASES="true"
export DIGIBYTE_CONFIG="--enable-zmq --with-libs=no --with-gui=qt5 --enable-reduce-exports --enable-debug \
CFLAGS=\"-g0 -O2 -funsigned-char\" CPPFLAGS='-DBOOST_MULTI_INDEX_ENABLE_SAFE_MODE' CXXFLAGS=\"-g0 -O2 -funsigned-char\""
