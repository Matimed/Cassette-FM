#!/usr/bin/env bash
# Integra cassette-fm con el escritorio en una sesión Wayland: el módulo de Waybar (si lo usás) y, en Hyprland, el atajo
# Super+Alt+R que abre el dial en una ventana flotante. Solo toca lo que encuentra (`cassette wayland`). Necesita la radio
# instalada (scripts/instalar-radio.sh). Se puede volver a correr.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$repo/scripts/lib/comun.sh"

requerir_radio
export PATH="$bin_dir:$PATH"      # `cassette wayland` escribe el comando tal como lo encuentra en el PATH

"$repo/.venv/bin/cassette" wayland
