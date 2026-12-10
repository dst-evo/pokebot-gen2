#!/bin/sh
# Builds libmgba-py (the Python bindings for mGBA 0.10.2) on a Raspberry Pi and puts it
# in this bot's mgba/ folder. libmgba-py has no prebuilt release for ARM Linux.
#
# It needs no root: cmake comes from pip, the Python headers are unpacked from the
# Debian package (apt-get download), and mGBA is linked in statically, without any
# optional libraries (no GUI, ffmpeg, png, zip ...), which the bot does not use.
#
# Run it as your normal user:   ./pi/build-libmgba.sh
# It takes about 15-20 minutes on a Pi 3. Logs go to ~/libmgba-build/*.log.
set -e
TARGET=$(cd "$(dirname "$0")/.." && pwd)/mgba
PYVER=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
ARCH=$(dpkg-architecture -qDEB_HOST_MULTIARCH 2>/dev/null || echo aarch64-linux-gnu)
B=$HOME/libmgba-build
mkdir -p "$B" && cd "$B"
[ -d libmgba-py ] || git clone -q https://github.com/hanzi/libmgba-py.git
cd libmgba-py
[ -d mgba-src ] || git clone -q --depth 1 --branch 0.10.2 https://github.com/mgba-emu/mgba.git mgba-src
[ -x "$B/venv/bin/python" ] || python3 -m venv "$B/venv"
# mGBA 0.10.2's CMake files are too old for cmake 4.
"$B/venv/bin/pip" install -q --disable-pip-version-check "cmake<4" cffi pycparser setuptools
export PATH="$B/venv/bin:$PATH"
if [ ! -d "$B/pyhdr" ]; then
  (cd "$B" && apt-get download -q "libpython$PYVER-dev" && dpkg-deb -x libpython"$PYVER"-dev_*.deb pyhdr)
fi
# GCC 14 rejects a harmless va_list pointer mismatch in the generated bindings.
export CFLAGS="-Wno-error=incompatible-pointer-types -I$B/pyhdr/usr/include -I$B/pyhdr/usr/include/python$PYVER -I$B/pyhdr/usr/include/$ARCH/python$PYVER"
# libmgba-py's own Linux build assumes mGBA's Docker image; use the local mgba-src like on macOS.
sed -i 's/("Windows", "Darwin")/("Windows", "Darwin", "Linux")/' _config.py
# The bindings declare mGBA's e-Reader card scanner, which mGBA only builds with ffmpeg.
# The bot never uses it, so stub it out. Also link libm explicitly.
cat > ereader-stubs.c <<'EOF'
#include <stdbool.h>
#include <stddef.h>
struct EReaderScan;
struct EReaderScan* EReaderScanLoadImage(const void* p, unsigned w, unsigned h, unsigned s) { return NULL; }
struct EReaderScan* EReaderScanLoadImageA(const void* p, unsigned w, unsigned h, unsigned s) { return NULL; }
struct EReaderScan* EReaderScanLoadImage8(const void* p, unsigned w, unsigned h, unsigned s) { return NULL; }
void EReaderScanDestroy(struct EReaderScan* scan) {}
bool EReaderScanCard(struct EReaderScan* scan) { return false; }
void EReaderScanOutputBitmap(const struct EReaderScan* scan, void* output, size_t stride) {}
bool EReaderScanSaveRaw(const struct EReaderScan* scan, const char* filename, bool strict) { return false; }
EOF
grep -q ereader-stubs.c _builder.py || \
  sed -i 's|    path_to_libmgba_py / "sio.c",|    path_to_libmgba_py / "sio.c",\n    path_to_libmgba_py / "ereader-stubs.c",|' _builder.py
sed -i 's/libraries=\["mgba"\]/libraries=["mgba", "m"]/' _builder.py
mkdir -p mgba-src/build && cd mgba-src/build
echo "Configuring mGBA ..."
cmake .. -DCMAKE_BUILD_TYPE=Release -DBUILD_STATIC=ON -DBUILD_SHARED=OFF \
  -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DBUILD_QT=OFF -DBUILD_SDL=OFF -DBUILD_GL=OFF \
  -DBUILD_GLES2=OFF -DBUILD_GLES3=OFF -DUSE_FFMPEG=OFF -DUSE_ZLIB=OFF -DUSE_PNG=OFF \
  -DUSE_LIBZIP=OFF -DUSE_MINIZIP=OFF -DUSE_SQLITE3=OFF -DUSE_ELF=OFF -DUSE_LZMA=OFF \
  -DUSE_EDITLINE=OFF -DUSE_EPOXY=OFF -DUSE_DISCORD_RPC=OFF -DUSE_LUA=OFF -DUSE_JSON_C=OFF \
  -DENABLE_SCRIPTING=OFF -DBUILD_UPDATER=OFF -DSKIP_GIT=ON > "$B/cmake.log"
echo "Compiling mGBA ..."
make -j3 mgba > "$B/make.log" 2>&1
cd ../..
echo "Building the Python bindings ..."
rm -rf build/pi
python setup.py build --build-lib build/pi > "$B/setup.log" 2>&1
rm -rf "$TARGET"
cp -r build/pi/mgba "$TARGET"
echo "Done: libmgba-py is in $TARGET"
