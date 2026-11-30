#!/usr/bin/env bash
# Instalador guiado de cassette-fm: instala los paquetes del sistema, comprueba GStreamer, deja la radio andando y sigue con el
# asistente (`cassette setup`), que pide lo que falta (sitio, Spotify). Se puede volver a correr sin problema.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$repo/scripts/lib/comun.sh"
source "$repo/scripts/lib/instalador.sh"

# 1. Paquetes del sistema
# CASSETTE_OS_RELEASE: solo para las pruebas (otro archivo en lugar de /etc/os-release)
familia="$(familia_distro "${CASSETTE_OS_RELEASE:-}")"
if [ "$familia" = otra ]; then
    echo "No conozco esta distro, así que no instalo paquetes. Asegurate de tener esto (nombres de apt, como referencia):"
    echo "  $paquetes_apt"
else
    faltantes="$(paquetes_faltantes "$familia" | tr '\n' ' ')"
    if [ -n "${faltantes// /}" ]; then
        echo "Faltan paquetes del sistema, que sirven para la radio, el audio y el stream a la web:"
        echo "  $faltantes"
        echo "Te voy a pedir la contraseña (sudo) para instalarlos."
        # shellcheck disable=SC2086
        case "$familia" in
            apt) sudo apt update && sudo apt install -y $faltantes ;;
            pacman) sudo pacman -S --needed --noconfirm $faltantes ;;
        esac || fallar "no se pudieron instalar los paquetes (¿cancelaste el sudo?). Instalalos a mano y volvé a correr ./instalar.sh."
    fi
fi

# 2. GStreamer: sin sus elementos el stream a la web no anda (a veces la caché vieja los esconde después de instalar)
command -v gst-inspect-1.0 >/dev/null 2>&1 ||
    fallar "falta gst-inspect-1.0 (GStreamer): instalá las herramientas de GStreamer de tu distro y volvé a correr ./instalar.sh."
if [ -n "$(elementos_gst_faltantes)" ] && [ "$familia" != otra ]; then
    echo "Faltan elementos de GStreamer: limpio su caché y reinstalo $(plugins_gst_de "$familia") para el stream a la web (sudo)."
    rm -rf "${XDG_CACHE_HOME:-$HOME/.cache}/gstreamer-1.0"
    # shellcheck disable=SC2046
    case "$familia" in
        apt) sudo apt install --reinstall -y $(plugins_gst_de apt) ;;
        pacman) sudo pacman -S --noconfirm $(plugins_gst_de pacman) ;;
    esac || fallar "no se pudieron reinstalar los plugins de GStreamer. Reinstalalos a mano y volvé a correr ./instalar.sh."
fi
for elemento in $(elementos_gst_faltantes); do
    fallar "falta el elemento de GStreamer $elemento: sin él la web no recibe el audio."
done

# 3. Arquitectura
if [ "$(uname -m)" != x86_64 ]; then
    echo "Ojo: esta máquina no es x86_64, así que Spotify (Soloist) no va a andar. Sigo igual con lo demás."
fi

# 4. La radio (ya comprueba Python 3.12) y, en Cinnamon, la integración con el escritorio
"$repo/scripts/instalar-radio.sh"
case "${XDG_CURRENT_DESKTOP:-}" in
    *Cinnamon*)
        if command -v gsettings >/dev/null 2>&1; then
            "$repo/scripts/instalar-escritorio.sh"
        fi
        ;;
esac

# 5. PATH
case ":$PATH:" in
    *":$bin_dir:"*) ;;
    *)
        echo
        echo "$bin_dir no está en tu PATH, y ahí vive el comando cassette. Agregalo así:"
        case "$(basename "${SHELL:-bash}")" in
            fish) echo "  fish_add_path ~/.local/bin" ;;
            zsh) echo "  echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.zshrc" ;;
            *) echo "  echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.bashrc" ;;
        esac
        echo "y abrí una terminal nueva."
        echo
        ;;
esac

# 6. El asistente
exec "$repo/.venv/bin/cassette" setup
