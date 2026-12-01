"""Local capabilities available to the assistant for the current turn."""
import json

from assistant_context import CONTEXT_LIMIT, refers_to_copied_text


def bounded_copied_text(read_clipboard):
    text = read_clipboard().strip()
    if not text:
        raise ValueError('No hay texto copiado.')
    if len(text) > CONTEXT_LIMIT:
        marker = '\n[Texto copiado recortado]'
        text = text[:CONTEXT_LIMIT - len(marker)] + marker
    return text


class AssistantTools:
    clipboard = 'leer_portapapeles'
    definitions = ({
        'type': 'function',
        'name': clipboard,
        'description': 'Lee el texto copiado cuando el usuario pide trabajar con su portapapeles en este turno.',
        'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    },)

    def __init__(self, read_clipboard):
        self.read_clipboard = read_clipboard

    def run(self, name, arguments, question):
        if name != self.clipboard or arguments != {} or not refers_to_copied_text(question):
            return json.dumps({'error': 'La petición actual no autoriza leer el portapapeles.'}), ''
        try:
            text = bounded_copied_text(self.read_clipboard)
        except ValueError as error:
            return json.dumps({'error': str(error)}, ensure_ascii=False), ''
        return json.dumps({'texto_copiado': text}, ensure_ascii=False), text
