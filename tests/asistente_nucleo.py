"""Exercise an assistant host without Qt, Windows integration, or a provider."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from assistant_context import ContextFile
from assistant_session import AssistantSession


with TemporaryDirectory() as temporary:
    file = Path(temporary) / 'acta.txt'
    file.write_text('La próxima revisión del proyecto es el viernes.', encoding='utf-8')
    session = AssistantSession()
    session.add_files([ContextFile.read(file)])
    session.set_clipboard('Preguntar por el horario.')
    first = session.begin('Cuándo es la revisión?', detailed=True)
    assert first.detailed and first.messages() == []
    assert 'viernes' in first.context and '[Portapapeles]' in first.context
    session.cancel(first.id)
    assert not session.turns and session.clipboard and session.paths

    retry = session.begin(first.question)
    assert retry.id != first.id and retry.context == first.context
    assert session.complete(first.id, 'Una respuesta atrasada') is None
    session.set_clipboard('Recorte nuevo para otra pregunta.')
    turn = session.complete(retry.id, 'La revisión es el viernes.')
    assert turn.context == first.context and session.clipboard.startswith('Recorte nuevo')
    assert session.complete(retry.id, 'Duplicada') is None

    followup = session.begin('Dónde encuentro el acta?')
    assert followup.messages() == [{'role': 'user', 'content': first.question},
                                   {'role': 'assistant', 'content': turn.answer}]
    assert 'Preguntar por el horario.' not in followup.context
    session.switch_connection()
    assert session.complete(followup.id, 'Respuesta de la conexión anterior') is None
    assert session.turns == (turn,) and not session.paths and not session.clipboard
    another = session.begin('Pregunta que se manda a otra conexión')
    assert another.messages() == [] and not another.context
    session.reset()
    assert not session.turns and session.pending is None

assert not any(module.startswith(('PySide6', 'ciceron', 'assistant_quick', 'app_paths')) for module in sys.modules)
print('Núcleo del asistente: uso sin Qt, contexto, reintento, respuestas tardías y cambio de conexión verificados.')
