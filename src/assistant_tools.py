"""Capabilities available to the assistant for the current turn."""
import json
import re

from assistant_context import CONTEXT_LIMIT, context_for, direct_request, fold_text, voice_source_requested

VOICE_CONTEXT_LIMIT = 3000


def asks_for_web(question):
    return bool(re.match(r'(?:(?:por favor|che) )?(?:(?:podes|puedes|podrias) )?'
                         r'(?:busca(?:r|me)?|investiga|verifica|consulta) en (?:internet|la web|linea|google)\b|'
                         r'(?:please )?(?:search|look it up) (?:the web|online)\b', direct_request(question)))


def rejects_web(question):
    return bool(re.search(
        r'\b(?:sin (?:usar |buscar en )?|no (?:uses|busques en|consultes) )(?:internet|la web|google)\b'
        r'|\b(?:do not|don.t) (?:use|search|browse) (?:the web|online|the internet)\b',
        fold_text(question)))


def contextual_web_question(question, names, previous_questions):
    """Include only public names the user actually said, never prior replies."""
    if not isinstance(names, list) or len(names) > 2:
        return question
    heard = [tuple(re.findall(r"[^\W\d_]+", fold_text(text))) for text in previous_questions
             if not voice_source_requested(text) and not rejects_web(text)]
    current = fold_text(question)
    extra = []
    for name in names:
        if not isinstance(name, str) or len(name) > 60 or not re.fullmatch(r"[^\W\d_]+(?:[ '\-][^\W\d_]+){1,6}", name):
            continue
        words = tuple(re.findall(r"[^\W\d_]+", fold_text(name)))
        if fold_text(name) in current:
            continue
        if any(words == turn[i:i + len(words)] for turn in heard for i in range(len(turn) - len(words) + 1)):
            extra.append(name)
    if extra:
        return question + '\nNombres mencionados por el usuario: ' + ', '.join(dict.fromkeys(extra))
    return question


def bounded_copied_text(read_clipboard, limit=CONTEXT_LIMIT):
    text = read_clipboard().strip()
    if not text:
        raise ValueError('No hay texto copiado.')
    if len(text) > limit:
        marker = '\n[Texto copiado recortado]'
        text = text[:limit - len(marker)] + marker
    return text


class AssistantTools:
    clipboard = 'leer_portapapeles'
    selection = 'leer_seleccion'
    files = 'leer_adjuntos'
    sources = {clipboard: 'clipboard', selection: 'selection', files: 'files'}
    definitions = tuple({
        'type': 'function', 'name': name, 'description': description,
        'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    } for name, description in (
        (clipboard, 'Lee solo el texto copiado actualmente si el usuario se refiere a él en este turno.'),
        (selection, 'Lee solo el texto seleccionado en la aplicación activa si el usuario lo pide en este turno.'),
        (files, 'Recupera fragmentos de los archivos que el usuario adjuntó si pide consultarlos en este turno.'),
    ))

    def __init__(self, read_clipboard):
        self.read_clipboard = read_clipboard

    def run(self, name, arguments, question, *, read_clipboard=None, read_selection=None, files=()):
        source = self.sources.get(name) if isinstance(name, str) else None
        if source is None or arguments != {} or source != voice_source_requested(question):
            return self.error('La petición actual no autoriza leer esa fuente.'), ''
        try:
            if source == 'clipboard':
                key = 'texto_copiado'
                text = bounded_copied_text(read_clipboard or self.read_clipboard, VOICE_CONTEXT_LIMIT)
            elif source == 'selection':
                key = 'texto_seleccionado'
                text = read_selection() if read_selection is not None else ''
                if not text:
                    raise ValueError('No hay una selección de texto disponible en la aplicación activa.')
            else:
                key = 'fragmentos_adjuntos'
                text = context_for(question, '', files, limit=VOICE_CONTEXT_LIMIT)
                if not text:
                    raise ValueError('No hay archivos adjuntos disponibles para este turno.')
        except (OSError, ValueError) as error:
            return self.error(str(error)), ''
        return json.dumps({key: text[:VOICE_CONTEXT_LIMIT]}, ensure_ascii=False), text[:VOICE_CONTEXT_LIMIT]

    @staticmethod
    def error(message):
        return json.dumps({'error': message}, ensure_ascii=False)
