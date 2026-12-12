#!/bin/sh
set -eu

build_only=0
case "${1:-}" in
    '') ;;
    --build-only) build_only=1 ;;
    *) echo 'Usage: sh devtools/build_remote_hardware.sh [--build-only]' >&2; exit 2 ;;
esac
 test "$#" -le 1 || exit 2
cd "$(dirname "$0")/.."

needs_install=0
for tool in cmake ninja pkg-config; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        needs_install=1
    fi
done
for header in /usr/include/libbladeRF.h /usr/include/libhackrf/hackrf.h /usr/include/fftw3.h; do
    if [ ! -f "$header" ]; then
        needs_install=1
    fi
done
if test "$needs_install" -eq 1; then
    if ! command -v apt-get >/dev/null 2>&1; then
        echo 'This build helper requires Debian/Ubuntu apt-get.' >&2
        exit 1
    fi
    packages='build-essential cmake ninja-build pkg-config libusb-1.0-0-dev libbladerf-dev libhackrf-dev libfftw3-dev'
    if test "$(id -u)" -eq 0; then
        apt-get update
        DEBIAN_FRONTEND=noninteractive apt-get install -y $packages
    else
        if ! command -v sudo >/dev/null 2>&1; then
            echo 'Install dependencies as root or install sudo first.' >&2
            exit 1
        fi
        sudo apt-get update
        sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y $packages
    fi
fi

for tool in cmake ninja pkg-config; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Required build tool is still missing: $tool" >&2
        exit 1
    fi
done
for header in /usr/include/libbladeRF.h /usr/include/libhackrf/hackrf.h /usr/include/fftw3.h; do
    if [ ! -f "$header" ]; then
        echo "Required hardware development header is still missing: $header" >&2
        exit 1
    fi
done
if ! pkg-config --exists fftw3; then
    echo 'Required FFTW3 development files are still missing.' >&2
    exit 1
fi

BUILD_DIR=${BUILD_DIR:-build-remote-hardware}
JOBS=${JOBS:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)}
cmake -S "$PWD" -B "$BUILD_DIR" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DSCANNER_ENABLE_STUB_SDR=OFF \
    -DSCANNER_ENABLE_PERF=ON \
    -DBUILD_TESTING=$([ "$build_only" -eq 0 ] && echo ON || echo OFF)

for backend in BLADERF HACKRF; do
    if grep -q "^SCANNER_${backend}_LIBRARY:FILEPATH=.*NOTFOUND" "$BUILD_DIR/CMakeCache.txt"; then
        echo "CMake could not find the ${backend} library; install its development package." >&2
        exit 1
    fi
done

if test "$build_only" -eq 0; then
    cmake --build "$BUILD_DIR" --parallel "$JOBS"
    ctest --test-dir "$BUILD_DIR" --output-on-failure
else
    cmake --build "$BUILD_DIR" --parallel "$JOBS" --target scanner_node scanner_sweep_benchmark
fi

printf 'Hardware build complete:\n  %s/scanner_node\n  %s/scanner_sweep_benchmark\n' \
    "$BUILD_DIR" "$BUILD_DIR"
if test "$build_only" -eq 1; then
    echo 'WARNING: hardware runtime checks and CTest targets skipped (--build-only).'
else
    echo 'Hardware build and CTest suite passed.'
fi
