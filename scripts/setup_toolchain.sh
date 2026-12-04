#!/usr/bin/env bash
# Builds everything needed to run the PLC program headless (Linux / WSL / Docker):
#   1. matiec (the IEC 61131-3 compiler OpenPLC uses)        -> .matiec/
#   2. a headless OpenPLC v3 runtime with plc/line_control.st -> .openplc-core/core/openplc
# Needs: git g++ make autoconf automake libtool bison flex libmodbus-dev pkg-config
# (Debian/Ubuntu: sudo apt install build-essential git autoconf automake libtool bison flex libmodbus-dev pkg-config)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MATIEC_DIR="${MATIEC_DIR:-$ROOT/.matiec}"
WORK="${OPENPLC_WORK:-$ROOT/.openplc-core}"
ST="$ROOT/plc/line_control.st"

step() { printf '\n==> %s\n' "$*"; }

# ---------------------------------------------------------------- matiec
if [ ! -x "$MATIEC_DIR/iec2c" ]; then
  step "building matiec"
  rm -rf "$MATIEC_DIR"
  git clone --depth 1 https://github.com/thiagoralves/matiec.git "$MATIEC_DIR"
  (cd "$MATIEC_DIR" && autoreconf -i >/dev/null 2>&1 && ./configure >/dev/null && make -j"$(nproc)" >/dev/null)
fi
[ -x "$MATIEC_DIR/iec2c" ] || { echo "matiec build failed"; exit 1; }

# ---------------------------------------------------------------- OpenPLC sources
SRC="$WORK/OpenPLC_v3"
if [ ! -d "$SRC" ]; then
  step "fetching OpenPLC v3"
  mkdir -p "$WORK"
  git clone --depth 1 https://github.com/thiagoralves/OpenPLC_v3.git "$SRC"
fi

# ---------------------------------------------------------------- compile the ST program
BUILD="$WORK/core"
step "compiling $ST"
rm -rf "$BUILD" "$WORK/gen"
mkdir -p "$BUILD" "$WORK/gen"
(cd "$WORK/gen" && "$MATIEC_DIR/iec2c" -f -l -p -r -R -a -I "$MATIEC_DIR/lib" "$ST")

# ---------------------------------------------------------------- assemble the runtime
step "building the headless OpenPLC runtime"
cp -r "$SRC/webserver/core/." "$BUILD/"
cp "$WORK/gen/"{Config0.c,Config0.h,Res0.c,POUS.c,POUS.h,LOCATED_VARIABLES.h,VARIABLES.csv} "$BUILD/"
cd "$BUILD"
# Modbus only: DNP3, S7 and the Raspberry Pi RTU extras are replaced by stubs
rm -f dnp3.cpp && cp dnp3_dummy.disabled dnp3_dummy.cpp
printf 'void initializeSnap7(); void finalizeSnap7(); void startSnap7(); void stopSnap7();\n' > oplc_snap7.h
printf '#include "oplc_snap7.h"\nvoid initializeSnap7(){} void finalizeSnap7(){} void startSnap7(){} void stopSnap7(){}\n' > oplc_snap7_stub.cpp
sed -i '1i #define modbus_enable_rpi(a,b) (0)\n#define modbus_configure_rpi_bcm_pin(a,b) (0)\n#define modbus_rpi_pin_export_direction(a) (0)' modbus_master.cpp
cp hardware_layers/blank.cpp hw_blank.cpp           # no physical I/O: everything goes over Modbus
g++ -o glue_generator "$SRC/utils/glue_generator_src/glue_generator.cpp"
g++ -std=gnu++11 -I ./lib -c Config0.c -w
g++ -std=gnu++11 -I ./lib -c Res0.c -w
./glue_generator >/dev/null
g++ -std=gnu++11 *.cpp *.o -o openplc -I ./lib -pthread -fpermissive $(pkg-config --cflags --libs libmodbus) -lrt -w
cp "$ROOT/plc/openplc/mbconfig.cfg" "$BUILD/mbconfig.cfg"

step "done"
echo "matiec  : $MATIEC_DIR/iec2c"
echo "runtime : $BUILD/openplc   (run it from that folder; see README)"
