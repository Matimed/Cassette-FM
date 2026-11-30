# Funciones de instalar.sh: la distro, los paquetes del sistema y los elementos de GStreamer. No se ejecuta: se carga con `source`.
# No activa `set -e` (lo hace quien la cargue); las funciones solo imprimen, no instalan nada.

paquetes_apt="git python3-venv mpv pulseaudio-utils curl gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good xdg-utils"
paquetes_pacman="git python mpv libpulse curl gstreamer gst-plugins-base gst-plugins-good xdg-utils"
# los elementos que usa el stream a la web
elementos_gst="pulsesrc lamemp3enc audiotestsrc audioconvert audioresample"

# familia_distro [ARCHIVO_OS_RELEASE]: apt, pacman u otra, según ID e ID_LIKE.
familia_distro() {
    local archivo="${1:-/etc/os-release}" ids palabra
    ids="$(sed -n -E 's/^(ID|ID_LIKE)=//p' "$archivo" 2>/dev/null | tr -d "\"'")"
    for palabra in $ids; do
        case "$palabra" in
            debian | ubuntu | linuxmint) echo apt; return 0 ;;
            arch) echo pacman; return 0 ;;
        esac
    done
    echo otra
}

# paquetes_de FAMILIA: uno por línea. En Arch suma pipewire-pulse si no hay pulseaudio (el que da `pactl`).
paquetes_de() {
    case "$1" in
        apt) printf '%s\n' $paquetes_apt ;;
        pacman)
            printf '%s\n' $paquetes_pacman
            pacman -Qi pulseaudio >/dev/null 2>&1 || echo pipewire-pulse
            ;;
    esac
    return 0
}

# paquetes_faltantes FAMILIA: los de paquetes_de que no están instalados.
paquetes_faltantes() {
    local familia="$1" paquete
    for paquete in $(paquetes_de "$familia"); do
        case "$familia" in
            apt) dpkg-query -W -f='${Status}' "$paquete" 2>/dev/null | grep -q 'install ok installed' || echo "$paquete" ;;
            pacman) pacman -Qi "$paquete" >/dev/null 2>&1 || echo "$paquete" ;;
        esac
    done
    return 0
}

# elementos_gst_faltantes: los elementos de GStreamer que `gst-inspect-1.0` no encuentra, uno por línea.
elementos_gst_faltantes() {
    local elemento
    for elemento in $elementos_gst; do
        gst-inspect-1.0 --exists "$elemento" >/dev/null 2>&1 || echo "$elemento"
    done
    return 0
}

# plugins_gst_de FAMILIA: los paquetes de plugins que traen esos elementos.
plugins_gst_de() {
    case "$1" in
        apt) echo "gstreamer1.0-plugins-base gstreamer1.0-plugins-good" ;;
        pacman) echo "gst-plugins-base gst-plugins-good" ;;
    esac
    return 0
}
