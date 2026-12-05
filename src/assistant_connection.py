"""Asynchronous provider connection for the quick assistant."""
from dataclasses import dataclass
import json
import os
import re

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from agenda_tool import DEFINITION as AGENDA_DEFINITION, NAME as AGENDA_TOOL, instructions as agenda_instructions, requested_action
from assistant_prompts import BASE_INSTRUCTIONS, TEXT_INSTRUCTIONS

PROTOCOL = 'ciceron.assistant.v1'
ANTHROPIC = 'anthropic'
MAX_REPLY = 512_000
MAX_ANSWER = 24_000
OPENAI_SOL = 'gpt-6.2-sol'
OPENAI_LUNA = 'gpt-6-luna'
OPENAI_EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
RESPONSES = 'responses'
TEXT_PRESETS = {
    'openai': ('OpenAI', 'https://api.openai.com/v1/chat/completions', 'chat', 'gpt-6-luna'),
    'anthropic': ('Claude', 'https://api.anthropic.com/v1/messages', ANTHROPIC, 'claude-haiku-5-5'),
    'xai': ('Grok', 'https://api.x.ai/v1/chat/completions', 'chat', 'grok-4.7'),
}


def endpoint(value):
    url = QUrl(value, QUrl.ParsingMode.StrictMode)
    local = url.host().lower() in ('localhost', '127.0.0.1', '::1')
    if (not url.isValid() or not url.host() or url.userInfo() or url.hasFragment() or url.hasQuery()
            or not (url.scheme() == 'https' or (local and url.scheme() == 'http'))):
        raise ValueError('Indica una URL HTTPS completa o una dirección HTTP local.')
    return url


def network_request(url, token='', anthropic=False):
    request = QNetworkRequest(url)
    request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, 'application/json')
    request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    if token and not re.fullmatch(r'[!-~]{1,4096}', token):
        raise ValueError('La clave contiene caracteres inválidos.')
    if anthropic:
        request.setRawHeader(b'anthropic-version', b'2023-06-01')
        if token:
            request.setRawHeader(b'x-api-key', token.encode('ascii'))
    elif token:
        request.setRawHeader(b'Authorization', ('Bearer ' + token).encode('ascii'))
    return request


def connection_error(status, body=b''):
    if status == 200:
        return 'Se cortó la conexión antes de terminar. Puedes reintentar.'
    if status == 429:
        try:
            error = json.loads(body).get('error', {})
            if error.get('code') in ('insufficient_quota', 'credit_balance_exhausted'):
                return 'Sin saldo de API.'
        except (ValueError, AttributeError, TypeError):
            pass
        return 'Límite de solicitudes. Prueba más tarde.'
    hints = {
        401: 'Revisa la clave API.', 403: 'Revisa los permisos de la clave y el acceso al servicio.',
        404: 'Revisa la URL o el modelo.', 500: 'El servicio falló. Puedes reintentar más tarde.',
    }
    if not status:
        return 'No se pudo conectar al proveedor.'
    return f'El proveedor devolvió HTTP {status}. {hints.get(status, "")}'.rstrip()


@dataclass(frozen=True)
class Provider:
    url: str = ''
    mode: str = 'chat'
    model: str = ''
    token_env: str = ''
    profile: str = ''
    reasoning: str = ''

    @property
    def reasoning_levels(self):
        if self.profile == 'openai' and self.model in (OPENAI_LUNA, OPENAI_SOL):
            return (('none',) if self.model == OPENAI_LUNA else ()) + OPENAI_EFFORTS
        return ()

    @property
    def default_reasoning(self):
        return 'xhigh' if self.model == OPENAI_LUNA else 'medium'

    def validate(self):
        url = endpoint(self.url)
        if self.profile:
            preset = TEXT_PRESETS.get(self.profile)
            if preset is None or (self.url, self.mode) != preset[1:3]:
                raise ValueError('La URL y el protocolo deben coincidir con el proveedor elegido.')
        if self.mode not in ('chat', ANTHROPIC, PROTOCOL) or (self.mode != PROTOCOL and not self.model):
            raise ValueError('Indica un modelo para el proveedor de texto.')
        if self.token_env and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', self.token_env):
            raise ValueError('Indica el nombre de la variable de entorno que contiene la clave.')
        if self.reasoning and self.reasoning not in self.reasoning_levels:
            raise ValueError('El nivel de razonamiento no está disponible para este modelo.')
        return url

    @classmethod
    def preset(cls, profile, model='', *, reasoning=''):
        _, url, mode, default_model = TEXT_PRESETS[profile]
        return cls(url, mode, model or default_model, profile=profile, reasoning=reasoning)

    def payload(self, question, context, history, *, detailed=False, spoken=False):
        if self.mode == PROTOCOL:
            return {'protocol': PROTOCOL, 'question': question, 'context': context, 'history': history}
        prompt = question
        if context:
            prompt += '\n\nTexto adjunto por el usuario:\n' + context
        depth = ('Responde con detalle y estructura.' if detailed else
                 'Ajusta la extensión a la pregunta. Sé breve para dudas simples y desarrolla las explicaciones complejas. '
                 'Respeta la extensión que pida el usuario.')
        if spoken:
            depth = 'Contesta directamente en una a tres frases cortas, naturales al hablar, sin encabezados.'
        system = f'{depth} {BASE_INSTRUCTIONS}{TEXT_INSTRUCTIONS}'
        messages = [*history, {'role': 'user', 'content': prompt}]
        if self.mode == ANTHROPIC:
            return {'model': self.model, 'stream': True, 'max_tokens': 8192 if detailed else 4096,
                    'system': system, 'messages': messages}
        body = {'model': self.model, 'stream': True, 'messages': [{'role': 'system', 'content': system}, *messages]}
        if self.reasoning_levels:
            if spoken and self.model == OPENAI_LUNA:
                body.update(reasoning_effort='none', max_completion_tokens=192)
            else:
                body['reasoning_effort'] = self.reasoning or self.default_reasoning
        return body


def cited_output(response):
    parts = []
    for item in response['output']:
        if item['type'] != 'message':
            continue
        for content in item['content']:
            if content['type'] != 'output_text':
                continue
            text = content['text']
            links = {}
            for citation in content.get('annotations', ()):
                if citation.get('type') != 'url_citation':
                    continue
                url = citation.get('url', '')
                index = citation.get('end_index')
                if (isinstance(index, int) and 0 <= index <= len(text)
                        and re.fullmatch(r'https?://[^\s<>]+', url) and url not in links):
                    links[url] = index
            for number, (url, index) in reversed(list(enumerate(sorted(links.items(), key=lambda pair: pair[1]), 1))):
                text = text[:index] + f' [Fuente {number}](<{url}>)' + text[index:]
            parts.append(text)
    return '\n\n'.join(parts)


class AssistantConnection(QObject):
    chunk = Signal(str)
    answered = Signal(str)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.network = QNetworkAccessManager(self)
        self.reply = None
        self.agenda = None
        self.agenda_question = ''
        self.agenda_calls = []
        self.deadline = QTimer(self, interval=60_000, singleShot=True)
        self.deadline.timeout.connect(self.timeout)
        self.maximum = QTimer(self, interval=240_000, singleShot=True)
        self.maximum.timeout.connect(self.timeout)

    def send(self, provider, question, context, history, token='', *, detailed=False, spoken=False, web=False,
             voice_lookup=False):
        url = provider.validate()
        responses = bool(provider.reasoning_levels) and not spoken
        if web:
            if provider.profile != 'openai' or spoken:
                raise ValueError('La búsqueda web está disponible con OpenAI en el chat escrito.')
            responses = True
        if responses:
            url = QUrl('https://api.openai.com/v1/responses')
        token = os.environ.get(provider.token_env, '') if provider.token_env else token
        if provider.token_env and not token:
            raise ValueError('La variable de entorno de la clave no está disponible en Cicerón.')
        if provider.profile and not token:
            raise ValueError(f'Añade la clave API de {TEXT_PRESETS[provider.profile][0]} en Conexiones.')
        request = network_request(url, token, provider.mode == ANTHROPIC)
        self.cancel()
        self.buffer = bytearray()
        self.received = 0
        self.answer = ''
        self.complete = False
        self.limited = False
        self.event_data = []
        self.trailing_cr = False
        self.mode = RESPONSES if responses else provider.mode
        self.agenda_question = question if self.agenda is not None and responses and not web and requested_action(question) else ''
        self.agenda_calls = []
        payload = provider.payload(question, '' if web else context, [] if web else history,
                                   detailed=detailed, spoken=spoken)
        effort = payload.get('reasoning_effort')
        self.long_response = (detailed and provider.mode != PROTOCOL) or effort in ('high', 'xhigh', 'max') or web
        if responses:
            payload = {'model': provider.model, 'input': payload['messages'], 'stream': True, 'store': False}
            if self.agenda_question:
                # Agenda requests stay local to the reminder tool and this text turn.
                payload['tools'] = [dict(AGENDA_DEFINITION, strict=False)]
                payload['parallel_tool_calls'] = False
                payload['instructions'] = agenda_instructions()
            elif web or not context:
                payload['tools'] = [{'type': 'web_search'}]
                payload['tool_choice'] = 'required' if web else 'auto'
                payload['instructions'] = (
                    'Usa la búsqueda para datos actuales o verificaciones cuando ayude. '
                    'Respeta si el usuario pide evitarla y no incluyas datos privados en consultas web.')
                if web and voice_lookup:
                    payload['max_tool_calls'] = 3
                    payload['instructions'] += (
                        ' La voz puede deformar nombres. Busca pistas distintivas y variantes fonéticas, '
                        'sin exigir coincidencias literales. Si hay dos entidades, verifica el vínculo en una '
                        'obra o fuente fiable. Da el hallazgo, la grafía correcta y la fuente, sin preámbulo.')
            if effort:
                payload['reasoning'] = {'effort': effort}
        reply = self.network.post(request, json.dumps(payload).encode())
        self.reply = reply
        reply.readyRead.connect(lambda: self.read(reply))
        reply.finished.connect(lambda: self.finish(reply))
        self.deadline.start(120_000 if self.long_response else 60_000)
        if self.long_response:
            self.maximum.start()

    def cancel(self):
        self.deadline.stop()
        self.maximum.stop()
        reply, self.reply = self.reply, None
        if reply is not None:
            reply.abort()
            reply.deleteLater()

    def stop_with_error(self, message):
        self.cancel()
        self.failed.emit(message)

    def timeout(self):
        self.stop_with_error('El proveedor tardó demasiado. Puedes reintentar.')

    def read(self, reply):
        if reply is not self.reply:
            return
        data = bytes(reply.readAll())
        self.received += len(data)
        if self.received > MAX_REPLY:
            self.stop_with_error('La respuesta supera el tamaño admitido.')
            return
        if not self.is_stream(reply) or reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) != 200:
            self.buffer.extend(data)
            return
        try:
            if not data:
                return
            if self.trailing_cr and data.startswith(b'\n'):
                data = data[1:]
            self.trailing_cr = data.endswith(b'\r')
            lines = data.replace(b'\r\n', b'\n').replace(b'\r', b'\n').split(b'\n')
            for line in lines[:-1]:
                self.buffer.extend(line)
                self.stream_line(bytes(self.buffer))
                if reply is not self.reply:
                    return
                self.buffer.clear()
            self.buffer.extend(lines[-1])
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            self.stop_with_error('El proveedor devolvió un flujo de respuesta inválido.')

    def stream_line(self, line):
        if line.startswith(b'data:'):
            self.event_data.append(line[5:].lstrip(b' '))
        elif not line and self.event_data:
            fields, self.event_data = self.event_data, []
            payload = b'\n'.join(fields).strip()
            if len(fields) > 1:
                try:
                    json.loads(payload)
                except ValueError:
                    # Some compatible endpoints omit blank lines between whole events.
                    reply = self.reply
                    for field in fields:
                        if self.reply is not reply:
                            return
                        self.stream_payload(field.strip())
                    return
            self.stream_payload(payload)

    def stream_payload(self, payload):
        if payload == b'[DONE]':
            self.complete = True
            return
        if not payload:
            return
        event = json.loads(payload)
        if event.get('type') == 'error' or event.get('error'):
            raise ValueError('Stream error')
        if self.mode == RESPONSES:
            kind = event.get('type')
            if kind == 'response.output_text.delta':
                self.add_text(event['delta'])
            elif kind in ('response.completed', 'response.incomplete'):
                self.complete = True
                self.limited = kind == 'response.incomplete'
                self.capture_agenda_calls(event['response'])
                complete = cited_output(event['response'])
                if complete:
                    if len(complete) > MAX_ANSWER:
                        raise ValueError('Invalid answer')
                    self.answer = complete
            elif kind == 'response.failed':
                raise ValueError('Responses error')
        elif self.mode == ANTHROPIC:
            delta = event.get('delta', {})
            self.limited |= delta.get('stop_reason') == 'max_tokens'
            self.complete |= event.get('type') == 'message_stop'
            if event.get('type') == 'content_block_delta' and delta.get('type') == 'text_delta':
                self.add_text(delta['text'])
        elif event.get('choices'):
            choice = event['choices'][0]
            self.complete |= bool(choice.get('finish_reason'))
            self.limited |= choice.get('finish_reason') in ('length', 'content_filter')
            self.add_text(choice.get('delta', {}).get('content') or '')

    def is_stream(self, reply):
        return self.mode != PROTOCOL and b'text/event-stream' in bytes(reply.rawHeader('Content-Type')).lower()

    def add_text(self, text):
        if not isinstance(text, str) or len(text) + len(self.answer) > MAX_ANSWER:
            raise ValueError('Invalid answer')
        self.answer += text
        if text:
            if self.long_response and self.reply is not None:
                self.deadline.start()
            if not self.agenda_question:
                self.chunk.emit(text)

    def capture_agenda_calls(self, response):
        if self.agenda_question:
            self.agenda_calls = [item for item in response['output'] if item['type'] == 'function_call']

    def agenda_answer(self):
        if len(self.agenda_calls) != 1 or self.agenda_calls[0].get('name') != AGENDA_TOOL:
            raise ValueError('Solicitud de Agenda incompatible.')
        arguments = json.loads(self.agenda_calls[0]['arguments'])
        result = json.loads(self.agenda.run(arguments, self.agenda_question))
        return result.get('respuesta') or result['error']

    def finish(self, reply):
        if reply is not self.reply:
            return
        self.read(reply)
        if reply is not self.reply:
            return
        self.deadline.stop()
        self.maximum.stop()
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        error = reply.error()
        streaming = self.is_stream(reply)
        reply.deleteLater()
        if error != QNetworkReply.NetworkError.NoError or status != 200:
            self.reply = None
            self.failed.emit(connection_error(status, self.buffer))
            return
        try:
            if streaming:
                if self.buffer:
                    self.stream_line(bytes(self.buffer))
                self.stream_line(b'')
                if reply is not self.reply:
                    return
                if not self.complete:
                    raise ValueError('Incomplete stream')
            else:
                data = json.loads(self.buffer)
                if self.mode == PROTOCOL:
                    if data['protocol'] != PROTOCOL:
                        raise ValueError('Protocol mismatch')
                    self.add_text(data['answer'])
                elif self.mode == RESPONSES:
                    self.limited = data.get('status') == 'incomplete'
                    self.capture_agenda_calls(data)
                    self.add_text(cited_output(data))
                elif self.mode == ANTHROPIC:
                    self.limited = data.get('stop_reason') == 'max_tokens'
                    self.add_text(''.join(block['text'] for block in data['content'] if block['type'] == 'text'))
                else:
                    self.limited = data['choices'][0].get('finish_reason') in ('length', 'content_filter')
                    self.add_text(data['choices'][0]['message']['content'])
            if reply is not self.reply:
                return
            if self.agenda_calls and not self.limited:
                self.answer = self.agenda_answer()
            if not self.answer.strip():
                raise ValueError('Empty answer')
        except (ValueError, AttributeError, KeyError, TypeError, IndexError):
            self.reply = None
            self.deadline.stop()
            self.failed.emit('El proveedor devolvió una respuesta incompleta o incompatible.')
            return
        self.reply = None
        self.deadline.stop()
        if self.limited:
            self.failed.emit('El proveedor interrumpió la respuesta al alcanzar un límite.')
        else:
            self.answered.emit(self.answer)
