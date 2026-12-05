"""Routes and Windows-protected credentials for the assistant."""
from base64 import b64decode, b64encode
import ctypes
from ctypes import wintypes
from dataclasses import asdict, dataclass, field, replace
import json
import os
import re

from app_packages import atomic_json
from assistant_connection import OPENAI_LUNA, OPENAI_SOL, Provider, endpoint


KEY_PROVIDERS = {
    'openai': ('OpenAI', 'OPENAI_API_KEY'),
    'anthropic': ('Claude', 'ANTHROPIC_API_KEY'),
    'xai': ('Grok', 'XAI_API_KEY'),
}
REALTIME_REASONING_LEVELS = ('minimal', 'low', 'medium', 'high', 'xhigh')
DEFAULT_REALTIME_REASONING = 'medium'
REALTIME_MODELS = ('gpt-realtime-2.1', 'gpt-realtime-2.1-mini')
REASONING_LABELS = {'none': 'Sin razonamiento', 'minimal': 'Mínimo', 'low': 'Bajo', 'medium': 'Medio',
                    'high': 'Alto', 'xhigh': 'Muy alto', 'max': 'Máximo'}
AUDIO_PRESETS = {
    'dictate': {
        'openai': ('https://api.openai.com/v1/audio/transcriptions', 'gpt-transcribe', ''),
        'xai': ('https://api.x.ai/v1/stt', 'grok-voice-transcribe-2.0', ''),
    },
    'read': {
        'openai': ('https://api.openai.com/v1/audio/speech', 'gpt-4o-mini-tts', 'marin'),
        'xai': ('https://api.x.ai/v1/tts', '', 'eve'),
    },
}
REALTIME_VOICES = ('cedar', 'marin')


@dataclass(frozen=True)
class AudioRoute:
    service: str = 'windows'
    model: str = ''
    voice: str = ''
    url: str = ''
    token_env: str = ''

    def target(self, capability):
        if self.service == 'windows':
            return None
        if self.service == 'custom':
            if not self.model or (capability == 'read' and not self.voice):
                raise ValueError('Completa el modelo y, para la lectura, la voz.')
            if self.token_env and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', self.token_env):
                raise ValueError('Indica el nombre de la variable de entorno de la clave.')
            return endpoint(self.url), self.model, self.voice
        preset = AUDIO_PRESETS[capability].get(self.service)
        if preset is None:
            raise ValueError('El servicio elegido no admite esta función de voz.')
        url, model, voice = preset
        return endpoint(url), self.model or model, self.voice or voice


class DataBlob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]


def windows_secret(value, *, protect):
    if os.name != 'nt':
        raise ValueError('Para guardar claves se necesita la protección de Windows.')
    source = ctypes.create_string_buffer(value)
    original = DataBlob(len(value), ctypes.cast(source, ctypes.c_void_p))
    result = DataBlob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    operation = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    operation.argtypes = (ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob))
    operation.restype = wintypes.BOOL
    if not operation(ctypes.byref(original), None, None, None, None, 1, ctypes.byref(result)):
        raise ValueError('Windows no pudo proteger la clave.' if protect else
                         'Vuelve a ingresar la clave con esta cuenta de Windows.')
    release = ctypes.WinDLL('kernel32').LocalFree
    release.argtypes = (ctypes.c_void_p,)
    release.restype = ctypes.c_void_p
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(result.data, 0, result.size)
        release(result.data)


def read_fields(model, value):
    if not isinstance(value, dict) or not all(isinstance(item, str) for item in value.values()):
        raise ValueError('Configuración de conexiones inválida.')
    return model(**value)


@dataclass(frozen=True)
class AssistantSettings:
    text: Provider = Provider()
    dictate: AudioRoute = AudioRoute()
    read: AudioRoute = AudioRoute()
    keys: dict = field(default_factory=dict, repr=False)
    realtime: bool = False
    realtime_voice: str = 'cedar'
    realtime_reasoning: str = DEFAULT_REALTIME_REASONING
    text_reasoning: dict = field(default_factory=dict)
    realtime_model: str = REALTIME_MODELS[0]

    @classmethod
    def load(cls, path):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return cls()
        if not isinstance(data, dict):
            raise ValueError('Configuración de conexiones inválida.')
        if 'version' not in data:
            settings = cls(text=read_fields(Provider, data))
        elif data['version'] == 1:
            keys = data.get('keys', {})
            if not isinstance(keys, dict) or any(key not in KEY_PROVIDERS or not isinstance(value, str)
                                                 for key, value in keys.items()):
                raise ValueError('Configuración de claves inválida.')
            text = read_fields(Provider, data['text'])
            dictate = read_fields(AudioRoute, data['dictate'])
            realtime = data.get('realtime', text.profile == 'openai' and dictate.service == 'openai')
            if not isinstance(realtime, bool):
                raise ValueError('Configuración de voz rápida inválida.')
            voice = data.get('realtime_voice', 'cedar')
            read = read_fields(AudioRoute, data['read'])
            if 'realtime' not in data and realtime and read.service == 'windows':
                read = AudioRoute('openai', voice=voice)
            settings = cls(text, dictate, read, keys, realtime, voice,
                           data.get('realtime_reasoning', DEFAULT_REALTIME_REASONING),
                           data.get('text_reasoning', {}), data.get('realtime_model', REALTIME_MODELS[0]))
        else:
            raise ValueError('La versión de la configuración es incompatible.')
        settings.validate()
        return settings

    def validate(self):
        if self.realtime_model not in REALTIME_MODELS:
            raise ValueError('El modelo de voz en directo no está disponible.')
        if self.realtime_voice not in REALTIME_VOICES:
            raise ValueError('Selecciona una voz de OpenAI disponible.')
        if self.realtime_reasoning not in REALTIME_REASONING_LEVELS:
            raise ValueError('El nivel de razonamiento de voz no está disponible.')
        if not isinstance(self.text_reasoning, dict) or any(
                model not in (OPENAI_LUNA, OPENAI_SOL)
                or effort not in Provider.preset('openai', model).reasoning_levels
                for model, effort in self.text_reasoning.items()):
            raise ValueError('El nivel de razonamiento de texto no está disponible.')
        if self.text.url:
            self.text.validate()
        self.dictate.target('dictate')
        self.read.target('read')

    def effective_text(self, provider):
        if not provider.reasoning_levels:
            return provider
        return replace(provider, reasoning=self.text_reasoning.get(provider.model, provider.reasoning))

    def token(self, provider, changes=None):
        if not provider:
            return ''
        if changes is not None and provider in changes:
            return changes[provider] or os.environ.get(KEY_PROVIDERS[provider][1], '')
        encrypted = self.keys.get(provider)
        if encrypted:
            try:
                return windows_secret(b64decode(encrypted, validate=True), protect=False).decode('ascii')
            except ValueError as error:
                raise ValueError(f'Vuelve a ingresar la clave API de {KEY_PROVIDERS[provider][0]} en Conexiones.') from error
        return os.environ.get(KEY_PROVIDERS[provider][1], '')

    def save(self, path, changes):
        self.validate()
        keys = dict(self.keys)
        for provider, value in changes.items():
            if not value:
                keys.pop(provider, None)
                continue
            if not re.fullmatch(r'[!-~]{1,4096}', value):
                raise ValueError('Revisa la clave. Los espacios y saltos de línea no son válidos.')
            keys[provider] = b64encode(windows_secret(value.encode('ascii'), protect=True)).decode('ascii')
        atomic_json(path, {**asdict(self), 'version': 1, 'keys': keys})
        return replace(self, keys=keys)
