"""Qué se puede crear desde la web: lo que esta PC le publica al sitio en el mensaje `origenes` (protocolo 3).

`{"tipo": "origenes", "carpetas": [{"id", "nombre"}], "voces": [{"alias", "idioma"}]}`. **El sitio nunca ve rutas**: de
cada carpeta solo el nombre y un id (`sha256` de su ruta resuelta). Las carpetas son las subcarpetas de primer nivel de
`raiz_musica` (sin ocultas) que tienen música y todavía no son de ninguna emisora, hasta 300, y solo se mandan nombres que
se pueden mostrar. Con el id solo no se llega a ninguna ruta: `emisora_web` busca el id en la lista que recalcula al
recibir el pedido."""
import hashlib
import os
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from cassette_fm import emisora_nueva
from cassette_fm.biblioteca import EXTENSIONES, _es_utf8, clave_orden
from cassette_fm.config import ErrorConfig
from cassette_fm.dj.config import cargar_config_dj, rutas_dj

NOMBRE_CARPETA_MAX = 200      # caracteres de un nombre de carpeta que se le muestra al sitio
NOMBRE_ALIAS_MAX = 60
MAX_CARPETAS = 300
MAX_ENTRADAS_MUSICA = 5000    # entradas (archivos y carpetas) que `tiene_musica` mira antes de rendirse


@dataclass(frozen=True)
class Carpeta:
    id: str
    nombre: str
    ruta: Path


def _nombre_de_carpeta_mostrable(nombre: str) -> bool:
    """Un nombre de carpeta que se le puede mostrar al sitio: UTF-8 válido, sin espacios alrededor y sin caracteres de
    control ni de formato (en la web va con `textContent`, pero igual no se manda lo que no se puede mostrar)."""
    try:
        nombre.encode("utf-8")
    except UnicodeEncodeError:
        return False
    if not 1 <= len(nombre) <= NOMBRE_CARPETA_MAX or nombre != nombre.strip() or nombre.startswith("."):
        return False
    return all(unicodedata.category(c)[0] not in "CZ" or c == " " for c in nombre)


def id_de_carpeta(ruta: Path) -> str:
    """El id que ve el sitio: 16 hex del `sha256` de la ruta resuelta. Con el id solo no se llega a ninguna ruta: se
    busca en la lista que se recalcula al recibir el pedido."""
    return hashlib.sha256(str(ruta).encode("utf-8")).hexdigest()[:16]


def _usadas(emisoras: list[dict]) -> set[Path]:
    """Las carpetas (resueltas) que ya son la fuente de alguna emisora."""
    usadas = set()
    for e in emisoras:
        fuente = e.get("fuente") if isinstance(e, dict) else None
        ruta = fuente.get("carpeta") if isinstance(fuente, dict) else None
        if isinstance(ruta, str) and ruta.strip():
            try:
                usadas.add(Path(ruta.strip()).expanduser().resolve())
            except (RuntimeError, OSError):
                continue
    return usadas


def tiene_musica(ruta: Path, limite_entradas: int = MAX_ENTRADAS_MUSICA) -> bool:
    """¿Hay algún archivo de audio en la carpeta (o sus subcarpetas, sin ocultas)? Corta en el primer tema, y si recorrió
    `limite_entradas` sin encontrar audio dice que no: una carpeta enorme sin música no puede frenar al hilo que la mira
    (el del control, o el que atiende un pedido del sitio)."""
    vistas = 0
    for dirpath, dirnames, filenames in os.walk(ruta):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for nombre in filenames:
            vistas += 1
            if vistas > limite_entradas:
                return False
            if (not nombre.startswith(".") and Path(nombre).suffix.lower() in EXTENSIONES
                    and _es_utf8(Path(dirpath) / nombre)):
                return True
        vistas += len(dirnames)
        if vistas > limite_entradas:
            return False
    return False


def carpetas_libres(raiz: Path, emisoras: list[dict], limite_segundos: float | None = 2.0,
                    reloj: Callable[[], float] = time.monotonic) -> list[Carpeta]:
    """Las subcarpetas de primer nivel de `raiz` (sin ocultas) que tienen música y todavía no son de ninguna emisora,
    ordenadas por nombre, hasta `MAX_CARPETAS`. Las rutas se resuelven: una carpeta (o un symlink) que sale de `raiz`
    no está. `limite_segundos`: si el escaneo tarda más, devuelve lo que alcanzó (la lista sigue siendo válida)."""
    try:
        base = Path(raiz).expanduser().resolve(strict=True)
        entradas = sorted((p for p in base.iterdir()), key=lambda p: clave_orden(p.name))
    except (OSError, RuntimeError):
        return []
    usadas = _usadas(emisoras)
    vistas: set[Path] = set()
    fin = None if limite_segundos is None else reloj() + limite_segundos
    carpetas = []
    for entrada in entradas:
        if len(carpetas) >= MAX_CARPETAS or (fin is not None and reloj() > fin):
            break
        if not _nombre_de_carpeta_mostrable(entrada.name):
            continue
        try:
            ruta = entrada.resolve(strict=True)
            if (ruta == base or not ruta.is_relative_to(base) or not ruta.is_dir() or ruta in usadas or ruta in vistas
                    or str(ruta) != str(ruta).strip() or not tiene_musica(ruta)):
                continue
            ident = id_de_carpeta(ruta)
        except (OSError, RuntimeError, UnicodeEncodeError):
            continue
        vistas.add(ruta)
        carpetas.append(Carpeta(ident, entrada.name, ruta))
    return carpetas


def voces_publicables(alias: Mapping[str, str], emisoras: list[dict]) -> list[dict]:
    """`[{"alias", "idioma"}]` de las voces que sirven para una emisora (hablan inglés o español), con alias que se puedan
    mostrar. Es lo único de las voces que ve el sitio, y lo único que acepta después como `voz`."""
    return [{"alias": v["alias"], "idioma": v["idioma"]} for v in emisora_nueva.voces_disponibles(alias, emisoras)
            if isinstance(v["alias"], str) and 1 <= len(v["alias"]) <= NOMBRE_ALIAS_MAX
            and all(unicodedata.category(c)[0] not in "CZ" or c == " " for c in v["alias"])]


def alias_del_dj() -> dict[str, str]:
    """Los alias de `[voces]` del config de cassette-dj; sin cassette-dj (o con el config roto), ninguno."""
    archivo = rutas_dj().config
    try:
        return dict(cargar_config_dj(archivo).voces) if archivo.exists() else {}
    except (ErrorConfig, OSError):
        return {}


def emisoras_definidas(rutas) -> list[dict]:
    return emisora_nueva.leer_crudo(rutas.emisoras) if rutas.emisoras.exists() else []


def mensaje_origenes(cfg, rutas, limite_segundos: float | None = 2.0) -> dict:
    """Lo que esta PC le dice al sitio que se puede crear: `{"carpetas": [{"id", "nombre"}], "voces": [{"alias",
    "idioma"}]}` (sin `temas`: contarlos cuesta en una biblioteca grande). Sin rutas: el sitio nunca las ve. Si
    `estaciones.json` no se puede leer, no hay carpetas que ofrecer."""
    try:
        emisoras = emisoras_definidas(rutas)
        carpetas = carpetas_libres(cfg.raiz_musica, emisoras, limite_segundos)
    except ErrorConfig:
        emisoras, carpetas = [], []
    return {"carpetas": [{"id": c.id, "nombre": c.nombre} for c in carpetas],
            "voces": voces_publicables(alias_del_dj(), emisoras)}
