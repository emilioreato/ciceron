"""Dictation and cancellable reading with local or remote voices."""
from base64 import b64encode
from collections import deque
from io import BytesIO
import os
from pathlib import Path
import re
from unicodedata import normalize
import wave

from PySide6.QtCore import QElapsedTimer, QObject, QProcess, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication

from assistant_audio import (AudioConnection, CaptureWorker, Microphone, RECORD_SECONDS,
                             SAMPLE_RATE, SpeechEnd, audio_level, audio_token, pcm_wave)
from assistant_pcm import PlaybackWorker
import assistant_realtime


READ_SECTION_LIMIT = 3200
SENTENCE_END = re.compile(r'\n+|[.!?…][”»\'\"]?\s+')
STOP_PHRASES = ('frená acá', 'pará acá', 'cicerón pará', 'cicerón frená', 'detén la respuesta')


def voice_words(text):
    plain = normalize('NFKD', text.casefold()).encode('ascii', 'ignore').decode('ascii')
    return ' '.join(re.findall(r'[a-z0-9]+', plain))


def start_windows_voice(process, script):
    command = b64encode(script.encode('utf-16-le')).decode('ascii')
    exe = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    process.start(str(exe), ['-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-EncodedCommand', command])


def reading_sections(text):
    while len(text) > READ_SECTION_LIMIT:
        prefix = text[:READ_SECTION_LIMIT]
        end = max((match.end() for match in SENTENCE_END.finditer(prefix)), default=0)
        if end < READ_SECTION_LIMIT // 2:
            end = max((match.end() for match in re.finditer(r'\s+', prefix)), default=0)
        if end < READ_SECTION_LIMIT // 2:
            end = READ_SECTION_LIMIT
        yield text[:end]
        text = text[end:]
    if text:
        yield text


DICTATION = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$engine = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() |
    Where-Object { $_.Culture.TwoLetterISOLanguageName -eq 'es' } | Select-Object -First 1
if (!$engine) { exit 3 }
$recognizer = [System.Speech.Recognition.SpeechRecognitionEngine]::new($engine.Id)
$audio = [System.IO.MemoryStream]::new()
try {
    [Console]::OpenStandardInput().CopyTo($audio)
    $audio.Position = 0
    $recognizer.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
    $recognizer.SetInputToWaveStream($audio)
    $recognizer.InitialSilenceTimeout = [TimeSpan]::FromSeconds(7)
    $parts = while ($result = $recognizer.Recognize()) { $result.Text }
    if ($parts) { [Console]::WriteLine('TEXT ' + ($parts -join ' ')) }
} finally {
    $recognizer.Dispose()
    $audio.Dispose()
}
"""

STOP_LISTENING = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$recognizerType = [Windows.Media.SpeechRecognition.SpeechRecognizer,Windows.Media.SpeechRecognition,ContentType=WindowsRuntime]
$listType = [Windows.Media.SpeechRecognition.SpeechRecognitionListConstraint,Windows.Media.SpeechRecognition,ContentType=WindowsRuntime]
$compileType = [Windows.Media.SpeechRecognition.SpeechRecognitionCompilationResult,Windows.Media.SpeechRecognition,ContentType=WindowsRuntime]
$resultType = [Windows.Media.SpeechRecognition.SpeechRecognitionResult,Windows.Media.SpeechRecognition,ContentType=WindowsRuntime]
$language = $recognizerType::SupportedGrammarLanguages |
    Where-Object { $_.LanguageTag -like 'es-*' } | Select-Object -First 1
if (!$language) { exit 3 }
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Read-WindowsSpeechResult($operation, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}
$recognizer = $recognizerType::new($language)
try {
    $collectionType = $recognizerType.GetProperty('Constraints').PropertyType.GetInterfaces() |
        Where-Object { $_.Name -eq 'ICollection`1' } | Select-Object -First 1
    $constraint = $listType::new([string[]]@(__PHRASES__))
    $collectionType.GetMethod('Add').Invoke($recognizer.Constraints, @($constraint))
    $compilation = Read-WindowsSpeechResult ($recognizer.CompileConstraintsAsync()) $compileType
    if ($compilation.Status -ne 'Success') { exit 3 }
    $recognizer.Timeouts.InitialSilenceTimeout = [TimeSpan]::FromSeconds(3)
    $recognizer.Timeouts.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(300)
    $recognizer.Timeouts.BabbleTimeout = [TimeSpan]::FromSeconds(1)
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($clock.Elapsed.TotalSeconds -lt 60) {
        $result = Read-WindowsSpeechResult ($recognizer.RecognizeAsync()) $resultType
        if ($result.Status -eq 'Success' -and $result.Confidence -eq 'High') {
            [Console]::WriteLine($result.Text)
        } elseif ($result.Status -notin @('Success', 'TimeoutExceeded', 'PauseLimitExceeded', 'AudioQualityFailure')) {
            break
        }
    }
} finally {
    $recognizer.Dispose()
}
""".replace('__PHRASES__', ', '.join(f"'{phrase}'" for phrase in STOP_PHRASES))


class VoiceStopListener(QObject):
    """Recognize only interruption commands locally during a voice response."""
    recognized = Signal(str)
    commands = {voice_words(phrase) for phrase in STOP_PHRASES}

    def __init__(self, parent):
        super().__init__(parent)
        self.process = None
        self.retiring = None

    def start(self):
        if self.process is not None or self.retiring is not None or QGuiApplication.platformName() != 'windows':
            return
        process = self.process = QProcess(self)
        process.started.connect(lambda: process.kill() if process is not self.process else None)
        process.readyReadStandardOutput.connect(lambda: self.read_commands(process))
        process.finished.connect(lambda: self.release(process))
        process.errorOccurred.connect(
            lambda error: self.release(process) if error == QProcess.ProcessError.FailedToStart else None)
        start_windows_voice(process, STOP_LISTENING)

    def read_commands(self, process):
        while process is self.process and process.canReadLine():
            command = voice_words(bytes(process.readLine()).decode('utf-8', errors='replace'))
            if command in self.commands:
                self.recognized.emit(command)

    def release(self, process):
        if self.process is process:
            self.process = None
        if self.retiring is process:
            self.retiring = None
        process.deleteLater()

    def stop(self):
        process, self.process = self.process, None
        if process is not None:
            self.retiring = process
            process.kill()

WINDOWS_WAVE = """
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
function Write-WindowsWave($text, $output) {
    try {
        Add-Type -AssemblyName System.Runtime.WindowsRuntime
        $type = [Windows.Media.SpeechSynthesis.SpeechSynthesizer,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime]
        $streamType = [Windows.Media.SpeechSynthesis.SpeechSynthesisStream,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime]
        $voice = $type::AllVoices | Where-Object { $_.Language -like 'es-*' } | Select-Object -First 1
        if ($voice) {
            $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
                $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetParameters().Count -eq 1 -and
                $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
            } | Select-Object -First 1
            $synth = $type::new()
            try {
                $synth.Voice = $voice
                $task = $asTask.MakeGenericMethod($streamType).Invoke($null, @($synth.SynthesizeTextToStreamAsync($text)))
                $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($task.GetAwaiter().GetResult())
                try { $stream.CopyTo($output) } finally { $stream.Dispose() }
                return
            } finally { $synth.Dispose() }
        }
    } catch {
        $output.SetLength(0)
        $output.Position = 0
    }
    Add-Type -AssemblyName System.Speech
    $synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    try {
        $voice = $synth.GetInstalledVoices() | Where-Object {
            $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq 'es'
        } | Select-Object -First 1
        if ($voice) { $synth.SelectVoice($voice.VoiceInfo.Name) }
        $synth.SetOutputToWaveStream($output)
        $synth.Speak($text)
    } finally { $synth.Dispose() }
}
"""

RENDER_SPEECH_WAVE = WINDOWS_WAVE + """
$audio = [System.IO.MemoryStream]::new()
try {
    Write-WindowsWave ([Console]::In.ReadToEnd()) $audio
    [Console]::OpenStandardOutput().Write($audio.GetBuffer(), 0, [int]$audio.Length)
} finally { $audio.Dispose() }
"""


class AssistantVoice(QObject):
    listening = Signal()
    transcribing = Signal()
    transcript = Signal(str)
    transcript_preview = Signal(str)
    transcription_event = Signal(int, str, object)
    preparing_reading = Signal(int, int)
    reading = Signal(int, int)
    level_changed = Signal(float)
    spoken = Signal()
    failed = Signal(str)
    ended = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.process = QProcess(self)
        self.process.started.connect(self.write_input)
        self.process.readyReadStandardOutput.connect(self.read_output)
        self.process.finished.connect(self.finish)
        self.process.errorOccurred.connect(self.process_error)
        self.deadline = QTimer(self, singleShot=True)
        self.deadline.timeout.connect(self.timeout)
        self.capture_deadline = QTimer(self, interval=RECORD_SECONDS * 1000, singleShot=True)
        self.capture_deadline.timeout.connect(self.finish_dictation)
        self.connection = AudioConnection(self)
        self.connection.transcript.connect(self.cloud_transcript)
        self.connection.audio.connect(self.play)
        self.connection.failed.connect(self.cloud_error)
        self.microphone = None
        self.capture_route = None
        self.capture_speech = None
        self.capture_clock = QElapsedTimer()
        self.capture_paused = False
        self.capture_remaining = RECORD_SECONDS * 1000
        self.capture_rate = SAMPLE_RATE
        self.live_transcriber = None
        self.transcription_generation = 0
        self.transcription_audio = None
        self.transcription_event.connect(self.on_transcription_event, Qt.ConnectionType.QueuedConnection)
        self.sections = deque()
        self.read_route = None
        self.read_total = 0
        self.input = b''
        self.output = bytearray()
        self.mode = None
        self.process_pending = False
        self.playback = None
        self.meter = QTimer(self, interval=40)
        self.meter.timeout.connect(self.update_level)

    @property
    def busy(self):
        return self.mode is not None or self.process_pending

    def start(self, mode, text='', *, settings=None, changes=None, end_on_pause=False, live_preview=False):
        if self.busy or self.process.state() != QProcess.ProcessState.NotRunning:
            return False
        route = getattr(settings, mode) if settings is not None else None
        remote = route is not None and route.service != 'windows'
        if CaptureWorker.owner.locked():
            raise ValueError('El dispositivo de audio sigue ocupado. Vuelve a probar en un momento.')
        if remote:
            route.target(mode)
            token = audio_token(settings, route, changes)
        if mode == 'read':
            self.sections = deque(reading_sections(text))
            if not self.sections:
                return False
            self.read_route = (route, token) if remote else None
            self.read_total = len(self.sections)
            self.mode = mode
            self.read_next_section()
            return self.mode is not None
        live = (live_preview and remote and route.service == 'openai' and route.model in ('', 'gpt-transcribe')
                and assistant_realtime.connect is not None)
        self.capture_rate = assistant_realtime.RATE if live else SAMPLE_RATE
        rate = self.capture_rate
        self.microphone = (CaptureWorker(lambda: Microphone(rate)) if QGuiApplication.platformName() == 'windows'
                           else Microphone(rate))
        self.capture_data = bytearray()
        self.capture_route = (route, token) if remote else None
        self.capture_speech = SpeechEnd() if end_on_pause or not remote else None
        self.capture_paused = False
        self.capture_remaining = RECORD_SECONDS * 1000
        if live:
            self.transcription_generation += 1
            generation = self.transcription_generation
            try:
                self.live_transcriber = assistant_realtime.VoiceWorker(
                    token, (), lambda event, data: self.transcription_event.emit(generation, event, data),
                    transcription=True)
            except RuntimeError:
                pass  # The configured file transcription is still available.
        if isinstance(self.microphone, CaptureWorker):
            self.capture_clock.invalidate()
        else:
            self.capture_clock.start()
            self.capture_deadline.start(self.capture_remaining)
        self.mode = mode
        self.meter.start()
        return True

    def launch(self, script, data, duration):
        self.stop_meter()
        self.process_pending = True
        self.input = data
        self.output = bytearray()
        self.dictation_text = ''
        self.deadline.start(duration)
        start_windows_voice(self.process, script)

    def finish_dictation(self):
        if self.microphone is None:
            return
        self.capture_deadline.stop()
        if isinstance(self.microphone, CaptureWorker):
            if not self.microphone.stopping.is_set():
                self.microphone.finish()
            return
        self.stop_meter()
        microphone, self.microphone = self.microphone, None
        try:
            audio = microphone.finish()
        except (OSError, ValueError) as error:
            self.cloud_error(str(error))
            return
        if self.live_transcriber is not None:
            tail = audio[44 + len(self.capture_data):]
            if tail:
                self.live_transcriber.commands.put(('audio', tail))
        self.submit_dictation(audio)

    def set_capture_paused(self, paused):
        self.microphone.set_paused(paused)
        self.capture_paused = paused
        if paused:
            if self.capture_deadline.isActive():
                self.capture_remaining = self.capture_deadline.remainingTime()
            self.capture_deadline.stop()
            self.level_changed.emit(0)
        else:
            if self.capture_speech is not None:
                self.capture_speech.quiet = 0
            if self.capture_clock.isValid():
                self.capture_clock.restart()
                self.capture_deadline.start(self.capture_remaining)

    def set_playback_paused(self, paused):
        self.playback.set_paused(paused)
        if paused:
            self.level_changed.emit(0)

    def submit_dictation(self, audio):
        self.capture_speech = None
        if len(audio) < 44 + self.capture_rate * 2 // 5:
            self.cloud_error('El dictado fue demasiado corto. Puedes reintentar.')
            return
        # Our native recorder writes mono PCM16 with a 44-byte WAV header.
        pcm = memoryview(audio)[44:]
        block_bytes = self.capture_rate * 2 * 80 // 1000
        if not any(audio_level(pcm[i:i + block_bytes]) >= .09 for i in range(0, len(pcm), block_bytes)):
            self.cloud_error('No se oyó voz. Comprueba el micrófono y vuelve a dictar.')
            return
        if self.live_transcriber is not None:
            self.transcription_audio = audio
            self.live_transcriber.commands.put(('commit', None))
            self.transcribing.emit()
            return
        self.transcribe_file(audio)

    def transcribe_file(self, audio):
        capture_route, self.capture_route = self.capture_route, None
        if capture_route is None:
            self.launch(DICTATION, audio, 25_000)
            if self.mode == 'dictate':
                self.transcribing.emit()
            return
        route, token = capture_route
        try:
            self.connection.start('dictate', route, token, audio)
        except ValueError as error:
            self.cloud_error(str(error))
            return
        self.transcribing.emit()

    def on_transcription_event(self, generation, event, data):
        if generation != self.transcription_generation or self.live_transcriber is None:
            return
        if event == 'question_preview':
            self.transcript_preview.emit(data)
        elif event in ('error', 'result'):
            audio, self.transcription_audio = self.transcription_audio, None
            self.close_transcriber()
            if event == 'result':
                self.capture_route = None
                self.cloud_transcript(data)
            elif audio is not None:
                self.transcribe_file(audio)

    def close_transcriber(self):
        worker, self.live_transcriber = self.live_transcriber, None
        if worker is not None:
            worker.cancelled.set()

    def cloud_transcript(self, text):
        if self.mode != 'dictate' or self.microphone is not None:
            return
        self.mode = None
        self.transcript.emit(text)
        self.ended.emit()

    def cloud_error(self, message):
        self.stop()
        self.failed.emit(message)
        self.ended.emit()

    def read_next_section(self):
        text = self.sections.popleft()
        part = self.read_total - len(self.sections)
        if self.read_route is None:
            self.launch(RENDER_SPEECH_WAVE, text.encode('utf-8'), 25_000)
            if self.mode == 'read':
                self.preparing_reading.emit(part, self.read_total)
            return
        route, token = self.read_route
        try:
            self.connection.start('read', route, token, text)
        except (OSError, ValueError) as error:
            self.cloud_error(str(error))
            return
        self.preparing_reading.emit(part, self.read_total)

    def play(self, audio):
        if self.mode != 'read':
            return
        try:
            with wave.open(BytesIO(audio), 'rb') as wav:
                rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
                part_frames = max(1, rate // 12)
                self.playback = PlaybackWorker(rate, channels, width)
                while data := wav.readframes(part_frames):
                    self.playback.write(data, None if width == 2 else 0.0)
        except (EOFError, OSError, ValueError, RuntimeError, wave.Error) as error:
            self.cloud_error(f'No se pudo reproducir el audio. {error}')
            return
        self.meter.start()
        self.reading.emit(self.read_total - len(self.sections), self.read_total)

    def write_input(self):
        if self.input:
            self.process.write(self.input)
        self.input = b''
        self.process.closeWriteChannel()

    def read_output(self):
        self.output.extend(bytes(self.process.readAllStandardOutput()))
        while self.mode == 'dictate' and b'\n' in self.output:
            line, _, self.output = self.output.partition(b'\n')
            message, _, data = line.strip().partition(b' ')
            if message == b'TEXT':
                self.dictation_text = data.decode('utf-8', errors='replace').strip()

    def update_level(self):
        if self.microphone is not None:
            try:
                if isinstance(self.microphone, CaptureWorker):
                    mic = self.microphone
                    mic.poll()
                    if not mic.ready.is_set():
                        return
                    if not self.capture_clock.isValid():
                        self.capture_clock.start()
                        if not self.capture_paused:
                            self.capture_deadline.start(self.capture_remaining)
                        self.listening.emit()
                    data = mic.drain()
                    self.collect_dictation(data)
                    if mic.stopping.is_set():
                        if mic.result.done():
                            self.collect_dictation(mic.result.result())
                            self.microphone = None
                            self.stop_meter()
                            self.capture_deadline.stop()
                            audio = pcm_wave(self.capture_data, self.capture_rate)
                            self.capture_data.clear()
                            self.submit_dictation(audio)
                        return
                    if self.capture_speech is not None and not self.capture_paused:
                        self.check_pause(data)
                    elif data and not self.capture_paused:
                        self.level_changed.emit(audio_level(data))
                    return
                if self.capture_paused:
                    return
                if self.live_transcriber is not None:
                    data = self.microphone.read_pcm()
                    self.collect_dictation(data)
                    if self.capture_speech is not None:
                        self.check_pause(data)
                    elif data:
                        self.level_changed.emit(audio_level(data))
                    return
                if self.capture_speech is not None:
                    self.check_pause()
                    return
                level = self.microphone.level()
            except (OSError, ValueError) as error:
                self.cloud_error(str(error))
                return
            if level is not None:
                self.level_changed.emit(level)
            return
        if self.playback is not None:
            try:
                self.level_changed.emit(self.playback.advance())
                if self.playback.paused.is_set():
                    return
                if not self.playback.buffers:
                    self.playback.close()
                    if self.playback.closed.is_set():
                        self.playback = None
                        self.finish_reading_section()
            except (OSError, ValueError, RuntimeError) as error:
                self.cloud_error(str(error))

    def collect_dictation(self, data):
        if data:
            self.capture_data.extend(data)
            if self.live_transcriber is not None:
                self.live_transcriber.commands.put(('audio', data))

    def check_pause(self, data=None):
        if data is None:
            data = self.microphone.read_pcm()
        last = False
        block_bytes = self.capture_rate * 2 * 80 // 1000
        for offset in range(0, len(data), block_bytes):
            frame = data[offset:offset + block_bytes]
            level = audio_level(frame)
            self.level_changed.emit(level)
            _, last = self.capture_speech.feed(frame, level)
        if last:
            self.finish_dictation()
            return
        if not self.capture_speech.started and self.capture_clock.elapsed() >= 6000:
            self.cloud_error('No se detectó una frase. Toca la gota para volver a hablar.')

    def stop_meter(self):
        if self.meter.isActive() or self.mode == 'dictate':
            self.meter.stop()
            self.level_changed.emit(0.0)

    def finish(self, code, status):
        self.read_output()
        self.stop_meter()
        mode = self.mode
        self.deadline.stop()
        self.process_pending = False
        if mode is None:
            self.ended.emit()
            return
        if code == 3:
            self.cloud_error('Windows necesita un motor de voz de escritorio en español para esta acción.')
            return
        if code or status != QProcess.ExitStatus.NormalExit:
            self.cloud_error('No se pudo usar el audio de Windows.')
            return
        if mode == 'read':
            audio, self.output = self.output, bytearray()
            self.play(audio)
            return
        self.mode = None
        self.read_route = None
        self.read_total = 0
        if self.dictation_text:
            self.transcript.emit(self.dictation_text)
        else:
            self.failed.emit('Windows no reconoció la frase. Toca la gota para volver a hablar.')
        self.ended.emit()

    def finish_reading_section(self):
        self.stop_meter()
        if self.sections:
            self.read_next_section()
            return
        self.mode = self.read_route = None
        self.read_total = 0
        self.spoken.emit()
        self.ended.emit()

    def process_error(self, error):
        self.input = b''
        if error == QProcess.ProcessError.FailedToStart:
            self.process_pending = False
            if self.mode is not None:
                self.cloud_error('No se pudo iniciar la voz de Windows.')
            else:
                self.ended.emit()

    def timeout(self):
        self.cloud_error('Se agotó el tiempo de la operación de voz.')

    def stop(self):
        self.stop_meter()
        self.close_transcriber()
        self.transcription_audio = None
        self.capture_paused = False
        playback, self.playback = self.playback, None
        if playback is not None:
            playback.close()
        self.mode = None
        self.deadline.stop()
        self.capture_deadline.stop()
        self.connection.cancel()
        self.sections.clear()
        self.read_route = None
        self.read_total = 0
        microphone, self.microphone = self.microphone, None
        self.capture_route = None
        self.capture_speech = None
        self.capture_data = bytearray()
        self.input = b''
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
        if microphone is not None:
            try:
                microphone.finish(discard=True)
            except (OSError, ValueError):
                self.failed.emit('Windows informó un error al cerrar el micrófono. Revisa el dispositivo.')
