"""Configuration dialog for independent text, dictation and reading routes."""
from time import monotonic

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from assistant_audio import AudioConnection, CaptureWorker, Microphone, SAMPLE_RATE, audio_level, audio_token, pcm_wave
from assistant_connection import ANTHROPIC, PROTOCOL, TEXT_PRESETS, AssistantConnection, Provider
from assistant_settings import (AUDIO_PRESETS, KEY_PROVIDERS, REALTIME_MODELS, REALTIME_REASONING_LEVELS, REALTIME_VOICES,
                                REASONING_LABELS, AssistantSettings, AudioRoute)
from assistant_voice import AssistantVoice


VOICE_SAMPLE = 'Hola, soy el asistente de Cicerón. Esta es una prueba de lectura.'


def fields(page, *rows):
    editor = QFormLayout(page)
    editor.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    editor.setContentsMargins(2, 14, 2, 4)
    editor.setSpacing(10)
    for name, widget in rows:
        editor.addRow(name, widget)
    return editor


class TextSetup(QWidget):
    def __init__(self, provider):
        super().__init__()
        self.models = {provider.profile or 'custom': provider.model}
        self.previous = None
        self.service = QComboBox()
        self.service.addItem('Sin conexión de texto', '')
        for key, (name, _, _, _) in TEXT_PRESETS.items():
            self.service.addItem(name, key)
        self.service.addItem('Otro servicio o puente local', 'custom')
        self.model = QLineEdit()
        self.protocol = QComboBox()
        self.protocol.addItem('Chat Completions', 'chat')
        self.protocol.addItem('Mensajes de Claude', ANTHROPIC)
        self.protocol.addItem('Puente Cicerón', PROTOCOL)
        self.protocol.setCurrentIndex(max(0, self.protocol.findData(provider.mode)))
        self.url = QLineEdit(provider.url if not provider.profile else '')
        self.url.setPlaceholderText('http://127.0.0.1:11434/v1/chat/completions')
        self.token = QLineEdit(provider.token_env)
        self.token.setPlaceholderText('Opcional')
        self.reasoning = QComboBox()
        self.reasoning.addItem('Predeterminado del modelo', '')
        fields(self, ('Proveedor de texto', self.service), ('Modelo', self.model), ('Razonamiento', self.reasoning),
               ('Protocolo', self.protocol),
               ('URL', self.url), ('Variable de la clave', self.token))
        self.service.setCurrentIndex(self.service.findData(provider.profile or ('custom' if provider.url else '')))
        self.service.currentIndexChanged.connect(self.refresh)
        self.protocol.currentIndexChanged.connect(self.refresh)
        self.model.textChanged.connect(self.refresh_reasoning)
        self.refresh()
        self.reasoning.setCurrentIndex(max(0, self.reasoning.findData(provider.reasoning)))

    def refresh(self):
        service = self.service.currentData()
        if self.previous != service:
            if self.previous is not None:
                self.models[self.previous] = self.model.text()
            self.model.setText(self.models.get(service, ''))
            self.previous = service
        self.model.setPlaceholderText(TEXT_PRESETS[service][3] if service in TEXT_PRESETS else '')
        custom = service == 'custom'
        for widget in (self.protocol, self.url, self.token):
            self.layout().setRowVisible(widget, custom)
        self.layout().setRowVisible(self.model, bool(service) and (not custom or self.protocol.currentData() != PROTOCOL))
        self.refresh_reasoning()

    def refresh_reasoning(self):
        selected = self.reasoning.currentData()
        service = self.service.currentData()
        levels = Provider.preset(service, self.model.text().strip()).reasoning_levels if service in TEXT_PRESETS else ()
        self.reasoning.clear()
        self.reasoning.addItem('Predeterminado del modelo' if levels else 'Lo gestiona el proveedor', '')
        for level in levels:
            self.reasoning.addItem(REASONING_LABELS[level], level)
        self.reasoning.setEnabled(bool(levels))
        self.reasoning.setCurrentIndex(max(0, self.reasoning.findData(selected)))

    def route(self):
        service = self.service.currentData()
        if service in TEXT_PRESETS:
            return Provider.preset(service, self.model.text().strip(), reasoning=self.reasoning.currentData())
        if service == 'custom':
            route = Provider(self.url.text().strip(), self.protocol.currentData(), self.model.text().strip(),
                             self.token.text().strip())
            route.validate()
            return route
        return Provider()


class AudioSetup(QWidget):
    def __init__(self, capability, route):
        super().__init__()
        self.capability = capability
        self.presets = AUDIO_PRESETS[capability]
        self.values = {route.service: (route.model, route.voice)}
        self.previous = None
        self.service = QComboBox()
        self.service.addItem('Windows · en este equipo', 'windows')
        for key in self.presets:
            self.service.addItem(KEY_PROVIDERS[key][0], key)
        self.service.addItem('Otro servicio compatible', 'custom')
        self.model = QLineEdit()
        self.voice = QLineEdit()
        self.url = QLineEdit(route.url)
        self.token = QLineEdit(route.token_env)
        self.token.setPlaceholderText('Opcional')
        form = fields(self, ('Servicio', self.service), ('Modelo', self.model), ('Voz', self.voice),
                      ('URL', self.url), ('Variable de la clave', self.token))
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        form.addRow(self.hint)
        self.service.setCurrentIndex(self.service.findData(route.service))
        self.service.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self):
        service = self.service.currentData()
        if self.previous is not None:
            self.values[self.previous] = self.model.text(), self.voice.text()
        model, voice = self.values.get(service, ('', ''))
        self.model.setText(model)
        self.voice.setText(voice)
        self.previous = service
        _, default_model, default_voice = self.presets.get(service, ('', '', ''))
        self.model.setPlaceholderText(default_model)
        self.voice.setPlaceholderText(default_voice)
        custom = service == 'custom'
        for widget, visible in ((self.model, custom or bool(default_model)),
                                (self.voice, self.capability == 'read' and service != 'windows'),
                                (self.url, custom), (self.token, custom)):
            self.layout().setRowVisible(widget, visible)
        if service == 'windows':
            hint = 'Usa las voces en español instaladas en Windows.'
        elif self.capability == 'dictate':
            hint = 'Al terminar el dictado, se envía el audio al servicio elegido. Puedes editar el texto antes de preguntar.'
        else:
            hint = 'Al pulsar Leer en voz alta, se envía la respuesta elegida al servicio para generar una voz sintética.'
        self.hint.setText(hint)

    def route(self):
        service = self.service.currentData()
        if service == 'windows':
            return AudioRoute()
        model = self.model.text().strip() if service != 'xai' or self.capability == 'dictate' else ''
        voice = self.voice.text().strip() if self.capability == 'read' else ''
        if service == 'custom':
            return AudioRoute(service, model, voice, self.url.text().strip(), self.token.text().strip())
        return AudioRoute(service, model, voice)


class ConnectionSetup(QDialog):
    def __init__(self, parent, path, settings):
        super().__init__(parent)
        self.setWindowTitle('Conexiones del asistente')
        self.path = path
        self.settings = settings
        self.testing = False
        self.text_check = AssistantConnection(self)
        self.text_check.answered.connect(lambda _: self.finish_test('El modelo respondió correctamente.'))
        self.text_check.failed.connect(self.finish_test)
        self.dictate_check = AudioConnection(self)
        self.dictate_check.transcript.connect(lambda _: self.finish_test('El servicio procesó la muestra de audio.'))
        self.dictate_check.failed.connect(self.finish_test)
        self.voice_check = AssistantVoice(self)
        self.voice_check.reading.connect(lambda *_: self.error.setText('Reproduciendo la muestra…'))
        self.voice_check.spoken.connect(lambda: self.finish_test('Se completó la prueba de lectura.'))
        self.voice_check.failed.connect(self.finish_test)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        self.tabs = QTabWidget()
        self.tabs.setObjectName('assistantTabs')
        self.tabs.setDocumentMode(True)
        self.text_setup = TextSetup(settings.effective_text(settings.text))
        self.dictate_setup = AudioSetup('dictate', settings.dictate)
        self.read_setup = AudioSetup('read', settings.read)
        self.mic_probe = None
        self.mic_timer = QTimer(self, interval=50)
        self.mic_timer.timeout.connect(self.check_microphone)
        self.mic_button = QPushButton('Probar micrófono en este equipo')
        self.mic_button.setToolTip('Escucha durante tres segundos sin enviar ni guardar audio.')
        self.mic_button.clicked.connect(self.test_microphone)
        self.dictate_setup.layout().addRow(self.mic_button)
        self.realtime_option = QCheckBox('Conversación en directo con OpenAI')
        self.realtime_option.setChecked(settings.realtime)
        self.realtime_option.setToolTip(
            'Muestra subtítulos en directo. La gota pausa y reanuda la escucha y la reproducción. '
            'Envía audio a OpenAI y consume saldo por el audio de entrada y salida.')
        self.dictate_setup.layout().addRow(self.realtime_option)
        self.realtime_voice = QComboBox()
        for voice in REALTIME_VOICES:
            self.realtime_voice.addItem(voice.capitalize(), voice)
        self.realtime_voice.setCurrentIndex(self.realtime_voice.findData(settings.realtime_voice))
        self.dictate_setup.layout().addRow('Voz de conversación', self.realtime_voice)
        self.realtime_model = QComboBox()
        self.realtime_model.addItem('Realtime 2.1 (completo)', REALTIME_MODELS[0])
        self.realtime_model.addItem('Realtime 2.1 Mini (económico)', REALTIME_MODELS[1])
        self.realtime_model.setCurrentIndex(self.realtime_model.findData(settings.realtime_model))
        self.dictate_setup.layout().addRow('Modelo de voz en directo', self.realtime_model)
        self.realtime_reasoning = QComboBox()
        for level in REALTIME_REASONING_LEVELS:
            self.realtime_reasoning.addItem(REASONING_LABELS[level], level)
        self.realtime_reasoning.setCurrentIndex(self.realtime_reasoning.findData(settings.realtime_reasoning))
        self.dictate_setup.layout().addRow('Razonamiento en directo', self.realtime_reasoning)
        self.tabs.addTab(self.text_setup, 'Texto')
        self.tabs.addTab(self.dictate_setup, 'Dictado')
        self.tabs.addTab(self.read_setup, 'Lectura')
        credentials = QWidget()
        form = fields(credentials)
        self.credentials = {}
        for provider, (name, variable) in KEY_PROVIDERS.items():
            entry = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
            entry.setAccessibleName(f'Clave API de {name}')
            entry.setMaxLength(4096)
            entry.setPlaceholderText('Guardada · escribí para reemplazar' if provider in settings.keys else variable)
            remove = QCheckBox('Quitar')
            remove.setAccessibleName(f'Quitar clave API de {name}')
            remove.setVisible(provider in settings.keys)
            remove.toggled.connect(entry.setDisabled)
            row = QHBoxLayout()
            row.addWidget(entry, 1)
            row.addWidget(remove)
            form.addRow(name, row)
            self.credentials[provider] = entry, remove
        protection = QLabel('Las claves guardadas se cifran para tu cuenta de Windows. '
                            'Si dejás un campo vacío, se conserva la clave guardada o se usa la variable indicada.')
        protection.setWordWrap(True)
        form.addRow(protection)
        self.tabs.addTab(credentials, 'Claves API')
        layout.addWidget(self.tabs)
        self.test_hint = QLabel()
        self.test_hint.setWordWrap(True)
        layout.addWidget(self.test_hint)
        self.error = QLabel()
        self.error.setAccessibleName('Resultado de la conexión')
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setText('Guardar')
        self.save_button.setObjectName('primary')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('Cancelar')
        self.test_button = buttons.addButton('Probar', QDialogButtonBox.ButtonRole.ActionRole)
        self.test_button.setAutoDefault(False)
        self.test_button.clicked.connect(self.test_connection)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.save)
        self.economical_button = buttons.addButton('OpenAI económico', QDialogButtonBox.ButtonRole.ActionRole)
        self.economical_button.setAutoDefault(False)
        self.economical_button.clicked.connect(self.use_economical_openai)
        layout.addWidget(buttons)
        self.tabs.currentChanged.connect(self.refresh_test)
        for page in (self.text_setup, self.dictate_setup, self.read_setup):
            page.service.currentIndexChanged.connect(self.refresh_test)
            page.model.textEdited.connect(self.error.clear)
            page.url.textEdited.connect(self.error.clear)
            page.token.textEdited.connect(self.error.clear)
        self.text_setup.protocol.currentIndexChanged.connect(self.error.clear)
        self.text_setup.service.currentIndexChanged.connect(self.refresh_realtime)
        self.realtime_option.toggled.connect(self.refresh_realtime)
        self.read_setup.voice.textEdited.connect(self.error.clear)
        self.finished.connect(self.cancel_test)
        self.refresh_test()
        self.refresh_realtime()
        self.resize(535, self.sizeHint().height())

    def use_economical_openai(self):
        for page, provider in ((self.text_setup, 'openai'), (self.dictate_setup, 'openai'), (self.read_setup, 'windows')):
            page.service.setCurrentIndex(page.service.findData(provider))
        self.text_setup.model.clear()
        self.dictate_setup.model.clear()
        self.realtime_option.setChecked(False)
        self.tabs.setCurrentIndex(3)
        self.credentials['openai'][0].setFocus()
        self.error.setText('Luna · Dictado de OpenAI · Voz de Windows')

    def refresh_realtime(self):
        self.realtime_option.setEnabled(self.text_setup.service.currentData() == 'openai')
        self.dictate_setup.layout().setRowVisible(
            self.realtime_voice, self.realtime_option.isEnabled() and self.realtime_option.isChecked())
        self.dictate_setup.layout().setRowVisible(self.realtime_reasoning, self.realtime_option.isEnabled())
        self.dictate_setup.layout().setRowVisible(self.realtime_model, self.realtime_option.isEnabled())

    def refresh_test(self):
        self.error.clear()
        page = self.tabs.currentWidget()
        hint = ''
        if page is self.text_setup and page.service.currentData():
            hint = 'La prueba envía una pregunta de ejemplo y puede consumir saldo.'
        elif page is self.dictate_setup and page.service.currentData() != 'windows':
            hint = 'La prueba remota envía una muestra de silencio y puede consumir saldo.'
        elif page is self.read_setup:
            hint = ('La prueba lee una frase en este equipo.' if page.service.currentData() == 'windows' else
                    'La prueba envía y lee una frase de ejemplo. Puede consumir saldo.')
        self.test_button.setVisible(bool(hint))
        self.test_hint.setVisible(bool(hint))
        self.test_hint.setText(hint)

    def pending_keys(self):
        return {provider: '' if remove.isChecked() else entry.text().strip()
                for provider, (entry, remove) in self.credentials.items()
                if remove.isChecked() or entry.text().strip()}

    def set_testing(self, active):
        self.testing = active
        self.tabs.setEnabled(not active)
        self.save_button.setEnabled(not active)
        self.economical_button.setEnabled(not active)
        self.test_button.setText('Detener prueba' if active else 'Probar')

    def test_microphone(self):
        if self.testing:
            return
        try:
            self.mic_probe = CaptureWorker(lambda: Microphone(max_seconds=3))
        except (ValueError, RuntimeError) as error:
            self.error.setText(str(error))
            return
        self.mic_frames = 0
        self.mic_heard = False
        self.set_testing(True)
        self.test_button.show()
        self.error.setText('Abriendo el micrófono…')
        self.mic_timer.start()

    def check_microphone(self):
        probe = self.mic_probe
        try:
            probe.poll()
            if not probe.ready.is_set():
                return
            data = probe.drain()
            self.mic_frames += len(data) // 2
            self.mic_heard |= audio_level(data) >= .09
            self.error.setText('Se detecta sonido.' if self.mic_heard else 'Escuchando… Habla para comprobar el nivel.')
            if self.mic_frames < 3 * SAMPLE_RATE and monotonic() - probe.started < 9:
                return
            message = 'Micrófono comprobado.' if self.mic_heard else 'No se detectó sonido. Revisa la entrada de Windows.'
        except (ValueError, OSError, RuntimeError) as error:
            message = str(error)
        self.cancel_test()
        self.error.setText(message)

    def test_connection(self):
        if self.testing:
            self.cancel_test()
            self.error.setText('Prueba detenida.')
            return
        if self.test_button.isHidden():
            return
        changes = self.pending_keys()
        page = self.tabs.currentWidget()
        self.set_testing(True)
        self.error.setText('Probando…')
        try:
            route = page.route()
            if page is self.text_setup:
                token = self.settings.token(route.profile, changes)
                self.text_check.send(route, 'Responde solo con la palabra Hola.', '', [], token, spoken=True)
            elif page is self.dictate_setup:
                token = audio_token(self.settings, route, changes)
                sample = pcm_wave(bytes(SAMPLE_RATE * 4), SAMPLE_RATE)
                self.dictate_check.start('dictate', route, token, sample, allow_empty_transcript=True)
            else:
                settings = AssistantSettings(read=route, keys=self.settings.keys)
                if not self.voice_check.start('read', VOICE_SAMPLE, settings=settings, changes=changes) and self.testing:
                    self.finish_test('El audio todavía se está deteniendo. Vuelve a probar.')
        except (ValueError, OSError) as error:
            self.finish_test(str(error))

    def finish_test(self, message):
        if self.testing:
            self.set_testing(False)
            self.error.setText(message)

    def cancel_test(self):
        if self.testing:
            self.set_testing(False)
            if self.mic_probe is not None:
                self.mic_timer.stop()
                self.mic_probe.finish(discard=True)
                self.mic_probe = None
                self.refresh_test()
            self.text_check.cancel()
            self.dictate_check.cancel()
            self.voice_check.stop()

    def save(self):
        if self.testing:
            return
        changes = self.pending_keys()
        try:
            text = self.text_setup.route()
            text_reasoning = {model: effort for model, effort in self.settings.text_reasoning.items()
                              if model != text.model}
            settings = AssistantSettings(text, self.dictate_setup.route(), self.read_setup.route(),
                                         self.settings.keys,
                                         self.realtime_option.isEnabled() and self.realtime_option.isChecked(),
                                         self.realtime_voice.currentData(), self.realtime_reasoning.currentData(),
                                         text_reasoning, self.realtime_model.currentData())
            self.settings = settings.save(self.path, changes)
        except (ValueError, OSError) as error:
            self.error.setText(str(error))
            return
        self.changed_keys = set(changes)
        for entry, _ in self.credentials.values():
            entry.clear()
        self.accept()
