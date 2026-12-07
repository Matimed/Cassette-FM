#!/usr/bin/env bash
# Despliega el vigilante del TURN y carga los secretos que falten.
#
#   ./desplegar.sh             despliega y pide solo los secretos que todavía no están
#   ./desplegar.sh --secretos  despliega y vuelve a pedir todos (para cambiar uno)
#
# Antes: `npx wrangler login` (una sola vez; wrangler pide Node 22 o más nuevo). Nada de esto se guarda en el repo.
set -euo pipefail
cd "$(dirname "$0")"
# wrangler toma CF_API_TOKEN (nombre viejo de CLOUDFLARE_API_TOKEN) como su propio token: si quedó exportada con el token
# del vigilante, desplegaría con ese (que no puede publicar Workers) en vez de con el login.
unset CF_API_TOKEN

forzar=0
[[ "${1:-}" == "--secretos" ]] && forzar=1

echo "Desplegando el Worker..."
npx wrangler deploy

existentes="$(npx wrangler secret list 2>/dev/null || true)"

cargar() { # nombre, descripción, [oculto]
  local nombre="$1" descripcion="$2" oculto="${3:-}" valor
  if [[ $forzar -eq 0 ]] && grep -q "\"$nombre\"" <<<"$existentes"; then
    echo "$nombre: ya está cargado (usá --secretos para cambiarlo)."
    return
  fi
  if [[ -n "$oculto" ]]; then
    read -rsp "$descripcion: " valor
    echo
  else
    read -rp "$descripcion: " valor
  fi
  if [[ -z "$valor" && "$nombre" == "NTFY_TEMA" ]]; then
    valor="cassette-fm-$(openssl rand -hex 12)"
    echo "Tema generado: $valor"
    echo "Suscribite a ese tema en la app ntfy (ver README.md)."
  fi
  if [[ -z "$valor" ]]; then
    echo "$nombre quedó vacío, no se carga." >&2
    return
  fi
  printf '%s' "$valor" | npx wrangler secret put "$nombre"
}

cargar CUENTA_ID "ID de la cuenta de Cloudflare"
cargar CLAVE_TURN_ID "ID de la clave TURN que usa el sitio"
cargar CF_API_TOKEN "Token del vigilante (no se muestra)" oculto
cargar NTFY_TEMA "Tema de ntfy (Enter para generar uno al azar)"

echo "Listo. Para ver las corridas: npx wrangler tail"
