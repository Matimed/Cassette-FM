"""El directorio de cadenas y quién está escuchando qué, calculados de lo que ya saben las cuentas, las cadenas y los
receptores (sin estado propio)."""
import hashlib
import json
from typing import TYPE_CHECKING

from .almacen import tipo_del_catalogo
from .cadenas import Cadenas
from .cuentas import Cuentas

if TYPE_CHECKING:                  # `receptores` usa este módulo: solo para los tipos
    from .receptores import Receptor, Receptores

_MAX_TEXTO = 100


def version(contenido) -> str:
    """SHA-256 del JSON canónico: el mismo contenido da la misma versión (igual que `publicacion.version` de la PC)."""
    canonico = json.dumps(contenido, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def directorio(cuentas: Cuentas, cadenas: Cadenas) -> list[dict]:
    """Todas las cuentas por usuario, cada una con las emisoras de su cadena (y la versión de su logo, si lo hay)."""
    return [{"usuario": c.usuario, "nombre": c.nombre,
             "emisoras": [{"nombre": e.nombre, "icono": e.icono[0] if e.icono else None,
                           "tipo": tipo_del_catalogo(e.catalogo)}
                          for e in cadenas.emisoras_de(c.id)]}
            for c in sorted(cuentas.todas(), key=lambda c: c.usuario)]


def _texto(valor: object) -> bool:
    return isinstance(valor, str) and 1 <= len(valor) <= _MAX_TEXTO


def sintonia_valida(crudo: object) -> tuple[str, str] | None:
    """`(usuario, emisora)` de una `{"usuario", "emisora"}` bien formada; None si no."""
    if not isinstance(crudo, dict):
        return None
    usuario, emisora = crudo.get("usuario"), crudo.get("emisora")
    return (usuario, emisora) if _texto(usuario) and _texto(emisora) else None


def sintonia_de(receptor: "Receptor") -> tuple[str, str] | None:
    """La `sintonia` del último estado del receptor (`(usuario, emisora)`), o None si falta o no tiene esa forma."""
    return sintonia_valida((receptor.estado or {}).get("sintonia"))


def escuchando(cuentas: Cuentas, cadenas: Cadenas, receptores: "Receptores") -> list[dict]:
    """Quién escucha qué: una entrada por cuenta, con el primer receptor en línea (el orden de `elegido`) que tenga
    oyentes y esté sintonizado en una emisora que existe en la cadena guardada de su dueño."""
    resultado = []
    for cuenta in sorted(cuentas.todas(), key=lambda c: c.usuario):
        for receptor in receptores.en_orden(cuenta.id):
            if not (receptor.oyentes.hay_alguno() or receptor.oyentes_declarados() > 0):
                continue
            sintonia = sintonia_de(receptor)
            if sintonia is None:
                continue
            dueno = cuentas.por_usuario(sintonia[0])
            if dueno is None or sintonia[1] not in cadenas.nombres_de(dueno.id):
                continue
            resultado.append({"usuario": cuenta.usuario, "nombre": cuenta.nombre,
                              "sintonia": {"usuario": sintonia[0], "emisora": sintonia[1]}})
            break
    return resultado
