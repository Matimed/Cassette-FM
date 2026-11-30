"""Playlist de Spotify → pistas de una emisora, con caché por `snapshot_id` (si no cambió, no se baja de nuevo).
La caché guarda también la imagen de la playlist (el logo automático de la emisora: ver logos_playlists.py)."""
import json
import logging
import threading
from pathlib import Path

from cassette_fm.biblioteca import Pista
from cassette_fm.spotify.api import ClienteSpotify, ErrorSpotify
from cassette_fm.spotify.archivos import escribir_atomico

_log = logging.getLogger("cassette_fm")


def pista_de(entrada: dict) -> Pista | None:
    """La pista de un ítem de `/playlists/{id}/items`, o None si no se puede escuchar (local, episodio, no
    disponible, sin duración)."""
    if not isinstance(entrada, dict) or entrada.get("is_local"):
        return None
    t = entrada.get("item")
    if not isinstance(t, dict) or t.get("type") != "track" or t.get("is_local") or t.get("is_playable") is False:
        return None
    uri, nombre, ms = t.get("uri"), t.get("name"), t.get("duration_ms")
    if not isinstance(uri, str) or not uri.startswith("spotify:track:") or not isinstance(nombre, str):
        return None
    if isinstance(ms, bool) or not isinstance(ms, (int, float)) or ms <= 0:
        return None
    artistas = [a["name"] for a in t.get("artists") or [] if isinstance(a, dict) and isinstance(a.get("name"), str)]
    artista = ", ".join(artistas) or None
    album = t.get("album") if isinstance(t.get("album"), dict) else {}
    isrc = (t.get("external_ids") or {}).get("isrc") if isinstance(t.get("external_ids"), dict) else None
    return Pista(ruta=None, duracion=ms / 1000, titulo=f"{artista} - {nombre}" if artista else nombre,
                 fuente="spotify", artista=artista, cancion=nombre,
                 album=album.get("name") if isinstance(album.get("name"), str) else None,
                 isrc=isrc if isinstance(isrc, str) else None, uri=uri)


def imagen_de(imagenes) -> str | None:
    """La URL (https) de la imagen más grande de una playlist según su `images`, o None si no tiene. Las que el
    dueño subió a mano vienen sin medidas: cuentan como la más chica, pero suelen ser la única."""
    if not isinstance(imagenes, list):
        return None
    candidatas = [(i.get("width") if isinstance(i.get("width"), int) else 0, i["url"]) for i in imagenes
                  if isinstance(i, dict) and isinstance(i.get("url"), str) and i["url"].startswith("https://")]
    return max(candidatas, key=lambda c: c[0])[1] if candidatas else None


def _a_dict(p: Pista) -> dict:
    return {"uri": p.uri, "duracion": p.duracion, "titulo": p.titulo, "artista": p.artista, "cancion": p.cancion,
            "album": p.album, "isrc": p.isrc}


def _de_dict(d: dict) -> Pista:
    return Pista(ruta=None, duracion=float(d["duracion"]), titulo=d["titulo"], fuente="spotify", artista=d["artista"],
                 cancion=d["cancion"], album=d["album"], isrc=d["isrc"], uri=d["uri"])


class CatalogoSpotify:
    def __init__(self, cliente: ClienteSpotify, archivo_cache: Path):
        self._cliente = cliente
        self._archivo = Path(archivo_cache)
        self._lock = threading.Lock()
        self.sin_red = False      # la última consulta no llegó a Spotify (red caída o timeout)

    def pistas(self, playlist: str, solo_cache: bool = False) -> tuple[Pista, ...]:
        """Los temas de la playlist en su orden. Si Spotify falla y hay caché, se usa la caché (con aviso).
        `solo_cache`: no consultar a Spotify (ya se sabe que no hay red)."""
        with self._lock:
            self.sin_red = False
            cache = self._leer_cache()
            guardada = cache.get(playlist)
            if solo_cache:
                if not guardada:
                    raise ErrorSpotify("sin conexión con Spotify y sin temas guardados de esta playlist")
                return tuple(_de_dict(d) for d in guardada["pistas"])
            try:
                meta = self._cliente.get(f"/playlists/{playlist}", {"fields": "snapshot_id,name,images"})
                imagen = imagen_de(meta.get("images"))
                if guardada and guardada.get("snapshot_id") == meta.get("snapshot_id"):
                    if guardada.get("imagen") != imagen:      # cambiar la tapa no cambia el snapshot de los temas
                        guardada["imagen"] = imagen
                        self._guardar_cache(cache)
                    return tuple(_de_dict(d) for d in guardada["pistas"])
                nombre = meta.get("name") if isinstance(meta.get("name"), str) else playlist
                pistas = self._bajar(playlist, nombre)
            except ErrorSpotify as e:
                self.sin_red = e.codigo is None
                if guardada:
                    _log.warning("Spotify no respondió (%s): la emisora usa los temas guardados de la playlist %s",
                                 e, guardada.get("nombre", playlist))
                    return tuple(_de_dict(d) for d in guardada["pistas"])
                raise
            cache[playlist] = {"snapshot_id": meta.get("snapshot_id"), "nombre": nombre, "imagen": imagen,
                               "pistas": [_a_dict(p) for p in pistas]}
            self._guardar_cache(cache)
            return pistas

    def nombre(self, playlist: str) -> str | None:
        """El nombre de la playlist según la caché (después de `pistas`)."""
        with self._lock:
            return self._leer_cache().get(playlist, {}).get("nombre")

    def imagen(self, playlist: str) -> str | None:
        """La URL de la imagen de la playlist según la caché (la última que se vio en Spotify), o None."""
        with self._lock:
            imagen = self._leer_cache().get(playlist, {}).get("imagen")
        return imagen if isinstance(imagen, str) else None

    def _bajar(self, playlist: str, nombre: str) -> tuple[Pista, ...]:
        pistas = []
        try:
            for pagina in self._cliente.paginas(f"/playlists/{playlist}/items", {"limit": 50, "market": "from_token"}):
                for entrada in pagina.get("items") or []:
                    p = pista_de(entrada)
                    if p is not None:
                        pistas.append(p)
        except ErrorSpotify as e:
            if e.codigo in (403, 404):
                raise ErrorSpotify(f"la playlist «{nombre}» no es tuya: Spotify no deja leer sus temas; "
                                   f"copiala a una playlist propia", e.codigo) from None
            raise
        return tuple(pistas)

    def _leer_cache(self) -> dict:
        try:
            datos = json.loads(self._archivo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(datos, dict):
            return {}
        validas = {}
        for clave, v in datos.items():
            try:
                [_de_dict(d) for d in v["pistas"]]
                validas[clave] = v
            except (TypeError, KeyError, ValueError):
                continue
        return validas

    def _guardar_cache(self, cache: dict) -> None:
        escribir_atomico(self._archivo, json.dumps(cache, ensure_ascii=False))
