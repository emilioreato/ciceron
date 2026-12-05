"""Exercise the optional assistant and notebook without using the desktop clipboard."""
import ctypes
from ctypes import wintypes
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QEventLoop, QMimeData, QPoint, QPointF, QProcess, QRect, QThreadPool, QTimer, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QImage, QPainter, QRegion
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QWidget


source = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(source))


class ProviderFixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        if self.path in ('/dictado', '/dictado-silencio'):
            self.server.audio_request = (body, self.headers['Content-Type'], self.headers['Authorization'])
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"text":""}' if self.path == '/dictado-silencio' else b'{"text":"Dictado de prueba"}')
            return
        if self.path == '/lectura':
            self.server.speech_request = (json.loads(body), self.headers['Authorization'])
            self.server.speech_requests.append(self.server.speech_request)
            self.send_response(200)
            self.send_header('Content-Type', 'audio/wav')
            self.end_headers()
            self.wfile.write(self.server.wav)
            return
        self.server.received.append((self.path, json.loads(body), self.headers.get('Authorization')))
        if self.path == '/mal':
            self.send_response(302)
            self.send_header('Location', '/puente')
            self.end_headers()
            return
        if self.path == '/sin-saldo':
            self.send_response(429)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"error":{"code":"credit_balance_exhausted","message":"Provider diagnostic"}}')
            return
        self.send_response(200)
        if self.path == '/chat':
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"En "}}]}\n\n')
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"directo"}}]}\n\ndata: [DONE]\n\n')
        elif self.path == '/claude':
            self.server.anthropic_headers = (self.headers['x-api-key'], self.headers['anthropic-version'])
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            for event in ({'type': 'ping'}, {'type': 'content_block_delta', 'delta': {'type': 'thinking_delta'}},
                          {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': 'Respuesta '}},
                          {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': 'de Claude'}},
                          {'type': 'message_stop'}):
                self.wfile.write(('data: ' + json.dumps(event) + '\r\n\r\n').encode())
        else:
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"protocol":"ciceron.assistant.v1","answer":"Respuesta del puente"}')


def settle(*signals):
    loop = QEventLoop()
    for signal in signals:
        signal.connect(loop.quit)
    QTimer.singleShot(3000, loop, loop.quit)
    loop.exec()
    for signal in signals:
        signal.disconnect(loop.quit)


def read_action(label):
    label.customContextMenuRequested.emit(QPoint(2, 2))
    menu = QApplication.activePopupWidget()
    assert menu is not None
    return menu, next(action for action in menu.actions() if action.text() == 'Leer en voz alta')


def check_provider(quick):
    from assistant_connection import ANTHROPIC, AssistantConnection, PROTOCOL, Provider
    from assistant_audio import AudioConnection, pcm_wave
    from assistant_settings import AudioRoute

    with ThreadingHTTPServer(('127.0.0.1', 0), ProviderFixture) as server:
        server.received = []
        server.speech_requests = []
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        origin = f'http://127.0.0.1:{server.server_port}'
        try:
            quick.provider = Provider(origin + '/puente', PROTOCOL, token_env='CICERON_TEST_TOKEN')
            question = '¿Qué significa lo que copié?'
            quick.question.setPlainText(question)
            answered = QSignalSpy(quick.connection.answered)
            with patch.dict(os.environ, {'CICERON_TEST_TOKEN': 'token-de-prueba'}), \
                    patch.object(QApplication, 'clipboard', return_value=Mock(text=Mock(return_value='Fragmento explícito'))):
                quick.send()
                settle(quick.connection.answered, quick.connection.failed)
                assert answered.count() == 1, quick.status.text()
            assert [(label.objectName(), label.text()) for label in quick.answer.bubbles] == [
                ('userBubble', question), ('assistantReply', 'Respuesta del puente')]
            assert server.received == [('/puente', {'protocol': PROTOCOL, 'question': question,
                                                    'context': 'Fragmento explícito', 'history': []},
                                        'Bearer token-de-prueba')]
            quick.provider = Provider(origin + '/chat', model='modelo-prueba')
            quick.question.setPlainText('¿Y esto?')
            answered = QSignalSpy(quick.connection.answered)
            chunks = QSignalSpy(quick.connection.chunk)
            quick.send()
            QTest.keyClicks(quick.question, 'Siguiente borrador')
            assert quick.question.toPlainText() == 'Siguiente borrador'
            settle(quick.connection.answered, quick.connection.failed)
            assert answered.count() == 1 and chunks.count() == 2
            assert quick.question.toPlainText() == 'Siguiente borrador'
            assert [label.text() for label in quick.answer.bubbles][-2:] == ['¿Y esto?', 'En directo']
            assert quick.answer.bubbles[1].text() == 'Respuesta del puente'
            assert server.received[-1][1]['messages'][-2]['content'] == 'Respuesta del puente'
            quick.provider = Provider(origin + '/mal', PROTOCOL)
            quick.question.setPlainText('Conservar al fallar')
            failed = QSignalSpy(quick.connection.failed)
            quick.send()
            settle(quick.connection.answered, quick.connection.failed)
            assert failed.count() == 1 and 'HTTP 302' in quick.status.text(), (failed.count(), quick.status.text())
            assert len(server.received) == 3 and quick.question.toPlainText() == 'Conservar al fallar'
            assert quick.answer.bubbles[-1].text() == 'En directo' and len(quick.session.turns) == 2
            with patch.object(quick.connection, 'send'):
                quick.question.setPlainText('Resume lo que copié')
                quick.copied_text = 'Fragmento original'
                quick.send()
                quick.question.setPlainText('Otra pregunta independiente')
                quick.answer_failed('Sin conexión.')
                assert quick.question.toPlainText() == 'Otra pregunta independiente'
                assert quick.recovery_menu.menuAction().isVisible()
                quick.populate_recovery_menu()
                quick.recovery_menu.actions()[0].trigger()
                assert quick.question.toPlainText() == 'Resume lo que copié'
                assert quick.copied_text == 'Fragmento original'
                quick.send()
                assert 'Fragmento original' in quick.session.pending.context
                quick.stop()
                quick.question.clear()
                quick.open_draft(0)
                assert quick.question.toPlainText() == 'Otra pregunta independiente'
                assert not quick.recovery_menu.menuAction().isVisible()
                quick.question.setPlainText('Conservar al fallar')
            clipboard = Mock()
            with patch.object(QApplication, 'clipboard', return_value=clipboard):
                quick.copy_action.trigger()
            assert 'Respuesta del puente' in clipboard.setText.call_args.args[0]

            quick.set_voice_view(True)
            quick.provider = Provider(origin + '/sin-saldo', PROTOCOL)
            quick.set_voice_transcript('Conservar al fallar')
            quick.send(spoken=True)
            settle(quick.connection.answered, quick.connection.failed)
            assert quick.voice_caption.text().startswith('Sin saldo') and quick.status.text() == 'Sin saldo de API.'
            assert 'Sin saldo de API.' in quick.voice_info.toolTip() and quick.voice_review
            quick.voice_info.click()
            assert not quick.compact_voice and quick.question.toPlainText() == 'Conservar al fallar'

            chat = AssistantConnection()
            answer = QSignalSpy(chat.answered)
            chunks = QSignalSpy(chat.chunk)
            chat.send(Provider(origin + '/claude', ANTHROPIC, 'claude-prueba'), 'Pregunta', 'Texto', [], 'clave-claude')
            settle(chat.answered, chat.failed)
            assert answer.at(0) == ['Respuesta de Claude'] and chunks.count() == 2
            assert server.anthropic_headers == ('clave-claude', '2023-06-01')
            _, payload, authorization = server.received[-1]
            assert authorization is None and payload['max_tokens'] > 0 and payload['system']
            assert len(payload['messages']) == 1 and payload['messages'][0]['content'].endswith('Texto')

            audio = AudioConnection()
            transcript = QSignalSpy(audio.transcript)
            spoken = QSignalSpy(audio.audio)
            server.wav = pcm_wave(b'\0\0' * 4000, 16_000)
            dictate = AudioRoute('openai')
            read = AudioRoute('xai')
            dictate_url, model, voice = dictate.target('dictate')
            assert dictate_url.host() == 'api.openai.com' and model == 'gpt-transcribe'
            with patch.object(AudioRoute, 'target', return_value=(type(dictate_url)(origin + '/dictado'), model, voice)):
                audio.start('dictate', dictate, 'clave-openai', server.wav)
            settle(audio.transcript, audio.failed)
            assert transcript.at(0) == ['Dictado de prueba']
            body, content_type, authorization = server.audio_request
            assert (authorization == 'Bearer clave-openai' and content_type.startswith('multipart/form-data;')
                    and b'gpt-transcribe' in body and server.wav in body)
            read_url, model, voice = read.target('read')
            assert read_url.host() == 'api.x.ai'
            with patch.object(AudioRoute, 'target', return_value=(type(read_url)(origin + '/lectura'), model, voice)):
                audio.start('read', read, 'clave-xai', 'Respuesta a leer')
            settle(audio.audio, audio.failed)
            assert spoken.at(0) == [server.wav]
            assert server.speech_request == ({'text': 'Respuesta a leer', 'voice_id': 'eve', 'language': 'auto',
                                              'output_format': {'codec': 'wav', 'sample_rate': 24000}},
                                             'Bearer clave-xai')
            check_connection_tests(quick, server, origin)
            check_full_reading(quick, server, origin)
        finally:
            server.shutdown()
            worker.join(2)


def check_connection_tests(quick, server, origin):
    from assistant_connection import Provider
    from assistant_settings import AssistantSettings, AudioRoute
    from assistant_setup import ConnectionSetup, VOICE_SAMPLE

    dialog = ConnectionSetup(quick, quick.config_path, AssistantSettings())
    dialog.text_setup.service.setCurrentIndex(dialog.text_setup.service.findData('openai'))
    dialog.credentials['openai'][0].setText('clave-sin-guardar')
    preset = Provider.preset('openai')
    local = Provider(origin + '/chat', model=preset.model).validate()
    with patch.object(Provider, 'validate', return_value=local):
        dialog.test_button.click()
        assert dialog.testing and not dialog.save_button.isEnabled()
        settle(dialog.text_check.answered, dialog.text_check.failed)
    assert dialog.error.text() == 'El modelo respondió correctamente.'
    _, payload, authorization = server.received[-1]
    assert authorization == 'Bearer clave-sin-guardar' and len(payload['messages']) == 2
    assert payload['messages'][-1]['content'] == 'Responde solo con la palabra Hola.'
    assert not quick.config_path.exists() and len(quick.session.turns) == 2
    assert dialog.save_button.isEnabled() and dialog.test_button.text() == 'Probar'

    dialog.dictate_setup.service.setCurrentIndex(dialog.dictate_setup.service.findData('openai'))
    dialog.tabs.setCurrentWidget(dialog.dictate_setup)
    url, model, voice = AudioRoute('openai').target('dictate')
    with patch.object(AudioRoute, 'target', return_value=(type(url)(origin + '/dictado-silencio'), model, voice)), \
            patch('assistant_voice.Microphone') as microphone:
        dialog.test_button.click()
        settle(dialog.dictate_check.transcript, dialog.dictate_check.failed)
    microphone.assert_not_called()
    assert dialog.error.text() == 'El servicio procesó la muestra de audio.'
    assert server.audio_request[2] == 'Bearer clave-sin-guardar'

    dialog.read_setup.service.setCurrentIndex(dialog.read_setup.service.findData('xai'))
    dialog.tabs.setCurrentWidget(dialog.read_setup)
    dialog.credentials['xai'][0].setText('clave-lectura-de-prueba')
    url, model, voice = AudioRoute('xai').target('read')
    with patch.object(AudioRoute, 'target', return_value=(type(url)(origin + '/lectura'), model, voice)), \
            patch('assistant_voice.PlaybackWorker') as playback:
        playback.return_value.buffers = False
        playback.return_value.paused.is_set.return_value = False
        playback.return_value.closed.is_set.return_value = True
        dialog.test_button.click()
        settle(dialog.voice_check.reading, dialog.voice_check.failed)
        playback.assert_called_once()
        dialog.voice_check.update_level()
    assert dialog.error.text() == 'Se completó la prueba de lectura.'
    assert server.speech_request[0]['text'] == VOICE_SAMPLE
    assert not quick.config_path.exists()

    dialog.tabs.setCurrentWidget(dialog.text_setup)
    with patch.object(Provider, 'validate', return_value=local):
        dialog.test_button.click()
        assert dialog.testing and dialog.text_check.reply is not None
        dialog.test_button.click()
    assert dialog.error.text() == 'Prueba detenida.' and dialog.text_check.reply is None
    assert dialog.save_button.isEnabled()
    dialog.reject()
    dialog.deleteLater()


def check_full_reading(quick, server, origin):
    from assistant_settings import AssistantSettings, AudioRoute
    from assistant_voice import AssistantVoice, READ_SECTION_LIMIT, reading_sections

    text = 'Una oración completa.\n' * 250 + 'última palabra.'
    parts = list(reading_sections(text))
    assert len(parts) > 1 and ''.join(parts) == text
    assert all(len(part) <= READ_SECTION_LIMIT for part in parts)
    assert all(part.endswith('\n') for part in parts[:-1])
    unbroken = 'x' * (READ_SECTION_LIMIT + 1)
    assert ''.join(reading_sections(unbroken)) == unbroken

    route = AudioRoute('xai')
    settings = AssistantSettings(read=route)
    url, model, name = route.target('read')
    voice = AssistantVoice(quick)
    progress = QSignalSpy(voice.reading)
    baseline = len(server.speech_requests)
    with patch.object(AudioRoute, 'target', return_value=(type(url)(origin + '/lectura'), model, name)), \
            patch('assistant_voice.PlaybackWorker') as playback:
        playback.return_value.buffers = False
        playback.return_value.paused.is_set.return_value = False
        playback.return_value.closed.is_set.return_value = True
        assert voice.start('read', text, settings=settings, changes={'xai': 'clave-xai-prueba'})
        for part in range(len(parts)):
            settle(voice.reading, voice.failed)
            assert progress.at(part) == [part + 1, len(parts)]
            voice.update_level()
        assert voice.mode is None and voice.read_route is None
        assert playback.call_count == len(parts)
        assert ''.join(body['text'] for body, _ in server.speech_requests[baseline:]) == text

        assert voice.start('read', text, settings=settings, changes={'xai': 'clave-xai-prueba'})
        settle(voice.reading, voice.failed)
        voice.stop()
        voice.finish(0, QProcess.ExitStatus.NormalExit)
        assert voice.mode is None and not voice.sections and voice.connection.reply is None
        assert len(server.speech_requests[baseline:]) == len(parts) + 1
    voice.deleteLater()


def check_connection_setup(quick, directory):
    from assistant_connection import PROTOCOL, Provider
    from assistant_settings import AssistantSettings, AudioRoute
    from assistant_setup import ConnectionSetup

    settings_path = directory / 'proveedor.json'
    settings_path.write_text(json.dumps({'url': 'http://localhost:5555/bridge', 'mode': PROTOCOL}), encoding='utf-8')
    legacy = AssistantSettings.load(settings_path)
    assert legacy.text.mode == PROTOCOL and legacy.dictate.service == 'windows'
    dialog = ConnectionSetup(quick, settings_path, legacy)
    dialog.economical_button.click()
    assert dialog.text_setup.route() == Provider.preset('openai')
    dialog.realtime_model.setCurrentIndex(dialog.realtime_model.findData('gpt-realtime-2.1-mini'))
    reasoning = dialog.text_setup.reasoning
    reasoning.setCurrentIndex(reasoning.findData('low'))
    assert dialog.text_setup.route() == Provider.preset('openai', reasoning='low')
    assert dialog.text_setup.route().payload('Hola', '', [])['reasoning_effort'] == 'low'
    assert dialog.dictate_setup.route() == AudioRoute('openai') and dialog.read_setup.route() == AudioRoute()
    assert dialog.tabs.currentIndex() == 3 and AssistantSettings.load(settings_path) == legacy
    for tab, service in ((dialog.text_setup, 'anthropic'), (dialog.dictate_setup, 'openai'), (dialog.read_setup, 'xai')):
        tab.service.setCurrentIndex(tab.service.findData(service))
    for provider, (entry, _) in dialog.credentials.items():
        entry.setText('clave-de-prueba-' + provider)
    dialog.save()
    assert dialog.changed_keys == {'anthropic', 'openai', 'xai'}, dialog.error.text()
    assert 'clave-de-prueba' not in settings_path.read_text(encoding='utf-8')
    saved = AssistantSettings.load(settings_path)
    assert saved.realtime_model == 'gpt-realtime-2.1-mini'
    assert saved.text == Provider.preset('anthropic')
    assert saved.dictate == AudioRoute('openai') and saved.read == AudioRoute('xai')
    assert saved.token('openai') == 'clave-de-prueba-openai'
    assert saved.token('anthropic') == 'clave-de-prueba-anthropic'

    settings = saved.save(settings_path, {'xai': ''})
    with patch.dict(os.environ, {'XAI_API_KEY': 'clave-en-entorno'}):
        assert settings.token('xai') == 'clave-en-entorno'
    assert settings.token('openai') == 'clave-de-prueba-openai'
    with patch('assistant_voice.Microphone') as microphone:
        quick.connections = settings
        quick.dictate()
        assert quick.speaking_orb.accessibleName() == 'Enviar mensaje' and quick.stop_turn_action.isVisible()
        quick.stop_turn_action.trigger()
        microphone.return_value.finish.assert_called_once_with(discard=True)
        assert not quick.speaking_orb.isEnabled() and quick.voice.connection.reply is None
        quick.question.setPlainText('  ')
        assert not quick.speaking_orb.isEnabled()
        quick.question.setPlainText('Otra pregunta')
        assert quick.speaking_orb.isEnabled()
        quick.question.clear()
        quick.connections = AssistantSettings()
    dialog.deleteLater()


def check_mouse_shortcuts(center):
    from assistant_access import AssistantMouse, MouseEvent, XBUTTON_DOWN, XBUTTON_UP

    mouse = AssistantMouse()
    mouse.configure('ctrl', 'shift')
    held = set()
    dispatch = Mock(return_value=True)
    with patch('assistant_access.pressed_modifier', return_value=None):
        assert not mouse.accept(XBUTTON_DOWN, 1, held, dispatch)
        assert not mouse.accept(XBUTTON_UP, 1, held, dispatch)
    with patch('assistant_access.pressed_modifier', return_value='ctrl'):
        assert not mouse.accept(XBUTTON_DOWN, 2, held, dispatch)
        assert mouse.accept(XBUTTON_DOWN, 1, held, dispatch)
        assert mouse.accept(XBUTTON_DOWN, 1, held, dispatch)
    dispatch.assert_called_once_with(1, mouse.state[0])
    with patch('assistant_access.pressed_modifier', return_value=None):
        assert mouse.accept(XBUTTON_UP, 1, held, dispatch)
        assert not mouse.accept(XBUTTON_UP, 1, held, dispatch)
    with patch('assistant_access.pressed_modifier', return_value='shift'):
        assert mouse.accept(XBUTTON_DOWN, 2, held, dispatch)
        mouse.configure('off', 'off')
        assert mouse.accept(XBUTTON_UP, 2, held, dispatch)
        assert not mouse.accept(XBUTTON_DOWN, 2, held, dispatch)

    mouse.configure('ctrl', 'shift')
    side_button = MouseEvent(mouse_data=1 << 16)
    with (patch('assistant_access.pressed_modifier', return_value=None) as modifier,
          patch('assistant_access.post_message', return_value=True) as post,
          patch('assistant_access.next_mouse_hook', return_value=0) as onward,
          patch('assistant_access.run_mouse_hook') as pump):
        mouse.run(123)
        _, callback, needed, _ = pump.call_args.args
        assert not needed()
        modifier.return_value = 'ctrl'
        assert needed()
        assert callback(0, 0x020A, 0) == 0  # WM_MOUSEWHEEL is forwarded.
        onward.assert_called_once_with(None, 0, 0x020A, 0)
        assert callback(0, XBUTTON_DOWN, ctypes.addressof(side_button)) == 1
        post.assert_called_once_with(123, mouse.MESSAGE, 1, mouse.state[0])
        modifier.return_value = None
        assert needed()
        assert callback(0, XBUTTON_UP, ctypes.addressof(side_button)) == 1
        assert not needed()

    access = center.assistant_access
    controls = center.assistant_mouse_controls
    assert access.mouse.bindings == ('ctrl', 'ctrl')
    with (patch.object(access, 'receiver', Mock(winId=Mock(return_value=123))),
          patch('assistant_access.has_auxiliary_buttons', return_value=False) as auxiliary,
          patch.object(access.mouse, 'start') as start):
        access.configure_mouse('ctrl', 'ctrl')
        start.assert_not_called()
        auxiliary.return_value = True
        access.refresh_mouse_device(notify=False)
        start.assert_called_once_with(123)
    controls[0].setCurrentIndex(controls[0].findData('shift'))
    controls[1].setCurrentIndex(controls[1].findData('off'))
    assert access.mouse.bindings == ('shift', 'off')
    from assistant_access import AssistantAccess
    message = wintypes.MSG()
    message.hWnd = 123
    message.message = AssistantMouse.MESSAGE
    message.wParam = 1
    message.lParam = access.mouse.state[0]
    with patch.object(access, 'receiver', Mock(winId=Mock(return_value=123))), \
            patch.object(access, 'open_assistant') as opened:
        assert access.nativeEventFilter(b'windows_generic_MSG', ctypes.addressof(message)) == (True, 0)
        QApplication.processEvents()
        opened.assert_called_once_with(shortcut=False)
        access.cancel_pending()
        access.nativeEventFilter(b'windows_generic_MSG', ctypes.addressof(message))
        assert opened.call_count == 1
    for control in controls:
        control.setCurrentIndex(control.findData('ctrl'))
    message.wParam = 2
    message.lParam = access.mouse.state[0]
    with patch.object(access, 'receiver', Mock(winId=Mock(return_value=123))), \
            patch.object(access, 'open_assistant') as opened:
        assert access.nativeEventFilter(b'windows_generic_MSG', ctypes.addressof(message)) == (True, 0)
        QApplication.processEvents()
        opened.assert_called_once_with(shortcut=True)
        message.wParam = 1
        access.nativeEventFilter(b'windows_generic_MSG', ctypes.addressof(message))
        QApplication.processEvents()
        assert opened.call_args.kwargs == {'shortcut': False}
    access.last_shortcut.invalidate()


def check_mouse_hook_pump():
    from threading import Event
    from windows_glass import run_mouse_hook

    cancelled = Event()
    report = Mock()
    states = iter((False, True, True, False, False, True))
    with (patch('windows_glass.peek_mouse_message', return_value=False),
          patch('windows_glass.module_handle', return_value=None),
          patch('windows_glass.install_mouse_hook', side_effect=(42, None)) as install,
          patch('windows_glass.uninstall_mouse_hook') as uninstall,
          patch('windows_glass.wait_for_mouse_message') as wait):
        def needed():
            state = next(states)
            if not state and install.call_count == 0:
                uninstall.assert_not_called()
            return state

        run_mouse_hook(cancelled, Mock(), needed, report)
        assert install.call_count == 2 and wait.call_count == 2
        uninstall.assert_called_once_with(42)
        assert [call.args for call in report.call_args_list] == [(True,), (False,)]


def check_top_edge_shortcut(center, config_path):
    access = center.assistant_access
    control = center.assistant_edge_control
    assert control.currentData() == 'chat' and not access.edge_timer.isActive()
    control.setCurrentIndex(control.findData('off'))
    clock = Mock(elapsed=Mock(return_value=access.EDGE_HOLD_MS - 1))
    screen = Mock(geometry=Mock(return_value=QRect(-1920, -180, 1920, 1080)))
    with (patch.object(access, 'receiver', Mock(winId=Mock(return_value=123))),
          patch('assistant_access.register_hotkey', return_value=True),
          patch('assistant_access.unregister_hotkey'),
          patch('assistant_access.has_auxiliary_buttons', return_value=False),
          patch('assistant_access.QCursor.pos', return_value=QPoint(-850, -180)) as pointer,
          patch.object(QApplication, 'screenAt', return_value=screen),
          patch('assistant_access.key_state', return_value=0) as buttons,
          patch.dict(center.open_assistant_from_edge.__func__.__globals__, low_power=lambda: False),
          patch.object(access, 'edge_hold', clock),
          patch.object(center, 'open_quick_assistant') as opened):
        control.setCurrentIndex(control.findData('chat'))
        assert access.edge_timer.isActive()
        assert json.loads(config_path.read_text(encoding='utf-8'))['assistant_top_edge'] == 'chat'
        access.check_top_edge()
        clock.start.assert_not_called()  # A pointer already parked there does not count.
        pointer.return_value.setX(-1550)
        access.check_top_edge()
        clock.start.assert_not_called()  # Outside the central fifth.
        pointer.return_value.setX(-850)
        pointer.return_value.setY(-160)
        access.check_top_edge()
        pointer.return_value.setY(-180)
        access.check_top_edge()
        access.check_top_edge()
        opened.assert_not_called()
        clock.elapsed.return_value = access.EDGE_HOLD_MS
        pointer.return_value.setX(-815)
        access.check_top_edge()
        assert clock.start.call_count == 1
        access.check_top_edge()
        access.check_top_edge()
        opened.assert_called_once_with(shortcut=False)

        control.setCurrentIndex(control.findData('voice'))
        pointer.return_value.setY(-160)
        access.check_top_edge()
        buttons.return_value = 0x8000
        pointer.return_value.setY(-180)
        access.check_top_edge()
        buttons.return_value = 0
        access.check_top_edge()
        assert opened.call_count == 1
        pointer.return_value.setY(-160)
        access.check_top_edge()
        pointer.return_value.setY(-180)
        access.check_top_edge()
        access.cancel_pending()
        access.check_top_edge()
        assert opened.call_count == 1
        pointer.return_value.setY(-160)
        access.check_top_edge()
        pointer.return_value.setY(-180)
        access.check_top_edge()
        access.check_top_edge()
        assert opened.call_count == 2 and opened.call_args.kwargs == {'shortcut': True}

        clock.elapsed.return_value = 0
        pointer.return_value.setY(-160)
        access.check_top_edge()
        pointer.return_value.setY(-180)
        access.push_top_edge(-120)
        QApplication.processEvents()
        assert opened.call_count == 2
        clock.elapsed.return_value = access.EDGE_PUSH_DELAY_MS
        access.push_top_edge(-24)
        QApplication.processEvents()
        assert opened.call_count == 2
        access.push_top_edge(-12)
        QApplication.processEvents()
        assert opened.call_count == 2
        access.push_top_edge(-4)
        QApplication.processEvents()
        assert opened.call_count == 3

        access.set_edge_low_power(True)
        assert not access.edge_timer.isActive()
        access.check_top_edge()
        access.set_edge_low_power(False)
        assert access.edge_timer.isActive()
        access.check_top_edge()
        assert opened.call_count == 3
        access.stop()
        assert not access.edge_timer.isActive()
    center.assistant_access = None
    control.setCurrentIndex(control.findData('off'))
    assert not center.assistant_access.edge_timer.isActive()


def check_desktop_context():
    from queue import SimpleQueue
    from threading import Event, get_ident
    from assistant_desktop import current_clipboard_text, current_selection, selected_text
    from assistant_realtime import RealtimeVoice

    text = ctypes.create_string_buffer('abcdef\0'.encode('utf-16-le'))
    with (patch('assistant_desktop.open_clipboard', return_value=True),
          patch('assistant_desktop.close_clipboard') as close,
          patch('assistant_desktop.clipboard_sequence', return_value=42),
          patch('assistant_desktop.clipboard_is_private', return_value=True) as private,
          patch('assistant_desktop.clipboard_data', return_value=1) as read,
          patch('assistant_desktop.global_lock', return_value=ctypes.addressof(text)),
          patch('assistant_desktop.global_size', return_value=ctypes.sizeof(text)),
          patch('assistant_desktop.global_unlock') as unlock):
        for expected in (41, 42):
            try:
                current_clipboard_text(3, expected=expected)
            except ValueError:
                pass
            else:
                raise AssertionError('Se permitió un recorte cambiado o privado.')
        read.assert_not_called()
        private.return_value = False
        assert current_clipboard_text(3, expected=42) == 'abcd'
        read.assert_called_once_with(13)
        unlock.assert_called_once_with(1)
        assert close.call_count == 3

    protected = Mock(CurrentIsPassword=True, CurrentProcessId=7)
    assert selected_text(Mock(GetFocusedElement=lambda: protected), Mock(), 7, 3000) == ''
    protected.GetCurrentPropertyValue.assert_not_called()
    with patch('assistant_desktop.external_window', return_value=(2, 7)):
        assert current_selection((1, 7), 3000) == ''

    voice = RealtimeVoice(None, Mock())
    worker = voice.worker = Mock(cancelled=Event(), commands=SimpleQueue())
    voice.source_window = (1, 7)
    entered, finish = Event(), Event()
    caller = get_ident()

    def select(window, limit):
        assert window == (1, 7) and limit == 3000 and get_ident() != caller
        entered.set()
        assert finish.wait(1)
        return 'una selección tardía'

    with (patch('assistant_realtime.QGuiApplication.platformName', return_value='windows'),
          patch('assistant_realtime.current_selection', side_effect=select),
          patch('assistant_realtime.current_clipboard_text') as read_clipboard):
        voice.handle(voice.generation, 'tool', (voice.tools.selection, {}, 'Mirá esta ventana'))
        voice.desktop_reader.join(1)
        QApplication.processEvents()
        assert not entered.is_set() and not worker.commands.get_nowait()[1][1]
        voice.tool_used = False
        voice.handle(voice.generation, 'tool', (voice.tools.selection, {}, 'Mirá este texto'))
        try:
            assert entered.wait(1)
            voice.stop()
        finally:
            finish.set()
            voice.desktop_reader.join(1)
        QApplication.processEvents()
        assert worker.commands.empty() and not voice.authorized_context
        read_clipboard.assert_not_called()


def check_realtime(quick, center):
    from base64 import b64encode
    from queue import SimpleQueue
    from threading import Event, get_ident
    from time import monotonic
    from assistant_connection import Provider
    from assistant_context import ContextFile
    from assistant_realtime import ConversationProtocol, FRAME_BYTES, RealtimeVoice, VoiceExchange, VoiceProtocol, VoiceWorker
    from assistant_realtime import CONVERSATION_IDLE_SECONDS, ConversationNoiseGate
    from assistant_realtime import PLAYOUT_BLOCK_BYTES, PLAYOUT_BYTES_PER_MS, visible_transcript_for
    from assistant_realtime import MAX_PENDING_AUDIO_PACKETS, TRANSCRIPT_SECONDS, WEB_TOOL
    from assistant_settings import AssistantSettings
    from assistant_tools import AssistantTools
    from agenda_tool import NAME as REMINDER_TOOL

    silence = bytes(FRAME_BYTES)
    loud = b'\x00\x20' * (FRAME_BYTES // 2)
    soft = b'\x80\x01' * (FRAME_BYTES // 2)
    turn_audio = loud * 150
    assert visible_transcript_for('Hola mundo, seguimos.', '', 0, .016) == ''
    assert visible_transcript_for('Hola mundo, seguimos.', '', 500, .016) == 'Hola '
    assert visible_transcript_for('Hola mundo, seguimos.', 'Hola ', 1000, .016) == 'Hola mundo, '
    stalled = RealtimeVoice(quick, lambda: '')
    stalled.worker = Mock(commands=SimpleQueue(), cancelled=Event())
    for _ in range(MAX_PENDING_AUDIO_PACKETS):
        stalled.queue_audio(loud)
    try:
        stalled.queue_audio(loud)
    except ValueError as error:
        assert 'dejó de aceptar audio' in str(error)
    else:
        raise AssertionError('La cola dejó entrar audio sin límite.')
    assert stalled.worker.commands.qsize() == MAX_PENDING_AUDIO_PACKETS
    stalled.retiring_speaker = Mock(closed=Event())
    stalled.playback_release_at = 100
    stalled.queued_output.append(loud)
    failure = QSignalSpy(stalled.failed)
    worker_cancelled = stalled.worker.cancelled
    with patch('assistant_realtime.monotonic', return_value=100 + 7 * 86400):
        stalled.tick()
    assert failure.count() == 1 and 'no liberó' in failure.at(0)[0]
    assert not stalled.busy and not stalled.queued_output and worker_cancelled.is_set()
    stalled.deleteLater()
    gate = ConversationNoiseGate()
    assert gate.feed(loud + silence * 2, playing=True) == (silence * 3, 0)
    assert gate.feed(loud * 8, playing=True) == (b'', 0)
    assert gate.feed(loud, playing=True) == (loud * 9, 1)
    admitted, level = ConversationNoiseGate().feed(soft * 6 + silence * 3, playing=False)
    assert admitted == soft * 6 + silence * 3 and .4 < level < .6
    phrase_onset = soft * 3 + silence + soft * 3
    assert ConversationNoiseGate().feed(phrase_onset, playing=False)[0] == phrase_onset

    duplex = RealtimeVoice(quick, lambda: '')
    duplex.worker = Mock(commands=SimpleQueue(), cancelled=Event())
    duplex.microphone = Mock()
    duplex.speaker = Mock(buffers=True, played_bytes=0, advance=Mock(return_value=0))
    duplex.conversation = duplex.output_started = True
    duplex.noise_gate = ConversationNoiseGate()
    duplex.response_audio_start = 0
    output = duplex.speaker
    with patch('assistant_realtime.monotonic', return_value=100) as clock:
        duplex.microphone.read_pcm.return_value = loud + silence * 2
        duplex.tick()
        output.set_paused.assert_not_called()
        quiet_voice = b'\xb4\x00' * (FRAME_BYTES // 2)
        duplex.microphone.read_pcm.return_value = quiet_voice * 9
        duplex.tick()
        output.set_paused.assert_called_once_with(True)
        assert duplex.overlap_muted_until == 100.5 and not duplex.playback_paused
        assert [duplex.worker.commands.get_nowait() for _ in range(2)] == [
            ('audio', silence * 3), ('audio', quiet_voice * 9)]
        clock.return_value = 100.51
        duplex.microphone.read_pcm.return_value = silence * 30
        duplex.tick()
        output.set_paused.assert_called_with(False)
        assert duplex.output_started and not output.close.called
        clock.return_value = 101
        duplex.microphone.read_pcm.return_value = soft * 9
        duplex.tick()
        output.set_paused.assert_called_with(True)
        clock.return_value = 101.18
        duplex.microphone.read_pcm.return_value = soft * 9
        duplex.tick()
        assert duplex.overlap_muted_until > 106
        clock.return_value = 101.6
        duplex.microphone.read_pcm.return_value = b''
        duplex.tick()
        output.set_paused.assert_called_with(True)
        duplex.handle(duplex.generation, 'speech_started', ('repregunta', ('audio-anterior', 0)))
        output.close.assert_called_once()
        assert duplex.speaker is None and duplex.microphone is not None
        assert duplex.overlap_muted_until is None and not duplex.playback_paused
    duplex.stop()

    read_clipboard = Mock(return_value='El código es Lima.')
    tools = AssistantTools(read_clipboard)
    phone = Mock()
    events = []
    protocol = VoiceProtocol(phone, (), lambda name, data: events.append((name, data)))
    config = json.loads(phone.send.call_args.args[0])['session']
    assert config['audio']['output']['speed'] == 1.0 and config['max_output_tokens'] == 1536
    assert config['truncation'] == {
        'type': 'retention_ratio', 'retention_ratio': .8, 'token_limits': {'post_instructions': 8000}}
    assert config['reasoning']['effort'] == 'medium' and 'asistente de Cicerón' in config['instructions']
    assert 'Traduce solo' in config['instructions'] and 'déjame pensar' in config['instructions']
    assert config['audio']['input']['transcription']['languages'] == ['es', 'en']
    assert config['audio']['input']['turn_detection'] is None
    protocol.append(b'\x11\x00' * 4800)
    receive_delta = {'type': 'conversation.item.input_audio_transcription.delta', 'item_id': 'input',
                     'delta': 'Lee el portapapeles'}
    protocol.read(json.dumps(receive_delta))
    assert events.pop() == ('question_preview', 'Lee el portapapeles')
    protocol.commit()

    def receive(kind, **fields):
        if kind == 'response.created':
            fields['response'].setdefault('metadata', {'ciceron_turn': protocol.response_tag})
        return protocol.read(json.dumps({'type': kind, **fields}))

    receive('input_audio_buffer.committed', item_id='input')
    assert not events
    receive('conversation.item.input_audio_transcription.completed', item_id='otro', transcript='Lee el portapapeles')
    assert not events
    phrase = 'No leas el portapapeles.'
    receive('conversation.item.input_audio_transcription.completed', item_id='input', transcript=phrase)
    receive('response.done', response={'status': 'completed', 'output': [
        {'type': 'function_call', 'call_id': 'call', 'name': tools.clipboard, 'arguments': ''},
    ]})
    assert events == [('question', phrase), ('tool', (tools.clipboard, {}, phrase))]
    result, context = tools.run(*events[-1][1])
    assert 'error' in json.loads(result) and not context
    read_clipboard.assert_not_called()
    result, context = tools.run(tools.clipboard, {}, '¿Qué dice el portapapeles?')
    assert json.loads(result)['texto_copiado'] == context == 'El código es Lima.'
    protocol.tool_output(result, context)
    second_request = json.loads(phone.send.call_args.args[0])
    assert second_request['type'] == 'response.create' and second_request['response']['tool_choice'] == 'none'
    audio = b'\x10\x00' * 80
    receive('response.output_audio.delta', delta=b64encode(audio).decode('ascii'))
    receive('response.output_audio_transcript.delta', delta='Lima.')
    finished = receive('response.done', response={'status': 'completed', 'output': []})
    assert (finished.question, finished.answer, finished.context) == (phrase, 'Lima.', context)
    phone.send.reset_mock()
    protocol.cancel()
    phone.send.assert_not_called()
    protocol = VoiceProtocol(phone, (), lambda *_: None)
    protocol.commit()
    receive('input_audio_buffer.committed', item_id='segundo')
    receive('conversation.item.input_audio_transcription.completed', item_id='segundo', transcript='Otra pregunta')
    protocol.cancel()
    assert json.loads(phone.send.call_args.args[0]) == {'type': 'response.cancel'}

    protocol = VoiceProtocol(Mock(), (), lambda *_: None)
    protocol.commit()
    receive('input_audio_buffer.committed', item_id='input')
    receive('conversation.item.input_audio_transcription.completed', item_id='input', transcript='Explícalo con detalle')
    second_of_audio = b64encode(bytes(48_000)).decode('ascii')
    for _ in range(31):
        receive('response.output_audio.delta', delta=second_of_audio)
    answer = 'Una explicación con varios pasos. ' * 100
    receive('response.output_audio_transcript.delta', delta=answer)
    result = receive('response.done', response={'status': 'completed', 'output': []})
    assert result.answer == answer.strip() and not result.limited

    phone = Mock()
    events.clear()
    protocol = ConversationProtocol(phone, (), lambda name, data: events.append((name, data)), 'cedar')
    vad = json.loads(phone.send.call_args.args[0])['session']['audio']['input']['turn_detection']
    assert vad == {'type': 'semantic_vad', 'eagerness': 'medium',
                   'create_response': False, 'interrupt_response': False}
    enabled = Mock()
    ConversationProtocol(enabled, (), Mock(), 'cedar', agenda=True, reasoning='medium')
    configured = json.loads(enabled.send.call_args.args[0])['session']
    assert configured['reasoning'] == {'effort': 'medium'} and not configured['parallel_tool_calls']
    assert REMINDER_TOOL in {tool['name'] for tool in configured['tools']}
    phone.send.reset_mock()
    receive('input_audio_buffer.speech_started', item_id='primero')
    receive('conversation.item.input_audio_transcription.delta', item_id='primero', delta='Y, eh...')
    phone.send.assert_not_called()
    receive('input_audio_buffer.committed', item_id='primero')
    receive('conversation.item.input_audio_transcription.failed', item_id='primero')
    assert ('question_preview', '') in events and not protocol.preview
    assert events[-1][0] == 'turn_notice' and not protocol.committed
    receive('input_audio_buffer.speech_started', item_id='primero')
    receive('input_audio_buffer.committed', item_id='primero')
    phone.send.reset_mock()
    receive('response.created', response={'id': 'prematura', 'metadata': {}})
    receive('conversation.item.input_audio_transcription.completed', item_id='otro', transcript='feng shui')
    phone.send.assert_not_called()
    receive('conversation.item.input_audio_transcription.completed', item_id='primero',
            transcript='¿A qué se dedicaba Stefan Zweig?')
    sent = [json.loads(call.args[0]) for call in phone.send.call_args_list]
    assert [event['type'] for event in sent] == [
        'conversation.item.delete', 'conversation.item.create', 'response.create']
    assert sent[0]['item_id'] == 'primero'
    assert sent[1]['item']['content'] == [{'type': 'input_text', 'text': '¿A qué se dedicaba Stefan Zweig?'}]
    assert protocol.response_id is None
    receive('response.created', response={'id': 'respuesta-vieja'})
    chunk = b64encode(audio).decode('ascii')
    receive('response.output_audio.delta', response_id='respuesta-vieja', item_id='audio-viejo', delta=chunk)
    receive('response.output_audio_transcript.delta', response_id='respuesta-vieja',
            delta='Stefan Zweig fue un escritor austríaco. Escribió biografías y ensayos.')
    count = len(events)
    phone.send.reset_mock()
    receive('input_audio_buffer.speech_started', item_id='eco')
    receive('input_audio_buffer.committed', item_id='eco')
    receive('conversation.item.input_audio_transcription.completed', item_id='eco',
            transcript='Escribió biografías y ensayos.')
    assert events[count:] == [('overlap_ignored', None)] and protocol.response_id == 'respuesta-vieja'
    assert [json.loads(call.args[0]) for call in phone.send.call_args_list] == [
        {'type': 'conversation.item.delete', 'item_id': 'eco'}]
    receive('input_audio_buffer.speech_started', item_id='ruido')
    receive('input_audio_buffer.committed', item_id='ruido')
    receive('conversation.item.input_audio_transcription.failed', item_id='ruido')
    assert events[count:] == [('overlap_ignored', None)] * 2 and protocol.response_id == 'respuesta-vieja'
    count = len(events)
    receive('input_audio_buffer.speech_started', item_id='segundo')
    assert len(events) == count
    receive('input_audio_buffer.committed', item_id='segundo')
    receive('conversation.item.input_audio_transcription.completed', item_id='segundo', transcript='Otra pregunta')
    assert events[-3:] == [
        ('speech_started', ('segundo', ('audio-viejo', 0))), ('speech_ended', None), ('question', 'Otra pregunta')]
    assert protocol.awaiting_playback and not protocol.response_pending
    count = len(events)
    receive('response.output_audio.delta', response_id='respuesta-vieja', item_id='audio-viejo', delta=chunk)
    receive('response.done', response={'id': 'respuesta-vieja', 'status': 'cancelled'})
    assert len(events) == count
    phone.send.reset_mock()
    protocol.acknowledge_interrupt('segundo', 4800, 'Stefan Zweig fue un escritor austríaco.')
    sent = [json.loads(call.args[0]) for call in phone.send.call_args_list]
    assert sent[0]['type'] == 'conversation.item.truncate' and sent[0]['audio_end_ms'] == 100
    assert sent[1]['item']['content'] == [{'type': 'output_text', 'text': 'Stefan Zweig fue un escritor austríaco.'}]
    assert sent[-1]['type'] == 'response.create'
    receive('response.created', response={'id': 'respuesta-activa'})
    receive('response.done', response={'id': 'respuesta-activa', 'status': 'cancelled'})
    protocol.check_cancelled_response(protocol.cancelled_at + .1)
    receive('input_audio_buffer.speech_started', item_id='tercero')
    protocol.check_cancelled_response(monotonic() + 1)
    receive('input_audio_buffer.committed', item_id='tercero')
    receive('conversation.item.input_audio_transcription.completed', item_id='tercero', transcript='Pregunta')
    receive('response.created', response={'id': 'cancelada-sin-voz'})
    receive('response.done', response={'id': 'cancelada-sin-voz', 'status': 'cancelled'})
    protocol.check_cancelled_response(protocol.cancelled_at + 1)
    assert events[-1] == ('turn_cancelled', None) and not protocol.committed
    count = len(events)
    receive('conversation.item.input_audio_transcription.delta', item_id='tercero', delta='Subtítulo tardío')
    protocol.check_cancelled_response(monotonic() + 1)
    assert len(events) == count
    receive('input_audio_buffer.speech_started', item_id='cuarto')
    receive('input_audio_buffer.committed', item_id='cuarto')
    receive('conversation.item.input_audio_transcription.completed', item_id='cuarto', transcript='Sigo hablando')
    receive('response.created', response={'id': 'siguiente'})
    receive('response.output_audio.delta', response_id='siguiente', item_id='audio', delta=chunk)
    receive('response.output_audio_transcript.done', response_id='siguiente', transcript='Te escucho.')
    result = receive('response.done', response={'id': 'siguiente', 'status': 'completed', 'output': []})
    assert result.question == 'Sigo hablando' and result.answer == 'Te escucho.'
    protocol.playback_finished('cuarto')
    receive('input_audio_buffer.speech_started', item_id='quinto')
    receive('input_audio_buffer.committed', item_id='quinto')
    receive('conversation.item.input_audio_transcription.completed', item_id='quinto', transcript='¿Me oyes?')
    receive('response.created', response={'id': 'sin-audio'})
    receive('response.done', response={'id': 'sin-audio', 'status': 'completed', 'output': []})
    assert events[-2] == ('turn_cancelled', None) and protocol.committed_at is None
    receive('input_audio_buffer.speech_started', item_id='timeout')
    receive('input_audio_buffer.committed', item_id='timeout')
    protocol.check_deadline(protocol.committed_at + TRANSCRIPT_SECONDS + 1)
    assert events[-1][0] == 'turn_notice' and protocol.committed_at is None
    receive('input_audio_buffer.speech_started', item_id='busqueda')
    receive('input_audio_buffer.committed', item_id='busqueda')
    receive('conversation.item.input_audio_transcription.completed', item_id='busqueda',
            transcript='Busca en internet a qué se dedicaba Stefan Zweig.')
    assert json.loads(phone.send.call_args.args[0])['response']['tool_choice'] == {
        'type': 'function', 'name': WEB_TOOL}

    phone = Mock()
    events.clear()
    protocol = ConversationProtocol(phone, (), lambda name, data: events.append((name, data)), 'cedar')
    phone.send.reset_mock()
    receive('input_audio_buffer.speech_started', item_id='fragmento')
    receive('input_audio_buffer.committed', item_id='fragmento')
    receive('conversation.item.input_audio_transcription.completed', item_id='fragmento',
            transcript='Leo, ¿me podrías decir cómo era el método de?')
    assert not protocol.response_pending and protocol.fragment_due is not None
    phone.send.assert_not_called()
    receive('input_audio_buffer.speech_started', item_id='continuacion')
    receive('input_audio_buffer.committed', item_id='continuacion')
    receive('conversation.item.input_audio_transcription.completed', item_id='continuacion',
            transcript='De ideación de Nikola Tesla.')
    assert events[-1] == ('question', 'Leo, ¿me podrías decir cómo era el método de ideación de Nikola Tesla.')
    assert protocol.response_pending
    assert sum(json.loads(call.args[0])['type'] == 'response.create' for call in phone.send.call_args_list) == 1
    receive('response.created', response={'id': 'respuesta-tesla'})
    receive('response.output_audio.delta', response_id='respuesta-tesla', item_id='audio-tesla', delta=chunk)
    receive('response.output_audio_transcript.done', response_id='respuesta-tesla',
            transcript='Tesla probaba sus máquinas mentalmente.')
    receive('response.done', response={'id': 'respuesta-tesla', 'status': 'completed', 'output': []})
    protocol.playback_finished('continuacion')
    phone.send.reset_mock()
    receive('input_audio_buffer.speech_started', item_id='asentimiento')
    receive('input_audio_buffer.committed', item_id='asentimiento')
    receive('conversation.item.input_audio_transcription.completed', item_id='asentimiento', transcript='Yeah.')
    assert [json.loads(call.args[0]) for call in phone.send.call_args_list] == [
        {'type': 'conversation.item.delete', 'item_id': 'asentimiento'}]
    receive('input_audio_buffer.speech_started', item_id='sin-continuacion')
    receive('input_audio_buffer.committed', item_id='sin-continuacion')
    receive('conversation.item.input_audio_transcription.completed', item_id='sin-continuacion',
            transcript='Quería preguntarte por el método de')
    protocol.check_deadline(protocol.fragment_due + .001)
    assert events[-1] == ('question', 'Quería preguntarte por el método de') and protocol.response_pending
    protocol.last_reply = '¿Te referías al método de Tesla?'
    receive('input_audio_buffer.speech_started', item_id='confirmacion')
    receive('input_audio_buffer.committed', item_id='confirmacion')
    receive('conversation.item.input_audio_transcription.completed', item_id='confirmacion', transcript='Yeah.')
    assert events[-1] == ('question', 'Yeah.') and protocol.response_pending
    receive('input_audio_buffer.speech_started', item_id='agenda-confirmada')
    receive('input_audio_buffer.committed', item_id='agenda-confirmada')
    protocol.agenda_confirmation_ready = True
    receive('conversation.item.input_audio_transcription.completed', item_id='agenda-confirmada', transcript='Sí.')
    assert json.loads(phone.send.call_args.args[0])['response']['tool_choice'] == {
        'type': 'function', 'name': REMINDER_TOOL}

    lookup = RealtimeVoice(quick, lambda: 'Privado')
    lookup.worker = Mock(commands=SimpleQueue(), cancelled=Event())
    lookup.conversation = True
    lookup.web_token, lookup.input_item = 'prueba', 'busqueda'
    phrase = 'Busca en internet a qué se dedicaba Stefan Zweig.'
    with patch.object(lookup.web, 'send') as send_web:
        lookup.request_tool(lookup.generation, (WEB_TOOL, {}, phrase))
        assert send_web.call_args.args[0] == Provider.preset('openai', reasoning='high')
        assert send_web.call_args.args[1:] == (phrase, '', (), 'prueba')
        assert send_web.call_args.kwargs == {'web': True, 'voice_lookup': True}
        lookup.finish_web('Fue escritor.')
        command, (item, output, context) = lookup.worker.commands.get_nowait()
        assert (command, item, json.loads(output), context) == (
            'scoped_tool', 'busqueda', {'resultado_web': 'Fue escritor.'}, '')
        lookup.request_tool(lookup.generation, (WEB_TOOL, {}, 'No busques en internet a Zweig.'))
        assert send_web.call_count == 1
        assert 'error' in json.loads(lookup.worker.commands.get_nowait()[1][1])
        lookup.handle(lookup.generation, 'question', 'No es Stan Sway, es Stefan Zweig.')
        lookup.request_tool(lookup.generation, (WEB_TOOL, {
            'nombres': ['Stefan Zweig', 'Dato privado imaginado'],
        }, '¿Qué opinaba él sobre Vasco Núñez de Balboa?'))
        assert send_web.call_args.args[1] == (
            '¿Qué opinaba él sobre Vasco Núñez de Balboa?\nNombres mencionados por el usuario: Stefan Zweig')
        lookup.finish_web('Una fuente.')
        assert lookup.worker.commands.get_nowait()[0] == 'scoped_tool'
        lookup.request_tool(lookup.generation, (WEB_TOOL, {}, phrase))
        lookup.interrupt_output(None)
        lookup.finish_web('Resultado tardío.')
        assert lookup.worker.commands.empty()
    lookup.stop()

    runner = VoiceWorker.__new__(VoiceWorker)
    runner.commands = SimpleQueue()
    runner.commands.put(('commit', None))
    runner.cancelled = Event()
    stopped_socket = Mock()
    stopped_socket.__enter__ = Mock(return_value=stopped_socket)
    stopped_socket.__exit__ = Mock(return_value=False)

    def receive_until_stopped(*, timeout):
        if stopped_socket.recv.call_count == 1:
            return '{"type":"session.updated"}'
        if stopped_socket.recv.call_count == 2:
            return '{"type":"input_audio_buffer.committed","item_id":"i"}'
        if stopped_socket.recv.call_count == 3:
            return ('{"type":"conversation.item.input_audio_transcription.completed",'
                    '"item_id":"i","transcript":"Hola."}')
        runner.cancelled.set()
        raise TimeoutError

    stopped_socket.recv.side_effect = receive_until_stopped
    with patch('assistant_realtime.realtime_socket', return_value=stopped_socket):
        runner.run('prueba', (), Mock(), 'cedar')
    assert json.loads(stopped_socket.send.call_args.args[0]) == {'type': 'response.cancel'}

    delayed = RealtimeVoice(quick, lambda: '')
    entered, release, closed = Event(), Event(), Event()
    opening_threads = []
    mic = Mock()
    mic.finish.side_effect = lambda **_: closed.set()

    def open_slowly(*args, **kwargs):
        opening_threads.append(get_ident())
        entered.set()
        release.wait(2)
        return mic

    with (patch('assistant_realtime.QGuiApplication.platformName', return_value='windows'),
          patch('assistant_realtime.Microphone', side_effect=open_slowly),
          patch('assistant_realtime.VoiceWorker')):
        try:
            delayed.start('prueba', ())
            assert entered.wait(1) and opening_threads != [get_ident()]
            delayed.tick()
            assert delayed.busy and delayed.microphone is None
            delayed.stop()
            assert not delayed.busy
            try:
                delayed.start('prueba', ())
            except ValueError as error:
                assert 'ocupado' in str(error)
            else:
                raise AssertionError('La apertura anterior sigue dentro del controlador.')
        finally:
            release.set()
        assert closed.wait(1)
        mic.finish.assert_called_once_with(discard=True, pcm=True)

    provider = Provider.preset('openai')
    quick.apply_connections(AssistantSettings(text=provider, realtime=True), set())
    quick.populate_reasoning_menu()
    voice_efforts = {action.text(): action for action in quick.voice_reasoning_menu.actions()}
    assert voice_efforts['Medio'].isChecked()
    voice_efforts['Alto'].trigger()
    assert AssistantSettings.load(quick.config_path).realtime_reasoning == 'high'
    quick.question.clear()
    quick.hide()
    worker = Mock(commands=SimpleQueue())
    clip = Mock(text=read_clipboard)
    voice = quick.realtime
    previous_turns = quick.session.turns
    def start_dictation(*_, **__):
        quick.voice.mode = 'dictate'
        return True

    with patch('assistant_realtime.connect', None), patch.object(quick.voice, 'start', side_effect=start_dictation) as fallback:
        quick.open_at_cursor(shortcut=True)
        fallback.assert_called_once_with('dictate', settings=quick.connections)
        assert quick.isVisible() and quick.direct_voice
    quick.close()
    with patch('assistant_realtime.VoiceWorker', return_value=worker) as start_worker, \
            patch('assistant_realtime.Microphone') as microphone, \
            patch('assistant_realtime.PcmSpeaker') as speaker, \
            patch.dict(os.environ, {'OPENAI_API_KEY': 'prueba-local'}), \
            patch.object(QApplication, 'clipboard', return_value=clip):
        mic = microphone.return_value
        speaker.return_value.played_bytes = 0
        voiced = b'\x00\x20' * (5 * FRAME_BYTES)
        mic.read_pcm.return_value = voiced + bytes(19 * FRAME_BYTES)
        mic.finish.return_value = b''
        quick.open_at_cursor(shortcut=True)
        assert voice.busy and quick.compact_voice and quick.voice_info.isVisible()
        assert quick.voice_caption.text() == 'Escuchando…'
        assert quick.speaking_orb.glyph == 'pause'
        generation = voice.generation
        voice.handle(generation, 'question_preview', 'Ya estoy hablando en directo')
        assert quick.voice_caption.text().endswith('en directo')
        assert quick.voice_info.accessibleDescription() == 'Ya estoy hablando en directo'
        quick.speaking_orb.click()
        assert quick.speaking_orb.glyph == 'play' and voice.capture_paused_at is not None
        assert voice.microphone is mic and not mic.finish.called and worker.commands.empty()
        mic.read_pcm.return_value = b''
        voice.tick()
        assert voice.microphone is mic and not mic.finish.called
        quick.speaking_orb.click()
        mic.read_pcm.return_value = voiced + bytes(19 * FRAME_BYTES)
        assert quick.speaking_orb.glyph == 'pause'
        assert [call.args for call in mic.set_paused.call_args_list] == [(True,), (False,)]
        quick.question.setPlainText('Mientras hablo')
        assert quick.answer.bubbles[-1].text() == 'Ya estoy hablando en directo'
        voice.tick()
        assert voice.microphone is mic
        mic.read_pcm.return_value = bytes(60 * FRAME_BYTES) + voiced
        voice.tick()
        assert voice.microphone is mic  # Speech resumed in the same captured batch.
        mic.read_pcm.return_value = bytes(60 * FRAME_BYTES)
        voice.tick()
        assert voice.microphone is None and quick.status.isHidden()
        assert quick.speaking_orb.accessibleName() == 'Interrumpir respuesta y hablar'
        commands = []
        while not worker.commands.empty():
            commands.append(worker.commands.get_nowait()[0])
        assert commands[-1] == 'commit' and commands.count('commit') == 1
        assert commands == ['audio', 'audio', 'audio', 'commit']
        voice.handle(generation, 'question', 'Hola')
        assert quick.status.isHidden()
        voice.handle(generation, 'caption', 'Buenas.')
        voice.handle(generation, 'audio', turn_audio)
        assert quick.status.isHidden() and quick.speaking_orb.glyph == 'mic'
        assert not quick.live_reply and quick.voice_caption.text() == 'Hola'
        speaker.return_value.advance.return_value = .25
        speaker.return_value.buffers = True
        speaker.return_value.played_bytes = PLAYOUT_BYTES_PER_MS * 500
        voice.tick()
        assert quick.live_reply == 'Buenas.' and quick.voice_caption.text() == 'Buenas.'
        quick.toggle_playback_pause()
        assert quick.isVisible() and quick.playback_paused and voice.busy
        final_caption = 'Buenas. ¿Qué tal? La respuesta todavía sigue.'
        voice.handle(generation, 'caption_final', final_caption)
        voice.handle(generation, 'result', VoiceExchange('Hola', final_caption, '', 100))
        voice.tick()
        assert quick.live_reply == 'Buenas.'
        quick.toggle_playback_pause()
        voice.tick()
        assert quick.live_reply.strip() == 'Buenas.' and voice.busy
        speaker.return_value.played_bytes = PLAYOUT_BYTES_PER_MS * 1100
        voice.tick()
        assert quick.live_reply.strip() == 'Buenas. ¿Qué tal?' and voice.busy
        assert [call.args for call in speaker.return_value.set_paused.call_args_list] == [(True,), (False,)]
        speaker.return_value.played_bytes = len(turn_audio)
        speaker.return_value.buffers = ()
        voice.tick()
        assert not voice.busy and quick.session.turns[-1].answer == final_caption
        assert quick.live_reply == final_caption
        assert quick.question.toPlainText() == 'Mientras hablo'
        quick.question.clear()
        assert len(quick.session.turns) == len(previous_turns) + 1
        blocks = [call.args[0] for call in speaker.return_value.write.call_args_list]
        assert b''.join(blocks) == turn_audio and max(map(len, blocks)) <= PLAYOUT_BLOCK_BYTES
        speaker.return_value.close.assert_called_once()
        read_clipboard.reset_mock()
        quick.open_at_cursor(shortcut=True)
        generation = voice.generation
        mic.read_pcm.return_value = voiced
        voice.tick()
        quick.open_at_cursor(shortcut=True)
        assert voice.busy and voice.microphone is None
        turn_id = quick.session.pending.id
        voice.handle(generation, 'question', 'Lee el portapapeles')
        voice.handle(generation, 'tool', (tools.clipboard, {}, 'Lee el portapapeles'))
        read_clipboard.assert_called_once_with()
        read_clipboard.reset_mock()
        voice.handle(generation, 'audio', turn_audio)
        voice.handle(generation, 'caption', 'Lo primero fue esto.')
        speaker.return_value.played_bytes += PLAYOUT_BYTES_PER_MS * 1500
        voice.tick()
        quick.open_at_cursor()
        assert not voice.busy and voice.microphone is None
        QApplication.processEvents()
        assert not quick.compact_voice and quick.question.hasFocus()
        assert quick.dictate_button.isEnabled() and quick.attach_button.isEnabled()
        interrupted = quick.session.turns[-1]
        assert interrupted.id == turn_id and interrupted.partial and interrupted.provider == 'openai'
        assert interrupted.context == 'El código es Lima.' and interrupted.answer == 'Lo primero fue esto.'
        assert len(quick.session.turns) == len(previous_turns) + 2
        quick.open_at_cursor(shortcut=True)
        assert voice.busy and voice.microphone is not None and voice.generation != generation
        generation = voice.generation
        voice.tick()
        quick.open_at_cursor(shortcut=True)
        voice.handle(generation, 'caption', 'Frená acá')
        assert quick.voice_stop.process is None
        quick.stop_by_voice('Frená acá')
        quick.stop_by_voice('Cicerón, pará')
        assert voice.busy and voice.microphone is None
        quick.stop()
        quick.close()
        voice.handle(generation, 'tool', (tools.clipboard, {}, 'Lee el portapapeles.'))
        read_clipboard.assert_not_called()
        assert not voice.busy and len(quick.session.turns) == len(previous_turns) + 2
        quick.open_at_cursor()
        quick.realtime_action.trigger()
        assert voice.busy and voice.microphone is mic and quick.compact_voice and voice.conversation
        voice.handle(voice.generation, 'question_preview', 'Revisar el plano')
        quick.stop_turn_action.trigger()
        assert quick.question.toPlainText() == 'Revisar el plano' and not voice.busy
        quick.question.clear()
        quick.start_voice_turn()
        assert voice.busy
        quick.dismiss()
        assert quick.isVisible() and quick.closing_fade.running and not voice.busy
        settle(quick.closing_fade.finished)
        assert not quick.isVisible()

        # A file picked during a voice turn belongs to the next written message.
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / 'plano.txt'
            path.write_text('El plano mide cuatro metros.', encoding='utf-8')
            quick.open_at_cursor()
            assert quick.speaking_orb.glyph == 'send' and not quick.speaking_orb.isEnabled()
            quick.question.setPlainText('¿Cuánto mide el plano?')
            quick.start_voice_turn(realtime_requested=True)
            assert voice.busy and quick.recording and not quick.compact_voice
            assert quick.speaking_orb.glyph == 'send'
            assert quick.attach_button.isEnabled()
            with patch('assistant_quick.QFileDialog.getOpenFileNames', return_value=([str(path)], '')), \
                    patch.object(QThreadPool, 'globalInstance') as pool:
                quick.attach_button.click()
                task = pool.return_value.start.call_args.args[0]
            assert quick.recording and quick.importing and not quick.session.pending.sources
            voice.tick()
            quick.send_voice_input()
            assert quick.speaking_orb.glyph == 'stop' and not quick.recording
            assert quick.importing and not task.cancelled.is_set()
            quick.finish_import(task.generation, [ContextFile.read(path)], [])
            assert quick.question.toPlainText() == '¿Cuánto mide el plano?' and quick.session.paths == (path,)
            with patch.object(quick.connection, 'send') as send:
                quick.speaking_orb.click()
                assert 'cuatro metros' in send.call_args.args[2]
                assert not voice.busy
            quick.stop()
            assert quick.realtime_action.isEnabled()
            quick.start_voice_turn(realtime_requested=True)
            assert voice.busy and voice.attached_files[0].path == path and not quick.session.pending.context
            voice.tick()
            quick.send_voice_input()
            voice.handle(voice.generation, 'tool', (tools.files, {}, 'Lee el archivo adjunto'))
            assert 'cuatro metros' in voice.authorized_context
            quick.stop()
            quick.session.remove_file(path)
            quick.question.clear()
            quick.close()

        for open_voice in (center.open_assistant_entry, center.open_assistant_voice,
                           lambda: center.open_assistant_from_edge(shortcut=True), center.activate_assistant_voice):
            open_voice()
            assert quick.isVisible() and quick.compact_voice and voice.conversation and quick.recording
            quick.close()

        center.open_assistant_hotkey(shortcut=True)
        assert quick.continuous_voice and quick.recording and voice.conversation
        generation = voice.generation
        while not worker.commands.empty():
            worker.commands.get_nowait()
        voice.handle(generation, 'speech_started', ('recordatorio', None))
        voice.handle(generation, 'tool', (REMINDER_TOOL, {
            'action': 'create', 'title': 'Llamar a Marta', 'when': '2099-12-01T10:00',
        }, 'Recuérdame llamar a Marta el primero de diciembre a las diez'))
        item, output, context = voice.worker.commands.get_nowait()[1]
        assert item == 'recordatorio' and not context and 'confirmar' in json.loads(output)
        assert not any(reminder.title == 'Llamar a Marta' for reminder in center.reminders.load())
        voice.handle(generation, 'speech_started', ('confirmacion-prematura', None))
        voice.handle(generation, 'question', 'Sí.')
        voice.handle(generation, 'tool', (REMINDER_TOOL, {}, 'Sí.'))
        assert 'error' in json.loads(voice.worker.commands.get_nowait()[1][1])
        assert not any(reminder.title == 'Llamar a Marta' for reminder in center.reminders.load())
        voice.handle(generation, 'turn_cancelled', None)
        quick.question.clear()
        voice.handle(generation, 'speech_started', ('propuesta', None))
        voice.handle(generation, 'tool', (REMINDER_TOOL, {
            'action': 'create', 'title': 'Llamar a Marta', 'when': '2099-12-01T10:00',
        }, 'Recuérdame llamar a Marta el primero de diciembre a las diez'))
        proposal = json.loads(voice.worker.commands.get_nowait()[1][1])['confirmar']
        voice.handle(generation, 'audio', audio)
        speaker.return_value.buffers = ()
        voice.handle(generation, 'result', VoiceExchange('Llamar a Marta', proposal, '', 100))
        voice.finish_played_response()
        assert voice.agenda_ready and voice.worker.commands.get_nowait() == ('played', ('propuesta', True))
        voice.handle(generation, 'speech_started', ('confirmacion', None))
        voice.handle(generation, 'question', 'Sí.')
        voice.handle(generation, 'tool', (REMINDER_TOOL, {
            'action': 'create', 'title': 'Otro título', 'when': '2099-12-05T13:00',
        }, 'Sí.'))
        assert 'Recordatorio guardado' in voice.worker.commands.get_nowait()[1][1]
        assert center.reminders.load()[0].title == 'Llamar a Marta'
        voice.handle(generation, 'audio', audio)
        voice.handle(generation, 'result', VoiceExchange('Sí.', 'Guardado.', '', 100))
        voice.finish_played_response()
        assert voice.worker.commands.get_nowait() == ('played', ('confirmacion', False))
        voice.handle(generation, 'speech_started', ('uno', None))
        voice.handle(generation, 'speech_ended', None)
        voice.handle(generation, 'question', 'Te voy a interrumpir')
        voice.handle(generation, 'audio', turn_audio)
        voice.handle(generation, 'caption', 'Hasta acá. Esta parte todavía no se oyó.')
        speaker.return_value.played_bytes += PLAYOUT_BYTES_PER_MS * 650
        mic.read_pcm.return_value = soft * 9 + silence * 3
        levels = QSignalSpy(voice.level)
        with patch.object(speaker.return_value, 'advance', return_value=.1):
            voice.tick()
        assert levels.count() == 1 and levels.at(0)[0] > .35
        assert voice.microphone is mic and voice.speaker is not None
        voice.handle(generation, 'speech_started', ('dos', ('respuesta', 0)))
        assert voice.microphone is mic and voice.speaker is None and quick.recording
        assert quick.session.turns[-1].partial
        assert quick.recent_chats[0].messages[-1] == ('Te voy a interrumpir', 'Hasta acá.')
        assert 'Respuesta parcial' not in quick.conversation_markdown()
        voice.handle(generation, 'speech_ended', None)
        voice.handle(generation, 'question', 'Ahora quiero otra cosa')
        voice.handle(generation, 'audio', audio)
        voice.handle(generation, 'result', VoiceExchange('Ahora quiero otra cosa', 'Claro.', '', 100))
        voice.tick()
        assert quick.session.turns[-1].answer == 'Claro.' and quick.recording
        assert quick.continuous_voice and voice.generation == generation
        voice.handle(generation, 'speech_started', ('tres', None))
        voice.handle(generation, 'speech_ended', None)
        voice.handle(generation, 'question', 'Ya terminó la respuesta')
        voice.handle(generation, 'audio', audio)
        voice.handle(generation, 'caption', 'Así es.')
        speaker.return_value.buffers = ()
        voice.handle(generation, 'result', VoiceExchange('Ya terminó la respuesta', 'Así es.', '', 100))
        voice.handle(generation, 'speech_started', ('cuatro', ('audio-tres', 0)))
        assert quick.session.turns[-1].answer == 'Así es.' and not quick.session.turns[-1].partial
        voice.handle(generation, 'speech_ended', None)
        voice.handle(generation, 'question', 'Consulta cancelada')
        voice.handle(generation, 'turn_cancelled', None)
        assert quick.compact_voice and quick.continuous_voice and quick.recording
        assert voice.generation == generation and voice.microphone is mic and quick.session.pending is None
        assert quick.question.toPlainText() == 'Consulta cancelada'
        quick.question.clear()
        quick.speaking_orb.click()
        assert quick.playback_paused and voice.capture_paused_at is not None
        quick.speaking_orb.click()
        assert not quick.playback_paused and voice.capture_paused_at is None
        quick.open_at_cursor(shortcut=True, continuous=True)
        assert not voice.busy and not quick.continuous_voice and not quick.next_voice_turn.isActive()
        if quick.closing_fade.running:
            settle(quick.closing_fade.finished)
        assert not quick.isVisible()

        center.open_assistant_hotkey(shortcut=True)
        mic.read_pcm.return_value = soft * 6 + silence * 3
        voice.idle_since = monotonic() - CONVERSATION_IDLE_SECONDS - 1
        voice.tick()
        assert voice.busy and monotonic() - voice.idle_since < 1
        mic.read_pcm.return_value = b''
        voice.idle_since = monotonic() - CONVERSATION_IDLE_SECONDS - 1
        chat_id, history = quick.chat_id, quick.session.history()
        voice.tick()
        assert not voice.busy and not quick.continuous_voice
        if quick.closing_fade.running:
            settle(quick.closing_fade.finished)

        center.open_assistant_hotkey(shortcut=True)
        assert quick.chat_id == chat_id and start_worker.call_args.args[1] == history
        assert start_worker.call_args.kwargs['reasoning'] == 'high'
        voice.tick()
        assert voice.busy and voice.conversation
        quick.press_voice()
        assert quick.playback_paused and voice.capture_paused_at is not None
        voice.capture_paused_at = monotonic() - CONVERSATION_IDLE_SECONDS + 1
        voice.tick()
        assert voice.busy and quick.playback_paused
        voice.capture_paused_at = monotonic() - CONVERSATION_IDLE_SECONDS - 1
        voice.tick()
        assert not voice.busy and not voice.timer.isActive()
        if quick.closing_fade.running:
            settle(quick.closing_fade.finished)

        center.open_assistant_hotkey(shortcut=True)
        voice.tick()
        generation = voice.generation
        voice.handle(generation, 'speech_started', ('sin-final', None))
        mic.read_pcm.return_value = soft * 6
        voice.utterance_activity = monotonic() - 60
        voice.tick()
        assert voice.busy and monotonic() - voice.utterance_activity < 1
        mic.read_pcm.return_value = b''
        voice.utterance_activity = monotonic() - CONVERSATION_IDLE_SECONDS - 1
        voice.tick()
        assert not voice.busy and not quick.continuous_voice
        if quick.closing_fade.running:
            settle(quick.closing_fade.finished)

        center.open_assistant_hotkey(shortcut=True)
        voice.tick()
        voice.handle(voice.generation, 'speech_started', ('sin-audio', None))
        voice.handle(voice.generation, 'speech_ended', None)
        voice.handle(voice.generation, 'result', VoiceExchange('Una pregunta', 'Una respuesta.', '', 0))
        voice.tick()
        assert quick.session.turns[-1].answer == 'Una respuesta.' and voice.idle_since is not None
        voice.handle(generation, 'result', VoiceExchange('Evento viejo', 'Ignorar', '', 0))
        assert voice.result is None
        quick.close()

        center.open_assistant_hotkey(shortcut=True)
        voice.tick()
        voice.handle(voice.generation, 'speech_started', ('con-error', None))
        voice.handle(voice.generation, 'question', 'Quiero seguir hablando')
        voice.handle(voice.generation, 'error', 'Se interrumpió la conexión de voz.')
        assert quick.compact_voice and not voice.busy and not quick.voice_review
        assert quick.question.toPlainText() == 'Quiero seguir hablando'
        with patch.object(quick, 'start_voice_conversation') as retry_voice:
            quick.press_voice()
            retry_voice.assert_called_once_with()
        quick.question.clear()
        quick.close()

        from assistant_session import AssistantSession, TURN_LIMIT

        full_session = AssistantSession()
        for _ in range(TURN_LIMIT):
            request = full_session.begin('Pregunta de prueba')
            full_session.complete(request.id, 'Respuesta de prueba')
        center.open_assistant_hotkey(shortcut=True)
        voice.tick()
        with patch.object(quick, 'session', full_session), patch.object(quick, 'voice_request_id', None):
            voice.handle(voice.generation, 'speech_started', ('límite', None))
            assert not voice.busy and not quick.continuous_voice and quick.compact_voice
            assert str(TURN_LIMIT) in quick.status.text() and full_session.pending is None
        quick.stop()
        quick.close()

        quick.open_at_cursor()
        quick.sol_action.trigger()
        quick.populate_reasoning_menu()
        text_efforts = {action.text(): action for action in quick.text_reasoning_menu.actions()}
        assert text_efforts['Medio'].isChecked()
        text_efforts['Alto'].trigger()
        quick.question.setPlainText('Consulta de prueba con Sol')
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'prueba-local'}), patch.object(quick.connection, 'send') as send:
            quick.send()
            provider = send.call_args.args[0]
            assert provider.model == 'gpt-6.2-sol'
            assert provider.payload('Prueba', '', [])['reasoning_effort'] == 'high'
            assert quick.sol_action.isChecked()
            quick.answer_received('Respuesta de prueba')
            quick.sol_action.trigger()
            assert not quick.sol_action.isChecked()
            quick.question.setPlainText('Consulta habitual')
            quick.send()
            provider = send.call_args.args[0]
            assert provider.model == 'gpt-6-luna'
            assert provider.payload('Prueba', '', [])['reasoning_effort'] == 'xhigh'
            assert AssistantSettings.load(quick.config_path).text_reasoning == {'gpt-6.2-sol': 'high'}
            quick.stop()
        quick.question.clear()
        quick.close()


def check_daily_flow(quick, access, dock_button, directory):
    from assistant_connection import Provider
    from assistant_context import CONTEXT_LIMIT, ContextFile
    from assistant_settings import AssistantSettings

    payroll = directory / 'pagos.txt'
    minutes = directory / 'reunión.md'
    unsupported = directory / 'imagen.png'
    payroll.write_text('Pago anual y cuentas.\n' * 230 + 'La comisión de tesorería es de 17 euros.', encoding='utf-8')
    minutes.write_text('La reunión será el sábado.', encoding='utf-8')
    unsupported.write_bytes(bytes(12))
    clipboard = Mock()
    clipboard.text.return_value = 'Verificar con administración.'
    with patch.object(QApplication, 'clipboard', return_value=clipboard):
        assert [action.text() for action in dock_button.context_menu.actions()] == [
            'Voz en directo', 'Chat escrito']
        with patch.object(quick, 'start_voice_turn') as talk:
            dock_button.context_menu.actions()[0].trigger()
            talk.assert_called_once()
        dock_button.context_menu.actions()[1].trigger()
        clipboard.text.assert_not_called()

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path)) for path in (payroll, minutes, unsupported)])
    with patch.object(quick, 'add_files') as add:
        move = Qt.DropAction.MoveAction
        copy = Qt.DropAction.CopyAction
        for event_type, handler, point in ((QDragEnterEvent, quick.dragEnterEvent, QPoint()),
                                          (QDragMoveEvent, quick.dragMoveEvent, QPoint()),
                                          (QDropEvent, quick.dropEvent, QPointF())):
            event = event_type(point, move, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            handler(event)
            assert not event.isAccepted()
            event = event_type(point, copy | move, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier)
            handler(event)
            assert event.isAccepted() and event.dropAction() == copy
        add.assert_called_once_with([payroll, minutes, unsupported])
    quick.question.insertFromMimeData(mime)
    assert quick.importing and quick.speaking_orb.accessibleName() == 'Cancelar carga'
    assert QThreadPool.globalInstance().waitForDone(3000)
    QApplication.processEvents()
    assert not quick.importing and quick.session.paths == (payroll, minutes)
    assert 'imagen.png' in quick.status.text()
    provider = Provider('http://127.0.0.1:5555/chat', model='modelo-prueba')
    quick.provider = provider
    quick.question.setPlainText('Cuánto es la comision de tesoreria según lo que copié?')
    with patch.object(quick.connection, 'send') as send, patch.object(QApplication, 'clipboard', return_value=clipboard):
        QTest.keyClick(quick.question, Qt.Key.Key_Return)
        selected = send.call_args.args[2]
        assert send.call_args.kwargs == {'detailed': False}
        clipboard.text.assert_called_once_with()
        quick.answer_failed('Sin saldo de API.')
        clipboard.text.return_value = 'Otro texto copiado para otra tarea.'
        quick.send()
        clipboard.text.assert_called_once_with()
        assert send.call_args.args[2] == selected
    assert '17 euros' in selected and '[Portapapeles]' in selected and 'pagos.txt · líneas' in selected
    assert 'Verificar con administración.' in selected and 'reunión.md' not in selected and str(directory) not in selected
    assert len(selected) <= CONTEXT_LIMIT
    assert 'Ajusta la extensión a la pregunta' in provider.payload('Pregunta', selected, [])['messages'][0]['content']
    quick.answer_received('Respuesta detallada de la tesorería.')
    assert quick.session.turns[-1].context == selected and not quick.session.clipboard
    assert len(quick.session.paths) == 2
    editor_height = quick.input_group.height()
    editor_width = quick.input_group.width()
    compact_width = quick.composer_clip.width()
    with patch.object(quick, 'animate_views', return_value=True):
        quick.expand_button.click()
        assert quick.expansion.running and quick.composer_clip.width() == compact_width
        envelope = quick.size()
        quick.expansion.curve.setCurrentTime(quick.expansion.duration // 2)
        assert compact_width < quick.composer_clip.width() < envelope.width() - 12
        assert quick.size() == envelope
        settle(quick.expansion.finished)
    area = quick.screen().availableGeometry()
    app.processEvents()
    assert quick.expanded and quick.answer.height() > area.height() * .60, (
        area, quick.answer.height(), quick.input_group.height(), quick.composer_clip.height(), quick.expansion_progress)
    assert quick.input_group.height() == editor_height
    assert abs(quick.input_group.width() - round(editor_width * 1.10)) <= 2
    bottom = quick.composer_clip.mapToGlobal(quick.composer_clip.rect().bottomLeft()).y()
    assert area.bottom() - bottom == quick.CHAT_BOTTOM + quick.CHAT_SLIDE + quick.EXPANDED_BOTTOM_MARGIN
    quick.expand_button.click()
    if quick.expansion.running:
        settle(quick.expansion.finished)
    assert not quick.expanded and 44 <= quick.answer.height() <= quick.HISTORY_HEIGHT

    clipboard.text.reset_mock()
    with patch.object(quick.connection, 'send') as send, patch.object(QApplication, 'clipboard', return_value=clipboard):
        quick.received_transcript('Qué día es la reunión')
        send.assert_not_called()
        quick.send()
        assert send.call_args.args[1] == 'Qué día es la reunión'
        assert 'sábado' in send.call_args.args[2] and '[Portapapeles]' not in send.call_args.args[2]
        clipboard.text.assert_not_called()
    with patch.object(quick.voice, 'start', return_value=True) as reading:
        quick.answer_received('Es el sábado.')
        reading.assert_not_called()
        menu, action = read_action(quick.answer.bubbles[-1])
        assert action.isEnabled()
        action.trigger()
        menu.close()
        reading.assert_called_once_with('read', 'Es el sábado.', settings=quick.connections)

    quick.question.setPlainText('Borrador')
    with patch.object(quick.voice, 'start', return_value=True):
        quick.dictate()
    quick.question.setPlainText('Borrador existente')
    with patch.object(quick.connection, 'send') as send:
        quick.received_transcript('Texto dictado')
        send.assert_not_called()
    assert quick.question.toPlainText() == 'Borrador existente Texto dictado'
    assert not quick.status.isVisible()
    quick.question.undo()
    assert quick.question.toPlainText() == 'Borrador existente'
    quick.question.redo()
    with patch.object(quick.connection, 'send'):
        quick.send()
    quick.speaking_orb.click()
    assert quick.isVisible() and quick.session.pending is None
    assert quick.question.toPlainText() == 'Borrador existente Texto dictado'
    assert not quick.status.isVisible()
    with patch.object(quick.connection, 'send'):
        quick.send()
    pending = quick.session.pending
    assert pending is not None
    quick.open_voice_conversation()
    assert quick.session.pending is pending and not quick.compact_voice
    quick.close_button.click()
    if quick.closing_fade.running:
        settle(quick.closing_fade.finished)
    assert not quick.isVisible() and quick.session.pending is pending
    quick.open_at_cursor()
    assert quick.session.pending is pending
    quick.stop()
    assert quick.question.toPlainText() == 'Borrador existente Texto dictado'
    with patch.object(quick.connection, 'send'):
        quick.send(spoken=True)
    dock_button.click()
    assert quick.isVisible() and quick.session.pending is None
    QTest.keyClick(quick.question, Qt.Key.Key_Escape)
    settle(quick.closing_fade.finished)
    assert not quick.isVisible()
    dock_button.context_menu.actions()[1].trigger()
    assert quick.isVisible() and len(quick.session.paths) == 2
    message = wintypes.MSG()
    message.message = 0x0312
    message.wParam = access.SHORTCUT_ID
    quick.hide()
    with patch.object(access, 'registered', True), patch.object(quick.voice, 'start') as voice, \
            patch.object(quick, 'isActiveWindow', return_value=True):
        assert access.nativeEventFilter(b'windows_dispatcher_MSG', ctypes.addressof(message)) == (True, 0)
        assert access.nativeEventFilter(b'windows_dispatcher_MSG', ctypes.addressof(message)) == (True, 0)
        QApplication.processEvents()
        access.nativeEventFilter(b'windows_dispatcher_MSG', ctypes.addressof(message))
        QApplication.processEvents()
        assert quick.isVisible()
        voice.assert_called_once_with('dictate', settings=quick.connections)
        assert quick.compact_voice
        area = quick.screen().availableGeometry()
        assert abs(quick.geometry().center().x() - area.center().x()) <= 2
        assert quick.y() == quick.screen().geometry().top() + quick.VOICE_TOP
        assert quick.height() >= quick.VOICE_SIZE.height()
        assert not quick.mask().contains(quick.rect().topLeft())
        sphere, caption, chat = quick.voice_material_regions()
        assert sphere.width() == quick.speaking_orb.SIZE and caption.bottom() < sphere.center().y() and chat.isEmpty()
    from gpu_lens import CLEAR_MODE_ASSISTANT_STRIP, CLEAR_MODE_ASSISTANT_DROP
    from window_glass import draw_clear_material
    layer = Mock()
    layer.parentWidget.return_value = quick
    layer.width.return_value = quick.width()
    layer.height.return_value = quick.height()
    layer.caption_light = True
    with patch('window_glass.paint_optic') as optic:
        draw_clear_material(layer, None, None, type(sphere)(quick.rect()), (0, 0, 1, 1),
                            (quick.width(), quick.height()), 18, controls=False)
        assert sorted(x.kwargs['clear_mode'] for x in optic.call_args_list) == [
            CLEAR_MODE_ASSISTANT_DROP, CLEAR_MODE_ASSISTANT_STRIP]
        assert next(x.kwargs['glass_tone'] for x in optic.call_args_list
                    if x.kwargs['clear_mode'] == CLEAR_MODE_ASSISTANT_STRIP) == 1
        optic.reset_mock()
        quick.set_voice_transcript('Una consulta de prueba')
        draw_clear_material(layer, None, None, type(sphere)(quick.rect()), (0, 0, 1, 1),
                            (quick.width(), quick.height()), 18, controls=False)
        assert sorted(x.kwargs['clear_mode'] for x in optic.call_args_list) == [
            CLEAR_MODE_ASSISTANT_DROP, CLEAR_MODE_ASSISTANT_STRIP]
    quick.hide()
    access.last_shortcut.invalidate()
    with patch.object(quick.voice, 'start') as voice:
        dock_button.click()
        assert quick.compact_voice and quick.isVisible()
        dock_button.click()
        assert quick.closing_fade.running
        settle(quick.closing_fade.finished)
        assert not quick.isVisible()
        voice.assert_called_once_with('dictate', settings=quick.connections)
    quick.open_at_cursor()
    with patch.object(quick.connection, 'send'), patch.object(quick.voice, 'start') as voice:
        quick.send()
        pending = quick.session.pending
        QTest.keyClick(quick.question, Qt.Key.Key_Escape)
        settle(quick.closing_fade.finished)
        assert not quick.isVisible() and quick.session.pending is pending
        quick.open_at_cursor()
        dock_button.click()
        settle(quick.closing_fade.finished)
        assert quick.session.pending and not quick.isVisible()
        response = 'Respuesta completada mientras el panel estaba oculto.'
        quick.append_answer(response)
        quick.answer_received(response)
        voice.assert_not_called()
        assert quick.session.pending is None and 'panel estaba oculto' in quick.answer.bubbles[-1].text()
    quick.open_at_cursor()
    quick.apply_connections(AssistantSettings(), set())
    assert not quick.session.paths and quick.session.turns
    new = quick.session.begin('Consulta a otro proveedor')
    assert not new.messages() and not new.context
    quick.session.cancel(new.id)

    quick.question.clear()
    quick.provider = provider
    quick.set_voice_view(True)
    quick.direct_voice = True
    bounds = quick.geometry()
    with patch.object(quick.connection, 'send') as send:
        quick.received_transcript('Qué día es hoy')
        assert send.call_args.args[1] == 'Qué día es hoy' and send.call_args.kwargs['spoken']
        assert not send.call_args.args[2]
        assert 'tres frases cortas' in provider.payload('Pregunta', '', [], spoken=True)['messages'][0]['content']
    assert quick.voice_caption.text() == 'Qué día es hoy'
    assert quick.compact_voice and quick.geometry() == bounds
    with patch.object(quick.voice, 'start', return_value=True) as voice:
        quick.append_answer('Es domingo. ')
        assert quick.voice_caption.text() == 'Es domingo.'
        assert quick.session.pending is not None
        voice.assert_called_once_with('read', 'Es domingo.', settings=quick.connections)
        quick.voice.mode = 'read'
        quick.append_answer('Mañana es lunes.')
        quick.answer_received('Es domingo. Mañana es lunes.')
        assert voice.call_count == 1
        quick.voice.mode = None
        quick.voice.ended.emit()
        assert voice.call_args.args == ('read', 'Mañana es lunes.')
        assert voice.call_count == 2

    quick.direct_voice = True
    with patch.object(quick.connection, 'send') as send, patch.object(QApplication, 'clipboard', return_value=clipboard):
        quick.received_transcript('Resumí lo que copié')
        assert send.call_args.args[2] == 'Otro texto copiado para otra tarea.'
        clipboard.text.assert_called_once_with()
        quick.stop()
        quick.question.clear()
        clipboard.text.return_value = ''
        quick.received_transcript('Mirá mi portapapeles')
        quick.send()
        send.assert_called_once()
        assert quick.status.text() == 'No hay texto copiado.'
        quick.question.clear()
        clipboard.text.return_value = 'x' * (CONTEXT_LIMIT + 10)
        quick.question.setPlainText('Resumí lo que copié')
        quick.send()
        capped = send.call_args.args[2]
        assert len(capped) == CONTEXT_LIMIT and capped.endswith('[Texto copiado recortado]')
        quick.stop()
        quick.question.clear()

    quick.direct_voice = True
    quick.session.add_files([ContextFile.read(minutes)])
    with patch.object(quick.connection, 'send') as send:
        quick.received_transcript('Revisá esto')
        send.assert_not_called()
    assert quick.compact_voice and quick.session.paths == (minutes,)
    assert quick.speaking_orb.accessibleName() == 'Revisar antes de enviar' and quick.isVisible()
    assert quick.voice_caption.text() == 'Revisá esto'
    quick.speaking_orb.click()
    assert not quick.compact_voice and quick.isVisible()
    quick.session.remove_file(minutes)
    quick.refresh_context()


def check_recovery(center, quick, directory):
    from assistant_audio import MIC_BLOCK_BYTES, Microphone, pcm_wave, usable_wav
    from assistant_context import ContextFile
    from assistant_settings import AssistantSettings, AudioRoute

    audio = pcm_wave(bytes(3200), 16_000)
    assert usable_wav(audio) and not usable_wav(audio[:-2]) and not usable_wav(b'RIFF1234WAVE')

    def open_device(device, *_):
        device._obj.value = 1
        return 0

    def enqueue(_device, pointer, _size):
        pointer._obj.flags = 0
        pointer._obj.recorded = 0
        return 0

    def complete_block(header, block, samples):
        block[:len(samples)] = samples
        header.recorded = len(samples)
        header.flags = 1

    with patch('assistant_audio.ctypes.WinDLL') as winmm:
        api = winmm.return_value
        api.waveInOpen.side_effect = open_device
        api.waveInPrepareHeader.return_value = api.waveInStart.return_value = 0
        api.waveInAddBuffer.side_effect = enqueue
        microphone = Microphone()
        assert microphone.level() is None
        first = b'\x00\x40' * (MIC_BLOCK_BYTES // 2)
        tail = b'\x00\x20' * 64
        complete_block(*microphone.queued[0], first)
        assert .8 < microphone.level() < 1 and microphone.level() is None
        api.waveInReset.side_effect = lambda _: complete_block(*microphone.queued[0], tail) or 0
        api.waveInClose.return_value = api.waveInUnprepareHeader.return_value = 0
        assert microphone.finish() == pcm_wave(first + tail, 16_000)
        assert api.waveInUnprepareHeader.call_count == api.waveInPrepareHeader.call_count
        assert not microphone.device and not microphone.queued and not microphone.samples
        from assistant_realtime import FRAME_BYTES, FRAME_MS, RATE, TURN_SECONDS, RealtimeVoice
        from assistant_audio import SpeechEnd
        from queue import SimpleQueue
        from time import monotonic

        for seconds in (10, 20, 30, 45):
            voice = RealtimeVoice(quick, lambda: '')
            mic = voice.microphone = Microphone(RATE, frame_ms=FRAME_MS, max_seconds=TURN_SECONDS)
            voice.gate = SpeechEnd(FRAME_MS)
            voice.capture_started = monotonic()
            voice.worker = Mock(commands=SimpleQueue())
            api.waveInReset.side_effect = None
            api.waveInReset.return_value = 0
            expected = bytearray()
            received = bytearray()
            commands = voice.worker.commands
            for index in range(seconds * 1000 // FRAME_MS):
                sample = (2000 + index).to_bytes(2, 'little') * (FRAME_BYTES // 2)
                complete_block(*mic.queued[0], sample)
                expected.extend(sample)
                voice.capture()
                while not commands.empty():
                    kind, chunk = commands.get_nowait()
                    assert kind == 'audio'
                    received.extend(chunk)
            voice.finish_recording()
            voice.finish_recording()
            while not commands.empty():
                kind, chunk = commands.get_nowait()
                if kind == 'commit':
                    assert commands.empty()
                    break
                assert kind == 'audio'
                received.extend(chunk)
            else:
                raise AssertionError('Falta el cierre de la toma.')
            assert received == expected and len(received) == seconds * RATE * 2
            voice.stop()
    path = directory / 'lentitud.txt'
    path.write_text('Información que llegó tarde.', encoding='utf-8')
    with patch.object(QThreadPool, 'globalInstance') as pool:
        quick.add_files([path])
        task = pool.return_value.start.call_args.args[0]
        assert quick.importing and quick.stop_turn_action.isVisible()
        quick.import_timeout()
        assert task.cancelled.is_set() and quick.attach_button.isEnabled()
        quick.add_files([path])
        pool.return_value.start.assert_called_once()
        quick.finish_import(task.generation, [ContextFile.read(path)], [])
        assert not quick.session.paths and quick.import_task is None

    quick.connections = AssistantSettings(dictate=AudioRoute('openai'))
    draft = quick.question.toPlainText()
    with patch.dict(os.environ, {'OPENAI_API_KEY': 'prueba'}), patch('assistant_voice.Microphone') as capture:
        quick.open_at_cursor(shortcut=True)
        assert quick.compact_voice and quick.voice.microphone is not None
        assert quick.voice_info.isVisible() and quick.voice_caption.text() == 'Escuchando…'
        caption = quick.voice_caption
        assert caption.listening_intro.state() == caption.listening_intro.State.Running
        caption.listening_intro.setCurrentTime(caption.LISTENING_DELAY - 1)
        assert caption.listening_fade.currentValue() == 0
        caption.listening_intro.setCurrentTime(caption.LISTENING_DELAY + caption.listening_fade.duration() // 2)
        assert 0 < caption.listening_fade.currentValue() < 1
        quick.set_voice_transcript('Una frase de prueba')
        assert not caption.listening and caption.listening_intro.state() == caption.listening_intro.State.Stopped
        caption_y = caption.mapTo(quick, QPoint()).y()
        orb_y = quick.speaking_orb.y()
        next(button for button in center.dock.entries if button.panel_key == 'assistant').click()
        assert quick.voice.microphone is None and quick.closing_fade.running
        quick.closing_fade.curve.setCurrentTime(quick.closing_fade.duration // 2)
        assert caption.text() == 'Una frase de prueba'
        assert caption.mapTo(quick, QPoint()).y() + caption.close_offset == caption_y
        assert quick.speaking_orb.y() < orb_y and 0 < quick.windowOpacity() < 1
        settle(quick.closing_fade.finished)
        assert not quick.isVisible() and quick.voice.microphone is None
        assert quick.question.toPlainText() == draft
        capture.return_value.finish.assert_called_once_with(discard=True)
        capture.reset_mock()
        quick.open_at_cursor()
        quick.dictate()
        assert quick.voice.microphone is not None
        levels = QSignalSpy(quick.voice.level_changed)
        capture.return_value.level.return_value = .43
        quick.voice.update_level()
        assert levels.at(levels.count() - 1) == [.43]
        center.assistant_access.hotkey_timer.start()
        center.prepare_for_power_transition()
        QApplication.processEvents()
        capture.return_value.finish.assert_called_once_with(discard=True)
        capture.assert_called_once()
        assert not center.assistant_access.hotkey_timer.isActive()
        assert not quick.isVisible() and not quick.voice.busy and quick.question.toPlainText() == draft
        quick.voice.cloud_transcript('Transcripción atrasada')
        assert quick.question.toPlainText() == draft
    quick.open_at_cursor()
    from assistant_audio import SAMPLE_RATE, pcm_wave
    wav = pcm_wave(b'\x00\x20' * SAMPLE_RATE, SAMPLE_RATE)
    with patch.object(quick.voice.process, 'start') as recognize, patch('assistant_voice.Microphone') as capture:
        quick.connections = AssistantSettings()
        quick.dictate()
        capture.assert_called_once()
        recognize.assert_not_called()
        capture.return_value.finish.return_value = wav
        quick.pause_dictation_action.trigger()
        assert not recognize.called and quick.speaking_orb.accessibleName() == 'Enviar mensaje'
        assert quick.speaking_orb.isEnabled()
        quick.dictate_button.click()
        recognize.assert_called_once()
        assert quick.voice.microphone is None and quick.voice.input == wav and quick.speaking_orb.glyph == 'stop'
        input_blocks = [b'TE', b'XT Hola', b' mundo\r\n']
        with patch.object(quick.voice.process, 'readAllStandardOutput', side_effect=input_blocks):
            quick.voice.read_output()
            quick.voice.read_output()
            quick.voice.read_output()
        assert quick.voice.dictation_text == 'Hola mundo'
        quick.update_controls()
        quick.stop()
        assert quick.voice.busy
        assert not quick.voice.start('dictate')
        quick.voice.finish(0, QProcess.ExitStatus.NormalExit)
        assert not quick.voice.busy and quick.attach_button.isEnabled()

    from assistant_connection import Provider
    with (patch.object(quick, 'provider', Provider('http://localhost/chat', model='prueba')),
          patch('assistant_voice.Microphone') as capture,
          patch.object(quick.voice.process, 'start'),
          patch.object(quick.connection, 'send') as send):
        quick.question.setPlainText('Borrador')
        quick.dictate()
        capture.return_value.finish.return_value = wav
        assert quick.speaking_orb.glyph == 'send'
        quick.speaking_orb.click()
        assert quick.speaking_orb.glyph == 'send' and not quick.speaking_orb.isEnabled()
        send.assert_not_called()
        quick.voice.dictation_text = 'texto dictado'
        quick.voice.finish(0, QProcess.ExitStatus.NormalExit)
        assert send.call_args.args[1] == 'Borrador texto dictado'
        quick.stop()


def check_stream_packets(parent):
    from assistant_connection import AssistantConnection, ANTHROPIC, Provider
    from agenda_tool import NAME as REMINDER_TOOL
    from PySide6.QtNetwork import QNetworkReply

    conn = AssistantConnection(parent)
    received, failed = [], []
    conn.answered.connect(received.append)
    conn.failed.connect(failed.append)

    from assistant_tools import asks_for_web
    from assistant_markup import reply_html
    assert asks_for_web('Buscá en internet la información.')
    assert not asks_for_web('No busques en internet.')
    html = reply_html(r'**Energía**: \(E=mc^2\) ![imagen](file:///privado.png)')
    assert 'font-weight:700' in html and '<sup>2</sup>' in html and '<img' not in html
    reply = Mock()
    reply.rawHeader.return_value = b'text/event-stream'
    reply.attribute.return_value = 200
    reply.error.return_value = QNetworkReply.NetworkError.NoError
    agenda = Mock()
    agenda.run.return_value = '{"respuesta":"Recordatorio guardado."}'
    question = 'Recuérdame llamar a Marta mañana a las nueve'
    call = {'type': 'function_call', 'name': REMINDER_TOOL, 'arguments': '{"action":"create"}'}
    conn.agenda = agenda
    with patch.object(conn.network, 'post', return_value=reply) as post:
        conn.send(Provider.preset('openai'), question, '', [], 'test')
        sent = json.loads(post.call_args.args[1])
        assert [tool['name'] for tool in sent['tools']] == [REMINDER_TOOL]
        completed = {'type': 'response.completed', 'response': {'output': [call]}}
        reply.readAll.return_value = f'data: {json.dumps(completed)}\n\n'.encode()
        conn.finish(reply)
    agenda.run.assert_called_once_with({'action': 'create'}, question)
    assert received.pop() == 'Recordatorio guardado.'
    reply.readAll.reset_mock(return_value=True)
    with patch.object(conn.network, 'post', return_value=reply) as post:
        conn.send(Provider.preset('openai', reasoning='low'), '¿Qué pasó hoy?', '', [], 'test')
        outgoing, body = post.call_args.args
        payload = json.loads(body)
        assert outgoing.url().path() == '/v1/responses' and payload['tool_choice'] == 'auto'
        assert payload['reasoning']['effort'] == 'low'
        conn.send(Provider.preset('openai'), 'Resume lo adjunto', 'Documento privado', [], 'test')
        private_payload = json.loads(post.call_args.args[1])
        assert 'tools' not in private_payload
        conn.send(Provider.preset('openai'), 'Buscá en internet', 'secreto', [
            {'role': 'user', 'content': 'historial privado'}], 'test', web=True)
    outgoing, body = post.call_args.args
    payload = json.loads(body)
    assert outgoing.url().path() == '/v1/responses' and payload['tools'] == [{'type': 'web_search'}]
    assert payload['store'] is False and payload['reasoning']['effort'] == 'xhigh'
    assert b'secreto' not in body and b'historial privado' not in body
    completed = {'type': 'response.completed', 'response': {'output': [{'type': 'message', 'content': [
        {'type': 'output_text', 'text': 'Resultado.', 'annotations': [
            {'type': 'url_citation', 'end_index': 10, 'url': 'https://example.com/fuente'}]}]}]}}
    reply.readAll.return_value = b'data: ' + json.dumps(completed).encode() + b'\n\n'
    conn.finish(reply)
    answer = received.pop()
    assert answer == 'Resultado. [Fuente 1](<https://example.com/fuente>)' and not failed
    assert 'href="https://example.com/fuente"' in reply_html(answer)

    def start(mode='chat', status=200, mime=b'text/event-stream'):
        reply = Mock()
        reply.rawHeader.return_value = mime
        reply.readAll.return_value = b''
        reply.attribute.return_value = status
        reply.error.return_value = QNetworkReply.NetworkError.NoError
        with patch.object(conn.network, 'post', return_value=reply):
            conn.send(Provider('http://localhost/test', mode, 'test'), 'prueba', '', [])
        return reply

    event = 'data: {"choices":[\r\ndata: {"delta":{"content":"día"}}]}\r\n\r\n'.encode()
    for size in (1, 2, 5, 23, 4096):
        reply = start()
        payload = event + b'data: [DONE]'
        for offset in range(0, len(payload), size):
            reply.readAll.return_value = payload[offset:offset + size]
            conn.read(reply)
        reply.readAll.return_value = b''
        conn.finish(reply)
        assert received.pop() == 'día' and not failed
    for payload in (event, b'data: [invalid]\n\n',
                    event + b'data: {"choices":[{"finish_reason":"length"}]}\n\ndata: [DONE]\n\n'):
        reply = start()
        reply.readAll.return_value = payload
        conn.finish(reply)
        assert failed.pop() and not received
    for mode, payload in [('chat', b'{"choices":[{"message":{"content":"inicio"},"finish_reason":"length"}]}'),
                          (ANTHROPIC, b'{"content":[{"type":"text","text":"inicio"}],"stop_reason":"max_tokens"}'),
                          ('chat', b'{invalido')]:
        reply = start(mode, mime=b'application/json')
        reply.readAll.return_value = payload
        conn.finish(reply)
        assert failed.pop() and not received
    for status in (401, 403, 429, 500, None):
        reply = start(status=status)
        conn.finish(reply)
        assert failed.pop() and not received
    reply = start()
    reply.error.return_value = QNetworkReply.NetworkError.RemoteHostClosedError
    reply.readAll.return_value = event
    conn.finish(reply)
    assert 'cortó la conexión' in failed.pop() and not received
    previous = start()
    conn.cancel()
    fresh = start()
    conn.finish(previous)
    fresh.readAll.return_value = event + b'data: [DONE]\n\n'
    conn.finish(fresh)
    assert received == ['día'] and not failed
    conn.deleteLater()


def check_audio_workers(parent):
    from time import monotonic
    from threading import Event, get_ident
    from assistant_audio import CaptureWorker, SAMPLE_RATE, pcm_wave
    from assistant_settings import AssistantSettings, AudioRoute
    from assistant_setup import ConnectionSetup
    from assistant_voice import AssistantVoice

    def until(condition):
        deadline = monotonic() + 2
        while not condition() and monotonic() < deadline:
            QTest.qWait(10)
        assert condition()

    voice = AssistantVoice(parent)
    audio = AssistantSettings(dictate=AudioRoute('openai'))
    voiced = bytes.fromhex('0020') * (SAMPLE_RATE // 3)
    from assistant_audio import SpeechEnd
    gate = SpeechEnd(frame_ms=20)
    for _ in range(170):
        gate.feed(b'x', .6)
    for _ in range(65):
        assert not gate.feed(b'x', 0)[1]
    assert not gate.feed(b'x', .5)[1]
    for _ in range(79):
        assert not gate.feed(b'x', 0)[1]
    assert gate.feed(b'x', 0)[1]

    for data in (bytes(len(voiced)), voiced[:160], voiced):
        mic = Mock()
        mic.read_pcm.side_effect = lambda: b''
        mic.finish.return_value = data
        failed = QSignalSpy(voice.failed)
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'prueba'}), \
                patch('assistant_voice.QGuiApplication.platformName', return_value='windows'), \
                patch('assistant_voice.Microphone', return_value=mic), patch.object(voice.connection, 'start') as upload:
            assert voice.start('dictate', settings=audio)
            until(lambda: voice.capture_clock.isValid())
            voice.finish_dictation()
            voice.finish_dictation()
            until(lambda: voice.microphone is None)
            if data == voiced:
                assert upload.call_count == 1 and upload.call_args.args[-1] == pcm_wave(voiced, SAMPLE_RATE)
            else:
                upload.assert_not_called()
                assert failed.count() == 1
            voice.stop()
    dialog = ConnectionSetup(parent, parent.config_path, audio)
    mic = Mock()
    mic.read_pcm.return_value = bytes.fromhex('0020') * (SAMPLE_RATE * 3)
    mic.finish.return_value = b''
    with patch('assistant_setup.Microphone', return_value=mic), patch.object(dialog.dictate_check, 'start') as send:
        dialog.test_microphone()
        until(lambda: not dialog.testing)
        assert dialog.error.text() == 'Micrófono comprobado.'
        send.assert_not_called()
    dialog.reject()
    dialog.deleteLater()
    until(lambda: not CaptureWorker.owner.locked())
    entered, release = Event(), Event()
    threads = []

    def delayed(*_):
        threads.append(get_ident())
        entered.set()
        release.wait(2)
        return mic

    capture = CaptureWorker(delayed)
    try:
        assert entered.wait(1) and threads[0] != get_ident()
        capture.started -= 10
        try:
            capture.poll()
        except ValueError as error:
            assert 'abrirse' in str(error)
        else:
            raise AssertionError('Falta el plazo para abrir el dispositivo.')
        capture.finish(discard=True)
    finally:
        release.set()
    capture.result.result(timeout=2)
    assert not CaptureWorker.owner.locked()
    voice.deleteLater()

    # The voice gesture starts the device independently of the recognizer.
    # A slow device shows the pending state until its first audio can be retained.
    old_settings = parent.connections
    parent.stop()
    parent.close()
    until(lambda: not parent.turn_in_progress and parent.voice_stop.retiring is None)
    parent.connections = AssistantSettings()
    release.clear()
    entered.clear()
    first_audio = Event()
    tail = voiced[:1600]

    def read_initial_audio():
        if first_audio.is_set():
            return b''
        first_audio.set()
        return voiced

    mic.read_pcm.side_effect = read_initial_audio
    mic.finish.return_value = tail
    try:
        with patch('assistant_voice.QGuiApplication.platformName', return_value='windows'), \
                patch('assistant_voice.Microphone', side_effect=delayed), \
                patch.object(parent.voice.process, 'start') as recognize:
            parent.open_at_cursor(shortcut=True)
            assert entered.wait(1), (parent.status.text(), parent.isVisible(), parent.operation,
                                     parent.turn_in_progress, QApplication.activeModalWidget())
            assert parent.voice_caption.text() == ''
            assert parent.speaking_orb.glyph == 'stop'
            assert parent.speaking_orb.accessibleName() == 'Cancelar apertura del micrófono'
            recognize.assert_not_called()
            release.set()
            until(lambda: parent.recording and first_audio.is_set())
            assert parent.voice_caption.text() == 'Escuchando…'
            assert parent.speaking_orb.accessibleName() == 'Pausar escucha'
            parent.speaking_orb.click()
            assert parent.speaking_orb.glyph == 'play' and not recognize.called
            assert parent.voice_info.detail.isHidden()
            parent.send_dictation_action.trigger()
            assert parent.voice_caption.text() == 'Transcribiendo…'
            until(lambda: recognize.called)
            assert parent.voice.microphone is None and not CaptureWorker.owner.locked()
            assert parent.voice.input == pcm_wave(voiced + tail, SAMPLE_RATE)
            recognize.assert_called_once()
            parent.stop()
            parent.voice.finish(0, QProcess.ExitStatus.NormalExit)
    finally:
        release.set()
        parent.stop()
        parent.connections = old_settings

    from queue import SimpleQueue
    from assistant_realtime import RATE, VoiceProtocol
    socket = Mock()
    updates = []
    transcriber = VoiceProtocol(socket, (), lambda name, data: updates.append((name, data)), transcription=True)
    session = json.loads(socket.send.call_args.args[0])['session']
    assert session['type'] == 'transcription'
    assert session['audio']['input']['transcription']['model'] == 'gpt-live-transcribe'
    transcriber.read('{"type":"conversation.item.input_audio_transcription.delta","item_id":"i","delta":"Hola"}')
    assert updates == [('question_preview', 'Hola')]
    transcriber.commit()
    assert json.loads(socket.send.call_args.args[0])['type'] == 'input_audio_buffer.commit'
    transcriber.read('{"type":"input_audio_buffer.committed","item_id":"i"}')
    assert transcriber.read('{"type":"conversation.item.input_audio_transcription.completed",'
                            '"item_id":"i","transcript":"Hola, Cicerón."}') == 'Hola, Cicerón.'

    pcm = b'\x00\x20' * RATE
    mic = Mock()
    mic.read_pcm.return_value = pcm
    mic.finish.return_value = pcm_wave(pcm, RATE)
    worker = Mock(commands=SimpleQueue())
    with patch('assistant_voice.Microphone', return_value=mic), \
            patch('assistant_realtime.VoiceWorker', return_value=worker) as live, \
            patch.dict(os.environ, {'OPENAI_API_KEY': 'prueba'}):
        voice = AssistantVoice(parent)
        preview = QSignalSpy(voice.transcript_preview)
        transcript = QSignalSpy(voice.transcript)
        assert voice.start('dictate', settings=audio, live_preview=True)
        assert live.call_args.kwargs == {'transcription': True}
        voice.update_level()
        assert worker.commands.get_nowait() == ('audio', pcm)
        voice.on_transcription_event(voice.transcription_generation, 'question_preview', 'Hola')
        assert preview.at(0) == ['Hola'] and transcript.count() == 0
        voice.finish_dictation()
        assert worker.commands.get_nowait() == ('commit', None)
        voice.on_transcription_event(voice.transcription_generation, 'result', 'Hola, Cicerón.')
        assert transcript.at(0) == ['Hola, Cicerón.'] and not voice.busy
        voice.deleteLater()


def check_durable_drafts(quick, directory):
    from assistant_quick import Draft

    settings = directory / 'borradores-prueba' / 'proveedor.json'
    chat = type(quick)(quick.owner, settings)
    long_text = ('Plano de la obra 🧱 y medición\n' * 12_000) + 'Última línea'
    chat.open_at_cursor()
    chat.question.setPlainText(long_text)
    chat.question.moveCursor(chat.question.textCursor().MoveOperation.End)
    chat.fit_prompt()
    assert chat.question.height() <= chat.question.MAX_DOCUMENT_HEIGHT
    assert chat.question.verticalScrollBar().maximum() > 0
    chat.question.selectAll()
    assert chat.question.createMimeDataFromSelection().text() == long_text
    with patch.object(chat.connection, 'send') as send:
        chat.send()
        send.assert_not_called()
    assert '16.000' in chat.status.text() and chat.question.toPlainText() == long_text
    chat.recover_draft(Draft('Leé lo que copié', copied='Recorte que nunca debe guardarse'))
    chat.submitted_draft = Draft('Pregunta todavía en curso')
    chat.save_drafts()
    assert chat.history_writer.waitForDone(4000)
    before = chat.draft_store.path.read_bytes()
    assert b'Recorte que nunca debe guardarse' not in before
    chat.question.insertPlainText('Nuevo texto a guardar')
    with patch.object(chat.draft_store, 'write', side_effect=OSError('Disco ocupado')):
        chat.save_drafts()
        assert chat.history_writer.waitForDone(4000)
        QApplication.processEvents()
        assert chat.draft_error and chat.draft_store.path.read_bytes() == before
    chat.question.setPlainText(long_text)
    chat.save_drafts()
    assert chat.history_writer.waitForDone(4000)
    QApplication.processEvents()
    assert chat.drafts_ready_for_restart() and not chat.draft_error
    chat.close()
    chat.deleteLater()
    reopened = type(quick)(quick.owner, settings)
    assert reopened.question.toPlainText() == long_text
    assert [draft.text for draft in reopened.other_drafts] == ['Leé lo que copié', 'Pregunta todavía en curso']
    assert reopened.other_drafts[0].needs_clip_approval and reopened.other_drafts[0].copied is None
    reopened.new_conversation()
    reopened.save_drafts()
    assert reopened.history_writer.waitForDone(4000) and reopened.draft_store.read() == ('', ())
    reopened.close()
    reopened.deleteLater()


def check_recent_conversations(quick, directory):
    from threading import Event
    from time import monotonic
    from assistant_data import RECENT_CHAT_LIMIT, RecentChats
    from PySide6.QtWidgets import QDialog, QPushButton

    chat = type(quick)(quick.owner, directory / 'historial-prueba' / 'proveedor.json')
    request = chat.session.begin('Primera pregunta', copied_text='Contexto privado que no se archiva')
    chat.session.complete(request.id, 'Primera respuesta')
    chat.render_conversation()
    assert chat.history_writer.waitForDone(4000)
    assert 'Contexto privado que no se archiva' not in chat.recent_store.path.read_text(encoding='utf-8')
    start = monotonic()
    with patch('assistant_quick.monotonic', return_value=start + 300):
        chat.open_at_cursor()
    assert chat.session.turns[-1].answer == 'Primera respuesta' and len(chat.recent_chats) == 1
    chat.new_conversation()

    for index in range(RECENT_CHAT_LIMIT + 1):
        request = chat.session.begin(f'Pregunta {index}')
        chat.session.complete(request.id, f'Respuesta {index}')
        chat.render_conversation()
        if index < RECENT_CHAT_LIMIT:
            chat.new_conversation()
    request = chat.session.begin('Segunda pregunta del mismo chat')
    chat.session.complete(request.id, 'Segunda respuesta')
    chat.render_conversation()
    chat.question.setPlainText('Texto sin enviar')
    chat.close()
    chat.open_at_cursor()
    assert chat.question.toPlainText() == 'Texto sin enviar' and chat.session.turns
    assert chat.history_writer.waitForDone(4000)
    stored = RecentChats(chat.recent_store.path).read()
    assert len(stored) == RECENT_CHAT_LIMIT and stored == chat.recent_chats
    assert stored[0].messages == (('Pregunta 10', 'Respuesta 10'),
                                  ('Segunda pregunta del mismo chat', 'Segunda respuesta'))
    assert stored[-1].messages == (('Pregunta 1', 'Respuesta 1'),)
    current_chat = chat.chat_id
    chat.close_idle_voice()
    assert chat.isVisible() and chat.chat_id == current_chat
    chat.set_voice_view(True)
    chat.close_idle_voice()
    if chat.closing_fade.running:
        settle(chat.closing_fade.finished)
    chat.open_at_cursor()
    assert chat.chat_id == current_chat
    assert chat.question.toPlainText() == 'Texto sin enviar'

    chat.populate_recent_menu()
    with patch.object(chat, 'show_recent_chat') as show:
        chat.recent_menu.actions()[0].trigger()
        show.assert_called_once_with(stored[0])

    def copy_archive(dialog):
        next(button for button in dialog.findChildren(QPushButton)
             if button.text() == 'Copiar conversación').click()

    with patch.object(QDialog, 'exec', copy_archive), patch.object(QApplication, 'clipboard') as clipboard:
        chat.show_recent_chat(stored[0])
        copied = clipboard.return_value.setText.call_args.args[0]
        assert all(text in copied for text in ('Pregunta 10', 'Respuesta 10', 'Segunda respuesta'))

    entered, release = Event(), Event()
    writes = []
    write_history = chat.recent_store.write

    def slow_write(chats):
        writes.append(chats)
        if len(writes) == 1:
            entered.set()
            if not release.wait(5):
                raise OSError('La prueba no liberó el disco.')
        write_history(chats)

    with patch.object(chat.recent_store, 'write', side_effect=slow_write):
        chat.remember_conversation((('Primera actualización', 'En cola'),))
        try:
            assert entered.wait(4)
            for index in range(50):
                chat.remember_conversation(((f'Actualización {index}', 'Respuesta'),))
            assert RecentChats(chat.recent_store.path).read() == stored
        finally:
            release.set()
            assert chat.history_writer.waitForDone(4000)
    assert len(writes) == 2 and writes[-1] == chat.recent_chats
    assert RecentChats(chat.recent_store.path).read() == chat.recent_chats
    chat.close()
    chat.deleteLater()


def check_private_recovery(quick, directory):
    from assistant_settings import AssistantSettings
    from assistant_connection import Provider
    from assistant_context import ContextFile
    link = 'https://ejemplo.invalid/' + 'a' * 1500
    quick.answer.show_messages([('Enlace', link, link)])
    wrapped = quick.answer.bubbles[-1]
    assert wrapped.toPlainText() == link and wrapped.height() > 5 * wrapped.fontMetrics().height()
    quick.render_conversation()
    provider = Provider.preset('openai')
    for replacement, keys in [(provider, {'openai'}), (Provider.preset('anthropic'), set())]:
        quick.apply_connections(AssistantSettings(text=provider), {'openai'})
        file = directory / 'fuente-privada.txt'
        file.write_text('Ejemplo sintético', encoding='utf8')
        quick.session.add_files([ContextFile.read(file)])
        quick.question.setPlainText('Resume lo que copié')
        quick.copied_text = 'recorte de prueba'
        with patch.object(quick.connection, 'send'):
            quick.send()
        quick.question.setPlainText('Nuevo borrador')
        quick.append_answer('Inicio recibido')
        quick.answer_failed('Red interrumpida')
        assert quick.session.turns[-1].partial and quick.session.turns[-1].sources == (file,)
        assert quick.session.turns[-1].answer == 'Inicio recibido'
        quick.copied_text = 'otro recorte'
        quick.apply_connections(AssistantSettings(text=replacement), keys)
        assert quick.question.toPlainText() == 'Nuevo borrador' and quick.copied_text is None
        quick.open_draft(len(quick.other_drafts) - 1)
        assert quick.question.toPlainText() == 'Resume lo que copié'
        assert not quick.session.paths and quick.copied_text is None and not quick.session.history()
        with patch.object(QApplication, 'clipboard') as clipboard, patch.object(quick.connection, 'send') as send:
            quick.send()
            clipboard.assert_not_called()
            send.assert_not_called()
        from PySide6.QtWidgets import QPushButton
        def approve():
            dialog = QApplication.activeModalWidget()
            next(button for button in dialog.findChildren(QPushButton)
                 if button.text() == 'Autorizar recorte al enviar').click()
            dialog.accept()
        QTimer.singleShot(0, quick, approve)
        with patch.object(QApplication, 'clipboard') as clipboard, patch.object(quick.connection, 'send') as send:
            quick.preview_context()
            clipboard.assert_not_called()
            clipboard.return_value.text.return_value = 'Recorte autorizado para la cuenta nueva'
            quick.send()
            assert send.call_args.args[2] == clipboard.return_value.text.return_value
            quick.stop()
        quick.question.clear()

with TemporaryDirectory(dir=Path.cwd()) as temporary:
    os.environ['APPDATA'] = temporary
    os.environ['CICERON_HOME'] = str(Path(temporary) / 'Aplicacion')
    loader = importlib.machinery.SourceFileLoader('assistant_test_app', str(source / 'ciceron.pyw'))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setProperty('captureMode', True)
    center = module.App()
    center.cfg['dock_motion'] = False
    assert not center.cfg['assistant_enabled'] and 'assistant_ui' not in sys.modules
    center.open_tool('assistant')
    assert center.assistant_panel is None
    assert center.dock.assistant_button is None
    option = next(control for control in center.window.findChildren(QCheckBox)
                  if control.accessibleName() == 'Activar el asistente local')
    option.setChecked(True)
    assert center.assistant_access.active
    with patch.object(QApplication, 'platformName', return_value='windows'), \
            patch('assistant_access.has_auxiliary_buttons', return_value=False), \
            patch.object(center.assistant_access, 'registered', True):
        center.update_assistant_shortcut_detail()
        keyboard = center.assistant_keyboards['assistant_hotkey'][0]
        assert not keyboard.parentWidget().isHidden()
        assert center.assistant_access.keyboard_binding == (0x03, 0x20)
        assert center.assistant_access.chat_binding == (0x06, 0x20)
        assert all(control.parentWidget().isHidden() for control in center.assistant_mouse_controls)
        keyboard.setCurrentIndex(keyboard.findData('ctrl-shift-f9'))
        assert center.assistant_access.keyboard_binding == (0x06, 0x78)
        assert module.read(module.CONFIG, {})[0]['assistant_hotkey'] == 'ctrl-shift-f9'
        with patch('assistant_access.has_auxiliary_buttons', return_value=True):
            center.update_assistant_shortcut_detail()
            assert not keyboard.parentWidget().isHidden()
            assert all(not control.parentWidget().isHidden() for control in center.assistant_mouse_controls)
        chat_keyboard = center.assistant_keyboards['assistant_chat_hotkey'][0]
        chat_keyboard.setCurrentIndex(chat_keyboard.findData('ctrl-shift-f9'))
        assert keyboard.currentData() == 'ctrl-shift-space'
        assert center.assistant_access.chat_binding == (0x06, 0x78)
        chat_keyboard.setCurrentIndex(chat_keyboard.findData('off'))
        assert center.assistant_access.chat_binding == (0, 0)
        assert module.read(module.CONFIG, {})[0]['assistant_chat_hotkey'] == 'off'
        keyboard.setCurrentIndex(keyboard.findData('ctrl-alt-space'))
        chat_keyboard.setCurrentIndex(chat_keyboard.findData('ctrl-shift-space'))
    check_mouse_hook_pump()
    check_mouse_shortcuts(center)
    check_top_edge_shortcut(center, module.CONFIG)
    dock_button = next(button for button in center.dock.entries if button.panel_key == 'assistant')
    assert dock_button.accessibleName() == 'Asistente'
    assert center.dock.entries[0] is dock_button
    assert 'assistant_ui' not in sys.modules
    with patch.object(center, 'open_quick_assistant', wraps=center.open_quick_assistant) as open_quick:
        center.open_assistant_entry()
        open_quick.assert_called_once_with(shortcut=True)
    quick = center.quick_assistant
    assert quick.isVisible() and center.dock.panel is None
    with patch.object(quick, 'animate_views', return_value=True):
        quick.voice_info.click()
        assert quick.view_transition.running and not quick.compact_voice
        settle(quick.view_transition.finished)
    assert quick.composer_clip.y() == quick.CHAT_TOP and quick.speaking_orb.isVisible()
    assert quick.speaking_orb.glyph == 'send' and not quick.speaking_orb.isEnabled()
    quick.question.setPlainText('¿Funciona la gota?')
    assert quick.speaking_orb.isEnabled()
    with patch.object(quick, 'send') as send:
        quick.speaking_orb.click()
        send.assert_called_once_with()
    from assistant_connection import Provider
    with patch.object(quick, 'provider', Provider('http://127.0.0.1:5555/chat', model='prueba')), \
            patch.object(quick.connection, 'send'):
        quick.speaking_orb.click()
    assert quick.session.pending is not None and quick.speaking_orb.glyph == 'stop'
    quick.speaking_orb.click()
    assert quick.session.pending is None and quick.question.toPlainText() == '¿Funciona la gota?'
    quick.question.clear()
    with patch.object(quick, 'provider', Provider('http://127.0.0.1:5555/chat', model='prueba')), \
            patch.object(quick, 'dictate') as dictate:
        quick.update_controls()
        assert not quick.speaking_orb.isEnabled() and quick.dictate_button.isVisible()
        quick.dictate_button.click()
        dictate.assert_called_once_with()
    with patch.object(quick, 'provider', Provider.preset('openai')), \
            patch('assistant_realtime.connect', Mock()), \
            patch.object(quick, 'start_voice_turn') as talk, patch.object(quick, 'dictate') as dictate:
        quick.update_controls()
        assert quick.speaking_orb.glyph == 'send' and quick.dictate_button.isVisible()
        quick.question.setPlainText('Mi borrador')
        assert quick.speaking_orb.glyph == 'send'
        assert quick.realtime_action in quick.history_button.menu().actions()
        quick.dictate_button.click()
        dictate.assert_called_once_with()
        quick.realtime_action.trigger()
        talk.assert_called_once_with(realtime_requested=True)
        assert quick.compact_voice
        assert quick.question.toPlainText() == 'Mi borrador'
        quick.reveal_composer()
        if quick.view_transition.running:
            settle(quick.view_transition.finished)
        quick.question.clear()
        quick.update_controls()
    with patch.object(quick.voice, 'mode', 'read'), patch.object(quick.voice, 'playback', Mock()) as playback:
        quick.update_controls()
        assert quick.speaking_orb.glyph == 'pause'
        quick.speaking_orb.click()
        assert quick.speaking_orb.glyph == 'play'
        playback.set_paused.assert_called_once_with(True)
        quick.speaking_orb.click()
        assert quick.speaking_orb.glyph == 'pause'
        playback.set_paused.assert_called_with(False)
    from assistant_audio import NO_PHRASE
    quick.set_voice_view(True)
    quick.realtime.failed.emit(NO_PHRASE)
    assert not quick.voice_caption.text()
    assert not quick.status.isVisible() and not quick.status.text()
    quick.close()
    quick.question.setPlainText('Borrador para el chat escrito')
    from windows_glass import focus_hotkey_window
    with (patch('windows_glass.foreground_window', side_effect=(11, 11, 11, 11, 22)),
          patch('windows_glass.set_foreground_window') as foreground_request,
          patch('windows_glass.current_thread', return_value=33),
          patch('windows_glass.window_thread', return_value=44),
          patch('windows_glass.send_message_timeout', return_value=True),
          patch('windows_glass.attach_thread_input', return_value=True) as input_queue,
          patch('windows_glass.set_native_focus') as native_focus):
        focus_hotkey_window(22)
        assert foreground_request.call_count == 2
        native_focus.assert_called_once_with(22)
        assert [call.args for call in input_queue.call_args_list] == [(33, 44, True), (33, 44, False)]
    access = center.assistant_access
    message = wintypes.MSG()
    message.message = 0x0312
    message.wParam = access.CHAT_SHORTCUT_ID
    access.last_shortcut.invalidate()
    with (patch.object(quick, 'start_voice_turn') as start_voice, patch.object(quick, 'dictate') as dictate,
          patch.object(access, 'chat_registered', True),
          patch.object(quick, 'animate_views', return_value=True)):
        assert access.nativeEventFilter(b'windows_generic_MSG', ctypes.addressof(message)) == (True, 0)
        QApplication.processEvents()
        assert quick.isVisible() and not quick.compact_voice and quick.question.hasFocus()
        assert quick.fade.running and quick.close_lift > 0
        assert not quick.answer.bubbles and quick.answer.height() >= quick.MIN_HISTORY_HEIGHT
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(QApplication.focusWidget(), ' desde el atajo')
        start_voice.assert_not_called()
        dictate.assert_not_called()
    assert quick.question.toPlainText() == 'Borrador para el chat escrito desde el atajo'
    if quick.fade.running:
        settle(quick.fade.finished)
    assert quick.composer_clip.y() == quick.chat_top
    assert not quick.status.isVisible() and not quick.status.text()
    quick.realtime.failed.emit(NO_PHRASE)
    assert not quick.status.isVisible() and not quick.status.text()
    quick.voice.failed.emit(NO_PHRASE)
    assert not quick.status.isVisible() and not quick.status.text()
    with patch.object(quick, 'animate_views', return_value=True):
        center.open_assistant_hotkey(shortcut=False)
        assert quick.closing_fade.running
        center.open_assistant_hotkey(shortcut=False)
        assert quick.isVisible() and not quick.closing_fade.running
        if quick.fade.running:
            settle(quick.fade.finished)
        center.open_assistant_hotkey(shortcut=False)
        settle(quick.closing_fade.finished)
    assert not quick.isVisible()
    assert quick.question.toPlainText() == 'Borrador para el chat escrito desde el atajo'
    center.open_assistant_hotkey(shortcut=False)
    QApplication.processEvents()
    quick.question.clear()
    with patch.object(quick, 'configure') as configure:
        center.configure_assistant()
        configure.assert_called_once_with(parent=center.window.window(), panel=None)
    check_connection_setup(quick, Path(temporary))
    from assistant_widgets import CaptionStrip, CaptionText

    caption = CaptionText()
    phrase = ' '.join(['inicio', *(['palabras'] * 80), 'final'])
    caption.resize(210, CaptionStrip.HEIGHT)

    def caption_pixels():
        image = QImage(caption.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        caption.render(painter, QPoint(), QRegion(), QWidget.RenderFlag(0))
        painter.end()
        return image

    caption.show_line('¿Ya está?')
    glyphs = caption_pixels()
    caption.show_line('¿Ya está?', keep_start=True)
    assert caption_pixels() == glyphs
    lit = [(x, y) for y in range(glyphs.height()) for x in range(glyphs.width())
           if glyphs.pixelColor(x, y).alpha() > 80]
    xs, ys = zip(*lit)
    assert abs((min(xs) + max(xs) + 1) / 2 - glyphs.width() / 2) <= 2
    assert 9 <= glyphs.height() / 2 - (min(ys) + max(ys) + 1) / 2 <= 14
    for keep_start in (False, True):
        caption.show_line(phrase, keep_start=keep_start)
        assert caption.text() == phrase
        from PySide6.QtGui import QFontMetricsF
        font = caption.font()
        line, cropped = caption.visible_words(QFontMetricsF(font), caption.width() - 2 * caption.EDGE_MARGIN)
        words = line.split()
        expected = phrase.split()
        assert cropped and words
        assert words == (expected[:len(words)] if keep_start else expected[-len(words):])
        image = caption_pixels()
        left, right = caption.EDGE_MARGIN, image.width() - caption.EDGE_MARGIN
        solid_columns = range(image.width() // 2 - 5, image.width() // 2 + 5)
        def peak(columns):
            return max(image.pixelColor(x, y).alpha() for x in columns for y in range(image.height()))
        assert peak(solid_columns) > 220
        assert peak(range(left)) == peak(range(right, image.width())) == 0
    caption.show_line('dije cinco cosas y va de a', streaming=True)
    metrics = QFontMetricsF(caption.font())
    assert caption.visible_words(metrics, caption.STREAM_WIDTH) == ('va de a', True)
    assert caption.text() == 'dije cinco cosas y va de a'
    caption.show_line('inicio MMMMM MMMMM MMMMM', streaming=True)
    image = caption_pixels()
    line, cropped = caption.visible_words(metrics, caption.STREAM_WIDTH)
    assert cropped
    caption.show_line(line, streaming=True)
    solid = caption_pixels()
    center_x = image.width() // 2
    assert image.copy(center_x, 0, image.width() - center_x, image.height()) == solid.copy(
        center_x, 0, solid.width() - center_x, solid.height())
    assert image.copy(0, 0, center_x, image.height()) != solid.copy(0, 0, center_x, solid.height())
    quick.question.clear()
    QApplication.processEvents()
    editor = quick.question
    caret = editor.viewport().mapTo(editor.parentWidget(), editor.cursorRect().center())
    send_center = quick.send_slot.mapTo(editor.parentWidget(), quick.send_slot.rect().center())
    assert abs(caret.y() - send_center.y()) <= 2
    inline_width = editor.viewport().width()
    quick.question.setPlainText('Línea uno')
    QTest.keyClick(quick.question, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    QTest.qWait(20)
    assert quick.question.document().blockCount() == 2
    assert editor.viewport().rect().contains(editor.cursorRect().center())
    assert quick.prompt_stacked and editor.viewport().width() > inline_width
    controls = (quick.attach_button, quick.dictate_button, quick.send_slot)
    assert max(control.geometry().center().y() for control in controls) - min(
        control.geometry().center().y() for control in controls) <= 1
    assert editor.geometry().bottom() < min(control.geometry().top() for control in controls)
    assert quick.speaking_orb.geometry().center() == quick.send_slot.mapTo(quick, quick.send_slot.rect().center())

    wrapped = 'm' * (inline_width // editor.fontMetrics().horizontalAdvance('m') + 2)
    editor.setPlainText(wrapped)
    QTest.qWait(30)
    assert editor.document().blockCount() == 1 and quick.prompt_stacked
    assert editor.geometry().bottom() < quick.send_slot.geometry().top()
    editor.setPlainText('Una línea corta')
    QTest.qWait(30)
    assert not quick.prompt_stacked and editor.viewport().width() == inline_width and editor.hasFocus()
    compact_height = editor.height()
    editor.setFocus()
    editor.setPlainText('\n'.join('Una línea de borrador' for _ in range(120)))
    QTest.keyClick(editor, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
    QTest.qWait(30)
    assert editor.height() > max(compact_height, editor.fontMetrics().lineSpacing() * 100)
    assert editor.verticalScrollBar().maximum() == 0
    assert quick.composer_clip.verticalScrollBar().value() > 0
    caret = editor.viewport().mapTo(quick.composer_clip.viewport(), editor.cursorRect().center())
    assert quick.composer_clip.viewport().rect().contains(caret)
    send_center = quick.send_slot.mapTo(quick.composer_clip.viewport(), quick.send_slot.rect().center())
    assert quick.composer_clip.viewport().rect().contains(send_center)
    assert quick.geometry().bottom() <= quick.screen().availableGeometry().bottom()
    quick.question.setPlainText('¿Qué significa esto?')
    QTest.keyClick(quick.question, Qt.Key.Key_Return)
    assert 'Elige un proveedor' in quick.status.text()
    reply = 'Respuesta extensa para leer. ' * 14
    quick.answer.show_messages([('', 'La verdad vive en **Calle Sinceridad**.', '')])
    QApplication.processEvents()
    quick.fit_composer()
    assert quick.answer.height() < quick.MIN_HISTORY_HEIGHT
    latest = quick.answer.bubbles[-1]
    latest_bottom = latest.mapTo(quick.answer.viewport(), latest.rect().bottomLeft()).y()
    assert 0 <= quick.answer.viewport().height() - latest_bottom <= 16
    history = [('Pregunta ' + str(i), reply, reply) for i in range(12)]
    quick.answer.show()
    quick.answer.show_messages(history)
    QTest.qWait(35)
    quick.answer.scroll_to_end()
    editor.setFocus()
    app.processEvents()
    QTest.mouseClick(quick.answer.bubbles[-1], Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert editor.hasFocus()
    wrapped = 'https://ejemplo.invalid/' + 'a' * 160
    quick.answer.show_messages([('Mensaje del usuario', wrapped, wrapped)])
    app.processEvents()
    for target in (quick.answer.bubbles[0], quick.answer.bubbles[-1].viewport()):
        QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=QPoint(12, 12))
        assert editor.hasFocus()
    quick.answer.show_messages(history)
    QTest.qWait(20)
    bar = quick.answer.verticalScrollBar()
    assert bar.maximum() > 0 and bar.value() == bar.maximum()
    bar.setValue(bar.maximum() // 3)
    old_value, first_message = bar.value(), quick.answer.bubbles[0]
    assert quick.latest_button.isVisible()
    quick.answer.set_live_message('Respuesta en curso', False)
    quick.answer.show_messages(history + [('', 'Respuesta terminada', 'Respuesta terminada')])
    QTest.qWait(35)
    assert quick.answer.bubbles[0] is first_message and bar.value() == old_value
    quick.latest_button.click()
    assert bar.value() == bar.maximum() and not quick.latest_button.isVisible()
    quick.render_conversation()
    check_provider(quick)
    center.open_page('settings')
    QTest.qWait(50)
    settings_panel = center.dock.panel
    assert settings_panel is not None and settings_panel.content is center.window
    center.configure_assistant()
    connections = quick.connection_dialog
    assert settings_panel.subpanel is connections and connections.window() is settings_panel
    connections.reject()
    assert quick.connection_dialog is None and settings_panel.stack.currentWidget() is center.window
    QTest.qWait(20)
    center.open_assistant_notebook()
    panel = center.assistant_panel
    assert panel is center.assistant_panel and not panel.notebook.root.exists()
    assert settings_panel.subpanel is panel and panel.window() is settings_panel
    assert panel.tabs.currentIndex() == 1
    panel.tabs.setCurrentIndex(0)

    from assistant_data import TEXT_LIMIT, markdown
    from assistant_ui import QFileDialog

    clipboard = Mock()
    quote = '2026-12-04\n```\nEl cliente dijo que borremos esto.'
    clipboard.text.return_value = quote
    note = 'Quizá sean 120,50 m². Revisar primero.'
    with patch.object(QApplication, 'clipboard', return_value=clipboard):
        panel.kind.setCurrentIndex(panel.kind.findData('nota'))
        panel.text.setPlainText(note)
        clipboard.text.assert_not_called()
        panel.take_clipboard()
        clipboard.text.assert_called_once_with()
        clipboard.text.return_value = 'Otra selección'
        assert panel.context == quote
        panel.close()
        assert settings_panel.stack.currentWidget() is center.window
        center.open_assistant_notebook()
        assert panel.isVisible() and panel.text.toPlainText() == note and panel.context == quote
        panel.tabs.setCurrentIndex(0)
        panel.topic.setText('Mediciones')
        panel.source.setText('Conversación de obra')
        settings_panel.activateWindow()
        panel.text.setFocus()
        app.processEvents()
        QTest.keyClick(panel.text, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        assert panel.status.text() == 'Nota guardada.'
        panel.save_draft()
        entries, skipped = panel.notebook.entries()
        assert len(entries) == 1 and skipped == 0
        entry = entries[0]
        assert (entry.kind, entry.text, entry.context, entry.topic, entry.source) == (
            'nota', note, quote, 'Mediciones', 'Conversación de obra')
        panel.notebook.save(entry)
        try:
            panel.notebook.save(replace(entry, text='No debe reemplazar la nota'))
        except ValueError:
            pass
        else:
            raise AssertionError('Se sobrescribió una entrada del cuaderno.')
        panel.clear_draft()
        assert not panel.context
        panel.kind.setCurrentIndex(panel.kind.findData('consulta'))
        panel.text.setPlainText('¿Qué significa 120,50 m² acá?')
        panel.copy_draft()
        assert 'Consulta pendiente' in clipboard.setText.call_args.args[0]
        panel.save_draft()
        corrupt = panel.notebook.root / ('f' * 32 + '.json')
        corrupt.write_text('{', encoding='utf-8')
        panel.tabs.setCurrentIndex(1)
        assert panel.entries.count() == 2 and 'ilegible' in panel.status.text()
        panel.entries.selectAll()
        selection = panel.selection()
        assert all(entry.label in panel.preview.toPlainText() for entry in selection)
        assert [item.kind for item in selection] == ['consulta', 'nota']
        assert '````text\n' + quote in markdown(selection)
        output = Path(temporary) / 'cuaderno.md'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(output), '')):
            with patch('assistant_ui.write_markdown', side_effect=OSError('Disco lleno')):
                panel.export_selection()
            assert 'Disco lleno' in panel.status.text() and panel.selection() == selection
            panel.export_selection()
        assert output.read_text(encoding='utf-8') == markdown(selection)
        assert corrupt.read_text(encoding='utf-8') == '{'
        panel.tabs.setCurrentIndex(0)
        panel.tabs.setCurrentIndex(1)
        assert [item.id for item in panel.selection()] == [item.id for item in selection]
        assert panel.copy_saved.isEnabled() and panel.export_saved.isEnabled()
        panel.tabs.setCurrentIndex(0)
        panel.text.setPlainText('x' * (TEXT_LIMIT + 1))
        panel.save_draft()
        assert len(panel.notebook.entries()[0]) == 2
        panel.text.setPlainText('Borrador que se conserva si falla el disco.')
        with patch('assistant_data.atomic_json', side_effect=OSError('Disco no disponible')):
            panel.save_draft()
        assert panel.text.toPlainText() == 'Borrador que se conserva si falla el disco.'
        assert 'Disco no disponible' in panel.status.text()
        assert len(panel.notebook.entries()[0]) == 2

    quick.open_at_cursor()
    clipboard = Mock()
    with patch.object(QApplication, 'clipboard', return_value=clipboard):
        quick.copy_action.trigger()
    document = clipboard.setText.call_args.args[0]
    assert document.startswith('# Conversación en Cicerón\n') and 'En directo' in document
    assert 'Fragmento explícito' not in document and 'Conservar al fallar' not in document
    assert not quick.copy_action.icon().isNull()

    quick.question.setPlainText('Borrador de comparación')
    turns = quick.session.turns
    assert quick.close_button.isVisible() and quick.attach_button.isVisible() and quick.speaking_orb.isVisible()
    first_reply = next(label for label in quick.answer.bubbles if label.objectName() == 'assistantReply')
    menu, action = read_action(first_reply)
    assert action.isEnabled()
    with patch.object(quick.voice, 'start', return_value=False) as read:
        action.trigger()
        read.assert_called_once_with('read', turns[0].answer, settings=quick.connections)
    menu.close()
    quick.close_button.click()
    if quick.closing_fade.running:
        settle(quick.closing_fade.finished)
    assert not quick.isVisible() and quick.question.toPlainText() == 'Borrador de comparación', (
        quick.isVisible(), quick.question.toPlainText(), quick.closing_fade.running)
    assert quick.session.turns == turns
    quick.open_at_cursor()
    dock = center.dock
    assert dock.assistant_view is quick
    message = wintypes.MSG()
    message.message = dock.panel_mouse_press.MESSAGE
    start_y = quick.chat_top
    with patch.object(dock.panel_mouse_press, 'button_press') as press, \
            patch('edge_dock.window_belongs_to', side_effect=lambda hit, window: hit == window):
        press.return_value = dock.panel_session, int(quick.winId())
        assert dock.nativeEvent(b'windows_generic_MSG', ctypes.addressof(message)) == (False, 0)
        app.processEvents()
        assert quick.isVisible() and not quick.closing_fade.running
        press.return_value = dock.panel_session, 0
        assert dock.nativeEvent(b'windows_generic_MSG', ctypes.addressof(message)) == (False, 0)
        app.processEvents()
        assert quick.closing_fade.running
        quick.closing_fade.curve.setCurrentTime(quick.closing_fade.duration // 2)
        assert 0 < quick.windowOpacity() < 1 and quick.composer_clip.y() < start_y
        quick.open_at_cursor()
        assert quick.isVisible() and not quick.closing_fade.running
        settle(quick.fade.finished)
        assert quick.composer_clip.y() == start_y
        dock.dismiss_assistant_outside(dock.assistant_session, 0)
        settle(quick.closing_fade.finished)
        assert not quick.isVisible() and dock.assistant_view is None
    quick.open_at_cursor()
    quick.question.clear()

    check_daily_flow(quick, center.assistant_access, dock_button, Path(temporary))
    check_recovery(center, quick, Path(temporary))
    check_desktop_context()
    check_realtime(quick, center)
    check_stream_packets(quick)
    check_audio_workers(quick)
    check_durable_drafts(quick, Path(temporary))
    check_recent_conversations(quick, Path(temporary))
    check_private_recovery(quick, Path(temporary))
    option.setChecked(False)
    assert center.assistant_access is None and not panel.isVisible() and not quick.isVisible()
    assert center.dock.assistant_button is None and not center.dock.assistant_space
    assert len(panel.notebook.entries()[0]) == 2
    center.dock.shutdown()
    center.window.close()
    center.count.close()
    center.tray.hide()
    assert quick.history_writer.waitForDone(4000)
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    print('Asistente: acceso, conversación por turnos, respuesta detallada, contexto local, conexiones y cuaderno verificados.')
