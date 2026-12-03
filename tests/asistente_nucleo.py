"""Exercise an assistant host without Qt, Windows integration, or a provider."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from assistant_context import CONTEXT_LIMIT, ContextFile, context_for, refers_to_copied_text, voice_source_requested
from assistant_session import AssistantSession
from assistant_tools import AssistantTools, VOICE_CONTEXT_LIMIT
from unittest.mock import Mock

for question in ('Resumí lo que copié', '¿Qué significa el texto que acabo de copiar?',
                 'Mirá mi portapapeles', 'Resumime esto que copié', 'Explicame lo del portapapeles',
                 'Translate what I just copied', '¿Qué dice el portapapeles?', 'Che, resumime lo que copié',
                 'Could you summarize my clipboard please?', 'What does what I just copied mean?',
                 '¿Podés resumir el texto que tengo en mi portapapeles?'):
    assert refers_to_copied_text(question), question
for question in ('¿Cómo funciona el portapapeles?', 'Resumí esto', 'No leas lo que copié', 'No me leas lo que copié',
                 'Sin usar el portapapeles, ¿qué significa lo que copié?', 'Explicá la frase «mirá mi portapapeles»',
                 '¿Cómo se dice lee el portapapeles en inglés?', "Don't print what I just copied.",
                 "No quiero que leas lo que copié.", "No quiero que envíes lo que copié.",
                 "Evita leer lo que copié.", "I do not want you to read what I just copied.",
                 "Me dijeron que resumiera lo que copié", "Translate \'read my clipboard\'",
                 "Lee mi portapapeles, aunque mejor no", "How do you say read my clipboard?"):
    assert not refers_to_copied_text(question), question

for phrase, source in (
    ('Mirá esto, está en el portapapeles.', 'clipboard'), ('I copied it.', 'clipboard'),
    ('Leé el último mensaje del portapapeles.', 'clipboard'),
    ('Che, mirá lo que seleccioné con el mouse.', 'selection'), ('Mira este texto.', 'selection'),
    ('Mirá esto que tengo acá seleccionado.', 'selection'),
    ('Resumime el archivo adjunto, por favor.', 'files'),
):
    assert voice_source_requested(phrase) == source, phrase
for phrase in ('Lo tengo guardado.', 'Lo estoy por pegar.', 'No leas lo que seleccioné.', 'La frase «lee mi portapapeles».',
               'Mirá toda mi pantalla.', 'Me dijeron que resumiera el archivo adjunto.'):
    assert voice_source_requested(phrase) is None, phrase

read_clipboard = Mock(return_value='Último texto')
read_selection = Mock(return_value='Fragmento seleccionado')
tools = AssistantTools(read_clipboard)
for name, arguments, phrase in ((tools.clipboard, {}, 'Hola'), (tools.clipboard, {}, 'Mira este texto'),
                                (tools.clipboard, {'historial': True}, 'I copied it'),
                                (tools.selection, {}, 'No leas lo que seleccioné')):
    assert not tools.run(name, arguments, phrase, read_selection=read_selection)[1]
read_clipboard.assert_not_called()
read_selection.assert_not_called()
assert tools.run(tools.selection, {}, 'Mira este texto', read_selection=read_selection)[1] == 'Fragmento seleccionado'
read_clipboard.assert_not_called()
read_clipboard.return_value = 'a' * (VOICE_CONTEXT_LIMIT + 10)
clip = tools.run(tools.clipboard, {}, 'I copied it')[1]
assert len(clip) == VOICE_CONTEXT_LIMIT and 'recortado' in clip
read_clipboard.assert_called_once_with()

with TemporaryDirectory() as temporary:
    file = Path(temporary) / 'acta.txt'
    file.write_text('La próxima revisión del proyecto es el viernes.', encoding='utf-8')
    source = ContextFile.read(file)
    assert 'viernes' in tools.run(tools.files, {}, 'Leé el archivo adjunto', files=(source,))[1]
    assert not tools.run(tools.files, {}, '¿Cuándo es la reunión?', files=(source,))[1]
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
    session.cancel(another.id)
    copied = session.begin('Resumí lo que copié', copied_text='Texto para este turno.')
    assert copied.context == 'Texto para este turno.' and not session.clipboard
    session.cancel(copied.id)
    assert not session.begin('Pregunta independiente').context
    session.reset()
    assert not session.turns and session.pending is None

    text = 'párrafo\n' * 1700
    long_request = session.begin(text)
    assert long_request.question == text.strip()
    session.cancel(long_request.id)
    file.write_text('Primera sección.\n' + 'Texto variado del proyecto.\n' * 950 + '\nÚltimo apartado.',
                    encoding='utf-8')
    excerpts = context_for('Resumí el archivo', '', [ContextFile.read(file)])
    assert 'Primera sección' in excerpts and 'Último apartado' in excerpts
    assert 'Archivos recortados' in excerpts and len(excerpts) <= CONTEXT_LIMIT

assert not any(module.startswith(('PySide6', 'ciceron', 'assistant_quick', 'app_paths')) for module in sys.modules)
print('Núcleo del asistente: uso sin Qt, contexto, reintento, respuestas tardías y cambio de conexión verificados.')
