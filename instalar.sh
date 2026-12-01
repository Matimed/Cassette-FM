#!/usr/bin/env bash
# Instalador guiado de cassette-fm: instala los paquetes del sistema, comprueba GStreamer, deja la radio andando y sigue con el
# asistente (`cassette setup`), que pide lo que falta (sitio, Spotify). Se puede volver a correr sin problema.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$repo/scripts/lib/comun.sh"
source "$repo/scripts/lib/instalador.sh"

# 0. Python: si ya hay uno viejo no sirve instalar nada (el entorno de la radio pide 3.12 o más nuevo); si no hay, lo traen los paquetes
if command -v python3 >/dev/null 2>&1 &&
    ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then
    version="$(python3 --version 2>&1)"
    fallar "Hace falta Python 3.12 o más nuevo (tenés ${version#Python }): Linux Mint 22, Ubuntu 24.04, Debian 13 o más nuevos lo traen."
fi

# 1. Paquetes del sistema
sincronizado=no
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
        [ "$familia" = pacman ] && echo "En Arch se instalan con pacman -Syu, que también actualiza el resto del sistema (es lo recomendado: Arch no admite actualizaciones a medias)."
        sincronizado=si
        # shellcheck disable=SC2086
        case "$familia" in
            apt) sudo apt update && sudo apt install -y $faltantes ;;
            pacman) sudo pacman -Syu --needed --noconfirm $faltantes ;;     # -Syu y nunca -Sy: con la base vieja da 404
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
        pacman)
            # -S solo si el paso 1 ya sincronizó la base; si no, -Syu
            if [ "$sincronizado" = si ]; then
                sudo pacman -S --noconfirm $(plugins_gst_de pacman)
            else
                sudo pacman -Syu --noconfirm $(plugins_gst_de pacman)
            fi
            ;;
    esac || fallar "no se pudieron reinstalar los plugins de GStreamer. Reinstalalos a mano y volvé a correr ./instalar.sh."
fi
for elemento in $(elementos_gst_faltantes); do
    fallar "falta el elemento de GStreamer $elemento: sin él la web no recibe el audio."
done

# 3. Arquitectura
if [ "$(uname -m)" != x86_64 ]; then
    echo "Ojo: esta máquina no es x86_64, así que Spotify (Soloist) no va a andar. Sigo igual con lo demás."
fi

# Los paquetes del dial de logos (GTK3 para el Python del sistema). Si fallan, sigue: queda el dial de la terminal.
instalar_paquetes_del_dial() {
    local faltan
    if [ "$familia" = otra ]; then
        echo "Para el dial de logos hacen falta PyGObject, pycairo, GTK3 y gtk-layer-shell (en apt: $paquetes_dial_apt)."
        return 0
    fi
    faltan="$(paquetes_dial_faltantes "$familia" | tr '\n' ' ')"
    [ -n "${faltan// /}" ] || return 0
    echo "Para el dial de logos faltan estos paquetes: $faltan"
    echo "Te voy a pedir la contraseña (sudo) para instalarlos."
    # shellcheck disable=SC2086
    case "$familia" in
        apt) { [ "$sincronizado" = si ] || sudo apt update; } && sudo apt install -y $faltan ;;
        pacman)
            if [ "$sincronizado" = si ]; then
                sudo pacman -S --needed --noconfirm $faltan
            else
                sudo pacman -Syu --needed --noconfirm $faltan       # nunca -Sy: con la base vieja da 404
            fi
            ;;
    esac || echo "No se pudieron instalar los paquetes del dial de logos; sigo igual y queda el dial de la terminal. Para instalarlos a mano: $faltan"
}

# 4. La radio (ya comprueba Python 3.12) y la integración con el escritorio: el applet en Cinnamon; en otra sesión Wayland, lo que
# haya (el módulo de Waybar y, en Hyprland, el atajo del dial), preguntando antes porque toca su configuración
CASSETTE_SIN_AVISO_PATH=1 "$repo/scripts/instalar-radio.sh"      # el aviso del PATH lo da este script, una sola vez
case "${XDG_CURRENT_DESKTOP:-}" in
    *Cinnamon*)
        if command -v gsettings >/dev/null 2>&1; then
            "$repo/scripts/instalar-escritorio.sh"
        fi
        ;;
    *)
        if [ "${XDG_SESSION_TYPE:-}" = wayland ] || [ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]; then
            echo
            echo "¿Integro cassette-fm con tu escritorio? Instala lo que necesita el dial de logos (GTK3), suma el módulo a Waybar"
            echo "(si lo usás) y, en Hyprland, el dial con Super+Alt+R."
            printf "Solo toca lo que encuentra y deja una copia de lo que cambia. [S/n] "
            read -r respuesta || respuesta=n
            case "$respuesta" in
                [nN]*) echo "Cuando quieras: scripts/instalar-wayland.sh" ;;
                *)
                    instalar_paquetes_del_dial
                    "$repo/scripts/instalar-wayland.sh" ||
                    echo "No se pudo integrar con el escritorio; sigo igual. Lo podés reintentar con scripts/instalar-wayland.sh." ;;
            esac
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
