# /// script
# requires-python = ">=3.12"
# dependencies = ["mcp==2.3.0"]
# ///
"""Serve one explicitly selected Cicerón Markdown export over MCP stdio."""
import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field


MAX_EXPORT_BYTES = 512_000
CHUNK = 12_000


@dataclass(frozen=True)
class SelectionChunk:
    texto: str
    siguiente: int | None


def load_export(path):
    if path.suffix.lower() != '.md' or not path.is_file():
        raise ValueError('Elegí un archivo Markdown exportado desde Cicerón.')
    with path.open('rb') as stream:
        payload = stream.read(MAX_EXPORT_BYTES + 1)
    if len(payload) > MAX_EXPORT_BYTES:
        raise ValueError('Exportá una selección más pequeña, de hasta 512 KB.')
    text = payload.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
    if text.split('\n', 1)[0] not in ('# Cuaderno de Cicerón', '# Conversación en Cicerón'):
        raise ValueError('El documento no tiene un encabezado de exportación de Cicerón.')
    return text


def create_server(text):
    server = MCPServer('Cuaderno de Cicerón')

    @server.resource('ciceron://cuaderno/seleccion', mime_type='text/markdown')
    def seleccion() -> str:
        """Copia de la selección exportada al iniciar este servidor."""
        return text

    @server.tool()
    def leer_seleccion(desde: Annotated[int, Field(ge=0, lt=len(text))] = 0) -> SelectionChunk:
        """Lee hasta 12.000 caracteres de la selección de Cicerón. Devuelve cómo continuar."""
        end = min(desde + CHUNK, len(text))
        return SelectionChunk(text[desde:end], end if end < len(text) else None)

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exportacion', type=Path, required=True)
    args = parser.parse_args()
    try:
        document = load_export(args.exportacion)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    create_server(document).run(transport='stdio')


if __name__ == '__main__':
    main()
