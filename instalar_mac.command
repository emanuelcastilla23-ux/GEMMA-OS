#!/bin/bash
# Doble clic en macOS: ejecuta install.sh (un solo instalador para Linux y macOS).
cd "$(dirname "$0")" || exit 1
bash ./install.sh "$@"
read -n 1 -s -r -p "Presiona una tecla para cerrar..."
