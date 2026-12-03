"""Lo común a las dos puntas de las cadenas MP3: los ids de los temas (que no revelan la ruta) y lo que entra en el
almacenamiento de piezas del sitio."""
import hashlib
import hmac
import math
import os
import secrets
from pathlib import Path

# una pieza pesa a lo sumo 50 MB: Opus 96 kbps son 12 000 bytes por segundo, 4000 s son 48 MB
MAX_BYTES = 50_000_000
MAX_DURACION = 4000.0
_BYTES_SECRETO = 32


SIN_TITULO = "Sin título"


def titulo_publico(pista) -> str:
    """El título de un tema tal como puede salir de esta PC: sin tag de título el escaneo usa el nombre del archivo, y
    ese no sale (ni en el catálogo ni en el estado que ven el sitio y la web)."""
    if pista.cancion is None and pista.ruta is not None and pista.titulo == pista.ruta.stem:
        return SIN_TITULO
    return pista.titulo


def publicable(duracion: float) -> bool:
    """Si un tema de esta duración se sube como pieza (uno más largo va en el catálogo pero nunca se sube)."""
    return math.isfinite(duracion) and 0 < duracion <= MAX_DURACION


def leer_secreto(ruta: Path) -> bytes:
    """El secreto local de los ids; lo crea (32 bytes al azar, modo 600) la primera vez. Dos procesos a la vez terminan
    con el mismo secreto: el archivo aparece ya completo y el que llega segundo usa el que encuentra."""
    ruta = Path(ruta)
    try:
        existente = ruta.read_bytes()
    except FileNotFoundError:
        existente = b""
    if existente:
        try:
            os.chmod(ruta, 0o600)
        except OSError:
            pass
        return existente
    secreto = secrets.token_bytes(_BYTES_SECRETO)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(f"{ruta.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(secreto)
        try:
            os.link(tmp, ruta)                 # falla si otro lo creó entre la lectura y ahora
        except FileExistsError:
            ganador = ruta.read_bytes()
            if ganador:
                return ganador
            os.replace(tmp, ruta)              # existía vacío (restos de un fallo): se completa
        except OSError:                        # el sistema de archivos no tiene links duros
            os.replace(tmp, ruta)
    finally:
        tmp.unlink(missing_ok=True)
    return secreto


def id_de(secreto: bytes, ruta: Path) -> str:
    """El id de un tema: HMAC-SHA256 de su ruta absoluta con el secreto local, 32 hexadecimales. No deja adivinar la
    ruta ni sirve de otra PC."""
    return hmac.new(secreto, str(ruta).encode("utf-8"), hashlib.sha256).hexdigest()[:32]
