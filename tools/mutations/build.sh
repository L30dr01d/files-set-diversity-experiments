#!/usr/bin/env bash
# Ubuntu 24.04 amd64. Keep the toolchain installation separate from building.
set -euo pipefail

if [[ $1 == install ]]; then
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    cd "$tmp"
    url=https://github.com/mull-project/mull/releases/download/0.39.1
    curl -fsSL --retry 3 "$url/Mull-0.39.1-ubuntu-amd64-24.04.deb" -o runner.deb
    curl -fsSL --retry 3 "$url/Mull-18-0.39.1-LLVM-18.1.3-ubuntu-amd64-24.04.deb" -o plugin.deb
    sha256sum --check <<'HASHES'
5a39de65f8e78b93cc9f15fce7b24583af1dd14d84f5b41baf742cc556149617  runner.deb
e321b42d481c4b5e0652416dde78b5c02bf34751e5bb2719c8fc00a2b7e68928  plugin.deb
HASHES
    sudo apt-get update
    sudo apt-get install -y git build-essential autoconf flex bison perl libfl-dev zlib1g-dev \
        clang-18 llvm-18 libclang-rt-18-dev ./runner.deb ./plugin.deb
    exit
fi

# Build only the analyzer. The uninstalled wrapper locates include/ relative to bin/.
prefix=$1
revision=$2
flags=$3
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
set -x
git init -q
git fetch --depth=1 https://github.com/verilator/verilator.git "$revision"
git checkout -q --detach FETCH_HEAD
test "$(git rev-parse HEAD)" = "$revision"
autoconf
CC=clang-18 CXX=clang++-18 ./configure --prefix="$prefix"
make -C src -j2 opt VL_NOOPT=1 CXXFLAGS="$flags" LDFLAGS=-fprofile-instr-generate
mkdir -p "$prefix/bin"
cp -R include "$prefix/"
cp bin/verilator bin/verilator_bin "$prefix/bin/"
