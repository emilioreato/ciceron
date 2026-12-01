"""Dictation and cancellable reading with local or remote voices."""
from base64 import b64decode, b64encode
from collections import deque
import os
from pathlib import Path
import re
from unicodedata import normalize

from PySide6.QtCore import QElapsedTimer, QObject, QProcess, QTimer, Signal
from PySide6.QtGui import QGuiApplication

from assistant_audio import (AudioConnection, MIC_BLOCK_BYTES, Microphone, RECORD_SECONDS,
                             SpeechEnd, audio_level, audio_token)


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
try {
    $recognizer.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
    $recognizer.SetInputToDefaultAudioDevice()
    $recognizer.InitialSilenceTimeout = [TimeSpan]::FromSeconds(7)
    $recognizer.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(1200)
    $recognizer.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromMilliseconds(1200)
    Register-ObjectEvent -InputObject $recognizer -EventName RecognizeCompleted -SourceIdentifier DictationDone | Out-Null
    $recognizer.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Single)
    [Console]::WriteLine('READY')
    $previous = 0
    while (!($completion = Get-Event -SourceIdentifier DictationDone -ErrorAction SilentlyContinue)) {
        $level = $recognizer.AudioLevel
        if ($level -ne $previous) {
            [Console]::WriteLine('LEVEL ' + $level)
            $previous = $level
        }
        Start-Sleep -Milliseconds 40
    }
    $result = $completion.SourceEventArgs
    if ($result.Error) { throw $result.Error }
    if ($result.Result) { [Console]::WriteLine('TEXT ' + $result.Result.Text) }
} finally {
    Unregister-Event -SourceIdentifier DictationDone -ErrorAction SilentlyContinue
    $recognizer.Dispose()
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

    def start(self):
        if self.process is not None or QGuiApplication.platformName() != 'windows':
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
        process.deleteLater()

    def stop(self):
        process, self.process = self.process, None
        if process is not None:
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

PLAY_WAVE = """
$ErrorActionPreference = 'Stop'
function Write-Envelope([byte[]]$wave) {
    if ($wave.Length -lt 44) { return }
    $format = $data = 0
    for ($offset = 12; $offset + 8 -le $wave.Length; $offset += 8 + $length + ($length -band 1)) {
        $tag = [Text.Encoding]::ASCII.GetString($wave, $offset, 4)
        $length = [BitConverter]::ToUInt32($wave, $offset + 4)
        if ($length -gt $wave.Length - $offset - 8) { return }
        if ($tag -eq 'fmt ' -and $length -ge 16) { $format = $offset + 8 }
        if ($tag -eq 'data') { $data = $offset + 8; break }
    }
    if (!$format -or !$data -or [BitConverter]::ToUInt16($wave, $format + 14) -ne 16) { return }
    $rate = [BitConverter]::ToUInt32($wave, $format + 4)
    $frame = [BitConverter]::ToUInt16($wave, $format + 12)
    if (!$rate -or $frame -lt 2) { return }
    $hop = [Math]::Max(1, [int]($rate * .04))
    $end = $data + $length
    $levels = [System.Collections.Generic.List[byte]]::new()
    for ($start = $data; $start + 1 -lt $end -and $levels.Count -lt 6750; $start += $hop * $frame) {
        $peak = 0
        $stride = [Math]::Max(1, [int]($hop / 12)) * $frame
        $limit = [Math]::Min($end - 1, $start + $hop * $frame)
        for ($sample = $start; $sample -lt $limit; $sample += $stride) {
            $peak = [Math]::Max($peak, [Math]::Abs([int][BitConverter]::ToInt16($wave, $sample)))
        }
        $levels.Add([byte][Math]::Min(255, [Math]::Sqrt($peak / 32768.0) * 320))
    }
    [Console]::WriteLine('LEVELS ' + [Convert]::ToBase64String($levels.ToArray()))
    [Console]::Out.Flush()
}
function Start-Wave($audio) {
    $audio.Position = 0
    $speaker = [System.Media.SoundPlayer]::new($audio)
    try {
        $speaker.Load()
        Write-Envelope $audio.ToArray()
        $speaker.PlaySync()
    } finally { $speaker.Dispose() }
}
"""

READ_ALOUD = WINDOWS_WAVE + PLAY_WAVE + """
$audio = [System.IO.MemoryStream]::new()
try {
    Write-WindowsWave ([Console]::In.ReadToEnd()) $audio
    Start-Wave $audio
} finally { $audio.Dispose() }
"""

PLAY_AUDIO = PLAY_WAVE + """
$audio = [System.IO.MemoryStream]::new()
try {
    [Console]::OpenStandardInput().CopyTo($audio)
    Start-Wave $audio
} finally { $audio.Dispose() }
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
        self.sections = deque()
        self.read_route = None
        self.read_total = 0
        self.input = b''
        self.mode = None
        self.process_pending = False
        self.levels = b''
        self.meter_clock = QElapsedTimer()
        self.meter = QTimer(self, interval=40)
        self.meter.timeout.connect(self.update_level)

    @property
    def busy(self):
        return self.mode is not None or self.process_pending

    def start(self, mode, text='', *, settings=None, changes=None, end_on_pause=False):
        if self.busy or self.process.state() != QProcess.ProcessState.NotRunning:
            return False
        route = getattr(settings, mode) if settings is not None else None
        remote = route is not None and route.service != 'windows'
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
        if remote:
            self.microphone = Microphone()
            self.capture_route = route, token
            self.capture_speech = SpeechEnd() if end_on_pause else None
            self.capture_clock.start()
            self.capture_deadline.start()
        self.mode = mode
        if remote:
            self.meter.start()
        else:
            self.launch(DICTATION, b'', 25_000)
        return self.mode is not None

    def launch(self, script, data, duration):
        self.stop_meter()
        self.process_pending = True
        self.input = data
        self.output = bytearray()
        self.dictation_text = ''
        self.ready = False
        self.deadline.start(duration)
        start_windows_voice(self.process, script)

    def finish_dictation(self):
        if self.microphone is None:
            return
        self.capture_deadline.stop()
        self.stop_meter()
        microphone, self.microphone = self.microphone, None
        route, token = self.capture_route
        self.capture_route = None
        self.capture_speech = None
        try:
            audio = microphone.finish()
        except (OSError, ValueError) as error:
            self.cloud_error(str(error))
            return
        if len(audio) < 6400:
            self.cloud_error('El dictado fue demasiado corto. Puedes reintentar.')
            return
        try:
            self.connection.start('dictate', route, token, audio)
        except ValueError as error:
            self.cloud_error(str(error))
            return
        self.transcribing.emit()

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
            self.launch(READ_ALOUD, text.encode('utf-8'), 270_000)
            if self.mode == 'read':
                self.reading.emit(part, self.read_total)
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
        self.launch(PLAY_AUDIO, audio, 270_000)
        if self.mode == 'read':
            self.reading.emit(self.read_total - len(self.sections), self.read_total)

    def write_input(self):
        if self.input:
            self.process.write(self.input)
        self.input = b''
        self.process.closeWriteChannel()

    def read_output(self):
        self.output.extend(bytes(self.process.readAllStandardOutput()))
        if self.mode == 'read' and not self.ready and b'\n' in self.output:
            self.ready = True
            first_line = self.output.partition(b'\n')[0].rstrip(b'\r')
            if first_line.startswith(b'LEVELS ') and len(first_line) <= 9010:
                try:
                    self.levels = b64decode(first_line[7:], validate=True)
                except ValueError:
                    return
                self.meter_clock.start()
                self.update_level()
                self.meter.start()
        while self.mode == 'dictate' and b'\n' in self.output:
            line, _, self.output = self.output.partition(b'\n')
            message, _, data = line.strip().partition(b' ')
            if message == b'READY' and not self.ready:
                self.ready = True
                self.listening.emit()
            elif message == b'LEVEL' and data.isdigit() and len(data) <= 3:
                self.level_changed.emit(min(1.0, int(data) / 100))
            elif message == b'TEXT':
                self.dictation_text = data.decode('utf-8', errors='replace').strip()

    def update_level(self):
        if self.microphone is not None:
            try:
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
        index = self.meter_clock.elapsed() // self.meter.interval()
        if 0 <= index < len(self.levels):
            self.level_changed.emit(self.levels[index] / 255)
        else:
            self.stop_meter()

    def check_pause(self):
        data = self.microphone.read_pcm()
        last = False
        for offset in range(0, len(data), MIC_BLOCK_BYTES):
            frame = data[offset:offset + MIC_BLOCK_BYTES]
            level = audio_level(frame)
            self.level_changed.emit(level)
            _, last = self.capture_speech.feed(frame, level)
        if last:
            self.finish_dictation()
            return
        if not self.capture_speech.started and self.capture_clock.elapsed() >= 6000:
            self.cloud_error('Sin frase. Toca el micrófono.')

    def stop_meter(self):
        if self.meter.isActive() or self.levels or self.mode == 'dictate':
            self.meter.stop()
            self.levels = b''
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
        if mode == 'read' and self.sections:
            self.read_next_section()
            return
        self.mode = None
        self.read_route = None
        self.read_total = 0
        if mode == 'dictate':
            if self.dictation_text:
                self.transcript.emit(self.dictation_text)
            else:
                self.failed.emit('Sin frase. Toca el micrófono.')
        else:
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
        self.input = b''
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
        if microphone is not None:
            try:
                microphone.finish(discard=True)
            except (OSError, ValueError):
                self.failed.emit('Windows informó un error al cerrar el micrófono. Revisa el dispositivo.')
