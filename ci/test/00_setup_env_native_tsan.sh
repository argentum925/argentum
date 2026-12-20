#!/usr/bin/env bash
#
# Copyright (c) 2019-present The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.

export LC_ALL=C.UTF-8

export CONTAINER_NAME=ci_native_tsan
export CI_IMAGE_NAME_TAG="docker.io/ubuntu:24.04"
# arg: the functional tests compute argentum's scrypt proof of work with digibyte_scrypt. python3-dev is
# there for the case that pip has to build it from source. Ubuntu 24.04 marks its Python as externally
# managed, so pip installs there only with --break-system-packages (as in 00_setup_env_mac_native.sh).
export PACKAGES="clang-17 llvm-17 libclang-rt-17-dev libc++abi-17-dev libc++-17-dev python3-zmq python3-pip python3-dev"
export PIP_PACKAGES="--break-system-packages digibyte_scrypt"
export DEP_OPTS="CC=clang-17 CXX='clang++-17 -stdlib=libc++'"
export GOAL="install"
export DIGIBYTE_CONFIG="--enable-zmq CPPFLAGS='-DARENA_DEBUG -DDEBUG_LOCKORDER -DDEBUG_LOCKCONTENTION' CXXFLAGS='-g' --with-sanitizers=thread"
