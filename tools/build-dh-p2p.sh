#!/bin/sh
# Descarga y compila dh-p2p (https://github.com/khoanguyen-3fc/dh-p2p, licencia MIT),
# la implementación abierta del P2P de Dahua, y deja el binario en ./bin/dh-p2p.
# Requiere Rust (https://rustup.rs) y git. Es una prueba de concepto de terceros: revisala antes.
set -e
DIR="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$DIR/third_party/dh-p2p"
if [ -d "$SRC/.git" ]; then
    git -C "$SRC" pull --ff-only
else
    mkdir -p "$DIR/third_party"
    git clone --depth 1 https://github.com/khoanguyen-3fc/dh-p2p "$SRC"
fi
cargo build --release --manifest-path "$SRC/Cargo.toml"
mkdir -p "$DIR/bin"
cp "$SRC/target/release/dh-p2p" "$DIR/bin/dh-p2p"
echo "OK: $DIR/bin/dh-p2p"
