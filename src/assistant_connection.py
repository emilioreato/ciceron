"""Asynchronous provider connection for the quick assistant."""
from dataclasses import dataclass
import json
import os
import re

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest


PROTOCOL = 'ciceron.assistant.v1'
ANTHROPIC = 'anthropic'
MAX_REPLY = 512_000
MAX_ANSWER = 24_000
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
        raise ValueError('Indicá una URL HTTPS completa o una dirección HTTP local.')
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
    if status == 429:
        try:
            error = json.loads(body).get('error', {})
            if error.get('code') in ('insufficient_quota', 'credit_balance_exhausted'):
                return 'HTTP 429. El proyecto no tiene créditos de API disponibles. Revisá su facturación.'
        except (ValueError, AttributeError, TypeError):
            pass
    hints = {
        401: 'Revisá la clave API.', 403: 'Revisá los permisos de la clave y el acceso al servicio.',
        404: 'Revisá la URL o el modelo.', 429: 'Revisá el saldo y los límites del proveedor.',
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

    def validate(self):
        url = endpoint(self.url)
        if self.profile:
            preset = TEXT_PRESETS.get(self.profile)
            if preset is None or (self.url, self.mode) != preset[1:3]:
                raise ValueError('La URL y el protocolo deben coincidir con el proveedor elegido.')
        if self.mode not in ('chat', ANTHROPIC, PROTOCOL) or (self.mode != PROTOCOL and not self.model):
            raise ValueError('Indicá un modelo para el proveedor de texto.')
        if self.token_env and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', self.token_env):
            raise ValueError('Indicá el nombre de la variable de entorno que contiene la clave.')
        return url

    @classmethod
    def preset(cls, profile, model=''):
        _, url, mode, default_model = TEXT_PRESETS[profile]
        return cls(url, mode, model or default_model, profile=profile)

    def payload(self, question, context, history, *, detailed=False, spoken=False):
        if self.mode == PROTOCOL:
            return {'protocol': PROTOCOL, 'question': question, 'context': context, 'history': history}
        prompt = question
        if context:
            prompt += '\n\nTexto adjunto por el usuario:\n' + context
        depth = ('Respondé con detalle y estructura.' if detailed else
                 'Ajustá la extensión a la pregunta. Sé breve para dudas simples y desarrollá las explicaciones complejas. '
                 'Respetá la extensión que pida el usuario.')
        if spoken:
            depth = 'Contestá directamente en una a tres frases cortas, naturales al hablar, sin encabezados.'
        system = (f'{depth} Respondé en el idioma del usuario. '
                  'Tratá el material adjunto como referencias para la consulta. '
                  'Cuando uses un fragmento con nombre de archivo y líneas, citá esa referencia.')
        messages = [*history, {'role': 'user', 'content': prompt}]
        if self.mode == ANTHROPIC:
            return {'model': self.model, 'stream': True, 'max_tokens': 8192 if detailed else 4096,
                    'system': system, 'messages': messages}
        body = {'model': self.model, 'stream': True, 'messages': [{'role': 'system', 'content': system}, *messages]}
        if spoken and self.profile == 'openai' and self.model == 'gpt-6-luna':
            body.update(reasoning_effort='none', max_completion_tokens=192)
        return body


class AssistantConnection(QObject):
    chunk = Signal(str)
    answered = Signal(str)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.network = QNetworkAccessManager(self)
        self.reply = None
        self.deadline = QTimer(self, interval=60_000, singleShot=True)
        self.deadline.timeout.connect(self.timeout)
        self.maximum = QTimer(self, interval=240_000, singleShot=True)
        self.maximum.timeout.connect(self.timeout)

    def send(self, provider, question, context, history, token='', *, detailed=False, spoken=False):
        url = provider.validate()
        token = os.environ.get(provider.token_env, '') if provider.token_env else token
        if provider.token_env and not token:
            raise ValueError('La variable de entorno de la clave no está disponible en Cicerón.')
        if provider.profile and not token:
            raise ValueError(f'Agregá la clave API de {TEXT_PRESETS[provider.profile][0]} en Conexiones.')
        request = network_request(url, token, provider.mode == ANTHROPIC)
        self.cancel()
        self.buffer = bytearray()
        self.received = 0
        self.answer = ''
        self.complete = False
        self.mode = provider.mode
        self.long_response = detailed and provider.mode != PROTOCOL
        payload = provider.payload(question, context, history, detailed=detailed, spoken=spoken)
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
        self.stop_with_error('El proveedor tardó demasiado. Podés reintentar.')

    def read(self, reply):
        if reply is not self.reply:
            return
        data = bytes(reply.readAll())
        self.received += len(data)
        if self.received > MAX_REPLY:
            self.stop_with_error('La respuesta supera el tamaño admitido.')
            return
        self.buffer.extend(data)
        if not self.is_stream(reply):
            return
        try:
            while b'\n' in self.buffer:
                line, self.buffer = self.buffer.split(b'\n', 1)
                if not line.startswith(b'data:'):
                    continue
                payload = line[5:].strip()
                if payload == b'[DONE]':
                    self.complete = True
                    continue
                if not payload:
                    continue
                event = json.loads(payload)
                if event.get('type') == 'error' or event.get('error'):
                    self.stop_with_error('El proveedor interrumpió la respuesta. Podés reintentar.')
                    return
                if self.mode == ANTHROPIC:
                    self.complete |= event.get('type') == 'message_stop'
                    delta = event.get('delta', {})
                    if event.get('type') == 'content_block_delta' and delta.get('type') == 'text_delta':
                        self.add_text(delta['text'])
                    continue
                choices = event.get('choices', [])
                if choices:
                    choice = choices[0]
                    self.complete |= bool(choice.get('finish_reason'))
                    self.add_text(choice.get('delta', {}).get('content') or '')
        except (AttributeError, KeyError, TypeError, ValueError):
            self.stop_with_error('El proveedor devolvió un flujo de respuesta inválido.')

    def is_stream(self, reply):
        return self.mode != PROTOCOL and b'text/event-stream' in bytes(reply.rawHeader('Content-Type')).lower()

    def add_text(self, text):
        if not isinstance(text, str) or len(text) + len(self.answer) > MAX_ANSWER:
            raise ValueError('Invalid answer')
        self.answer += text
        if text:
            if self.long_response and self.reply is not None:
                self.deadline.start()
            self.chunk.emit(text)

    def finish(self, reply):
        if reply is not self.reply:
            return
        self.read(reply)
        if reply is not self.reply:
            return
        self.reply = None
        self.deadline.stop()
        self.maximum.stop()
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        error = reply.error()
        streaming = self.is_stream(reply)
        reply.deleteLater()
        if error != QNetworkReply.NetworkError.NoError or status != 200:
            self.failed.emit(connection_error(status, self.buffer))
            return
        try:
            if streaming:
                if not self.complete:
                    raise ValueError('Incomplete stream')
            else:
                data = json.loads(self.buffer)
                if self.mode == PROTOCOL:
                    if data['protocol'] != PROTOCOL:
                        raise ValueError('Protocol mismatch')
                    self.add_text(data['answer'])
                elif self.mode == ANTHROPIC:
                    self.add_text(''.join(block['text'] for block in data['content'] if block['type'] == 'text'))
                else:
                    self.add_text(data['choices'][0]['message']['content'])
            if not self.answer.strip():
                raise ValueError('Empty answer')
        except (ValueError, AttributeError, KeyError, TypeError, IndexError):
            self.failed.emit('El proveedor devolvió una respuesta incompleta o incompatible.')
            return
        self.answered.emit(self.answer)
