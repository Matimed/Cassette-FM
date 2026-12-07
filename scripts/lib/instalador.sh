# Funciones de instalar.sh: la distro, los paquetes del sistema y los elementos de GStreamer. No se ejecuta: se carga con `source`.
# No activa `set -e` (lo hace quien la cargue); las funciones solo imprimen, no instalan nada.

paquetes_apt="git python3-venv mpv ffmpeg pulseaudio-utils curl gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-libav xdg-utils"
paquetes_pacman="git python mpv ffmpeg libpulse curl gstreamer gst-plugins-base gst-plugins-good gst-libav xdg-utils"
# los del dial de logos fuera de Cinnamon (en Wayland): PyGObject, pycairo, GTK3 y gtk-layer-shell, para el Python del sistema
paquetes_dial_apt="python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1"
paquetes_dial_pacman="python-gobject python-cairo gtk3 gtk-layer-shell"
# los elementos que usa el stream a la web y la recodificación de las piezas (subida_piezas.py); `avdec_aac` (gst-libav)
# es lo que decodifica los .m4a: sin él, esos temas no se recodifican y quedan fuera de las emisoras publicadas
elementos_gst="pulsesrc lamemp3enc audiotestsrc audioconvert audioresample opusenc oggmux decodebin filesrc filesink avdec_aac"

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

# paquetes_dial_de FAMILIA: los del dial de logos, uno por línea (nada en otra distro).
paquetes_dial_de() {
    case "$1" in
        apt) printf '%s\n' $paquetes_dial_apt ;;
        pacman) printf '%s\n' $paquetes_dial_pacman ;;
    esac
    return 0
}

# _no_instalados FAMILIA PAQUETE...: los que no están instalados, uno por línea.
_no_instalados() {
    local familia="$1" paquete
    shift
    for paquete in "$@"; do
        case "$familia" in
            apt) dpkg-query -W -f='${Status}' "$paquete" 2>/dev/null | grep -q 'install ok installed' || echo "$paquete" ;;
            pacman) pacman -Qi "$paquete" >/dev/null 2>&1 || echo "$paquete" ;;
        esac
    done
    return 0
}

# paquetes_faltantes FAMILIA: los de paquetes_de que no están instalados.
paquetes_faltantes() {
    # shellcheck disable=SC2046
    _no_instalados "$1" $(paquetes_de "$1")
}

# paquetes_dial_faltantes FAMILIA: los de paquetes_dial_de que no están instalados.
paquetes_dial_faltantes() {
    # shellcheck disable=SC2046
    _no_instalados "$1" $(paquetes_dial_de "$1")
}

# elementos_gst_faltantes: los elementos de GStreamer que `gst-inspect-1.0` no encuentra, uno por línea.
elementos_gst_faltantes() {
    local elemento
    for elemento in $elementos_gst; do
        gst-inspect-1.0 --exists "$elemento" >/dev/null 2>&1 || echo "$elemento"
    done
    return 0
}

# plugins_gst_de FAMILIA: los paquetes de plugins que traen esos elementos (con libav si falta `avdec_aac`).
plugins_gst_de() {
    local libav=0
    gst-inspect-1.0 --exists avdec_aac >/dev/null 2>&1 || libav=1
    case "$1" in
        apt) echo "gstreamer1.0-plugins-base gstreamer1.0-plugins-good$([ "$libav" = 1 ] && echo " gstreamer1.0-libav")" ;;
        pacman) echo "gst-plugins-base gst-plugins-good$([ "$libav" = 1 ] && echo " gst-libav")" ;;
    esac
    return 0
}
