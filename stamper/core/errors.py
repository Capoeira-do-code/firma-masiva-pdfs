"""Errores de dominio con mensajes ya redactados para el usuario final.

El nucleo nunca muestra diálogos: lanza estas excepciones y quien las captura
(el procesador de lote o la interfaz) decide como presentarlas. Cada error
lleva un ``user_message`` en español y sin jerga técnica, porque acaba
directamente en la lista de errores del lote.
"""

from __future__ import annotations


class StamperError(Exception):
    """Base de todos los errores controlados de la aplicación."""

    code = "error"
    default_message = "Se ha producido un error inesperado."

    def __init__(self, message: str | None = None, *, detail: str | None = None) -> None:
        self.user_message = message or self.default_message
        self.detail = detail
        super().__init__(self.user_message if not detail else f"{self.user_message} ({detail})")

    def __str__(self) -> str:
        return self.user_message


# --- Lectura del PDF de origen -----------------------------------------
class PdfOpenError(StamperError):
    code = "pdf_open"
    default_message = "No se ha podido abrir el PDF."


class CorruptPdfError(PdfOpenError):
    code = "pdf_corrupt"
    default_message = "El archivo está dañado o no es un PDF válido."


class EncryptedPdfError(PdfOpenError):
    code = "pdf_encrypted"
    default_message = "El PDF está protegido con contraseña y no se puede modificar."


class RestrictedPdfError(PdfOpenError):
    code = "pdf_restricted"
    default_message = "El PDF no permite modificaciones."


class EmptyPdfError(PdfOpenError):
    code = "pdf_empty"
    default_message = "El PDF no contiene páginas."


# --- Páginas -----------------------------------------------------------
class PageOutOfRangeError(StamperError):
    code = "page_range"
    default_message = "El documento no tiene la página solicitada."


class NoTargetPagesError(StamperError):
    code = "no_pages"
    default_message = "Ninguna página del documento coincide con la selección."


# --- Imágenes / sellos -------------------------------------------------
class ImageLoadError(StamperError):
    code = "image"
    default_message = "No se ha podido leer la imagen del sello."


class NoElementsError(StamperError):
    code = "no_elements"
    default_message = "No hay ningún elemento activo que aplicar."


# --- Escritura del resultado -------------------------------------------
class OutputError(StamperError):
    code = "output"
    default_message = "No se ha podido guardar el PDF resultante."


class WouldOverwriteSourceError(OutputError):
    code = "output_is_source"
    default_message = (
        "El archivo de salida coincide con el original. "
        "Cambia la carpeta de destino o la plantilla de nombre."
    )


class OutputExistsError(OutputError):
    code = "output_exists"
    default_message = "Ya existe un archivo con ese nombre y se ha omitido."


class PermissionDeniedError(OutputError):
    code = "permission"
    default_message = "Sin permisos para escribir en la carpeta de destino."


class PathTooLongError(OutputError):
    code = "path_length"
    default_message = "La ruta de destino es demasiado larga para el sistema."


class FileLockedError(OutputError):
    code = "locked"
    default_message = "El archivo está abierto en otro programa."


class DiskFullError(OutputError):
    code = "disk_full"
    default_message = "No queda espacio libre en el disco de destino."


class CancelledError(StamperError):
    code = "cancelled"
    default_message = "Proceso cancelado."


def classify_os_error(exc: OSError, *, path: str | None = None) -> OutputError:
    """Traduce un ``OSError`` del sistema al error de dominio equivalente.

    Se apoya en ``errno`` y, en Windows, en ``winerror``, porque los mismos
    fallos (archivo bloqueado, ruta larga) llegan con códigos distintos según
    la plataforma.
    """
    import errno

    err = getattr(exc, "errno", None)
    winerror = getattr(exc, "winerror", None)
    where = f" -> {path}" if path else ""
    detail = f"{type(exc).__name__}: {exc}{where}"

    if err in (errno.EACCES, errno.EPERM) or winerror == 5:
        return PermissionDeniedError(detail=detail)
    if winerror in (32, 33) or err == errno.EBUSY:
        return FileLockedError(detail=detail)
    if err in (errno.ENAMETOOLONG,) or winerror in (206, 111):
        return PathTooLongError(detail=detail)
    if err == errno.ENOSPC or winerror == 112:
        return DiskFullError(detail=detail)
    if err == errno.EROFS:
        return PermissionDeniedError(
            "La carpeta de destino es de solo lectura.", detail=detail)
    if err == errno.ENOENT:
        return OutputError("La carpeta de destino no existe.", detail=detail)
    return OutputError(detail=detail)
