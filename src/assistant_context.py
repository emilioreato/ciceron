"""Selected text files and bounded local retrieval for an assistant turn."""
from collections import deque
from dataclasses import dataclass
from pathlib import Path
import re
import unicodedata

CONTEXT_LIMIT = 16_000
FILE_LIMIT = 16
FILE_BYTES = 256_000
SOURCE_SUFFIXES = {'.txt', '.md', '.csv', '.tsv', '.json', '.log', '.rst'}
PASSAGE_SIZE = 1500
STOP_WORDS = set('para sobre como cuando quiero puedes cual cuales esto esta estos estas donde desde '
                 'with about from what when this these that please explain contame dime resumen archivos'.split())
# Authorization is a complete, direct request. Quoted examples, reported
# speech and additional clauses cannot grant access by mentioning a clip.
CLIP_TARGET = (
    r"(?:(?:el |the )?(?:lo|esto|eso|texto|fragmento|mensaje|contenido|enlace) que "
    r"(?:recien )?(?:copie|acabo de copiar|tengo copiado)|(?:lo|el texto) que (?:hay|tengo|esta) en (?:mi |el )?portapapeles|lo (?:de mi|del) portapapeles|"
    r"(?:(?:el texto|el contenido) (?:de |del ))?(?:(?:mi|el) )?portapapeles|"
    r"(?:what|the text|the link|the content) i (?:just )?copied|"
    r"(?:(?:my|the) clipboard|(?:what is|what's|the text) (?:on|in) (?:my|the) clipboard))"
)
DIRECT_CLIP_REQUEST = re.compile(
    r"(?:(?:oye |che |ciceron |por favor |please )*"
    r"(?:(?:(?:puedes|podes|podrias) |(?:can|could) you )?"
    r"(?:lee(?:me|r)?|mira(?:r)?|usa(?:r)?|revisa(?:r)?|analiza(?:r)?|traduc[ei]|traducir|"
    r"resume|resumi(?:me|r)?|explica(?:me|r)?|consulta|mostrame|dime|"
    r"read|use|check|summarize|summarise|translate|analyze|analyse|explain)|que (?:dice|significa)) "
    + CLIP_TARGET + r"|que (?:hay|tengo) en (?:mi|el) portapapeles|"
    r"(?:what is|what's) (?:on|in) (?:my|the) clipboard|what does " + CLIP_TARGET + r" mean|"
    r"(?:cuanto|cual|que|cuando|donde) [\w ]{1,100} segun " + CLIP_TARGET +
    r")(?: por favor| please)?"
)
WHOLE_DOCUMENT = re.compile(r'\b(?:resumi|resume|resumen|sintetiza|sintesis|summary|summarize|overview)\b')


def fold_text(text):
    folded = unicodedata.normalize('NFKD', text.casefold())
    return ''.join(character for character in folded if not unicodedata.combining(character))


def refers_to_copied_text(question):
    if len(question) > CONTEXT_LIMIT:
        return False
    plain = fold_text(question).replace('’', "'").strip().strip('¿?¡!.').strip()
    plain = re.sub(r'^(oye|che|ciceron|por favor|please), +', r'\1 ', plain)
    plain = re.sub(r', (por favor|please)$', r' \1', plain)
    plain = ' '.join(plain.split())
    if re.search(r"\b(?:no|sin|evita|nunca|ni|not|never|avoid|frase|phrase|expresion|ejemplo)\b", plain):
        return False
    return DIRECT_CLIP_REQUEST.fullmatch(plain) is not None



def terms(text):
    return set(re.findall(r'[^\W_]{3,}', fold_text(text))) - STOP_WORDS


def section_order(count):
    """Prefer the start, the end and then the middle of unrepresented sections."""
    order = [0]
    if count > 1:
        order.append(count - 1)
    remaining = deque([(1, count - 2)])
    while remaining:
        first, last = remaining.popleft()
        if first <= last:
            middle = (first + last) // 2
            order.append(middle)
            remaining.extend(((first, middle - 1), (middle + 1, last)))
    return {index: priority for priority, index in enumerate(order)}


@dataclass(frozen=True)
class Passage:
    first: int
    last: int
    text: str
    words: frozenset


@dataclass(frozen=True)
class ContextFile:
    path: Path
    passages: tuple

    @classmethod
    def read(cls, path):
        path = Path(path)
        if path.suffix.lower() not in SOURCE_SUFFIXES or not path.is_file():
            raise ValueError
        with path.open('rb') as stream:
            data = stream.read(FILE_BYTES + 1)
        if len(data) > FILE_BYTES:
            raise ValueError
        encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
        text = data.decode(encoding)
        if not text.strip() or '\x00' in text:
            raise ValueError
        passages = []
        start = line = 1
        offset = 0
        while offset < len(text):
            end = min(len(text), offset + PASSAGE_SIZE)
            if end < len(text):
                split = text.rfind('\n', offset + PASSAGE_SIZE // 2, end)
                if split != -1:
                    end = split + 1
            excerpt = text[offset:end]
            offset = end
            line += excerpt.count('\n')
            if excerpt.strip():
                passages.append(Passage(start, line - excerpt.endswith('\n'), excerpt.strip(), frozenset(terms(excerpt))))
            start = line
        return cls(path, tuple(passages))


def context_for(question, clipboard, files, *, included=None):
    files = tuple(files)
    if not files:
        return clipboard
    blocks = [f'[Portapapeles]\n{clipboard}'] if clipboard else []
    budget = CONTEXT_LIMIT - sum(len(block) + 2 for block in blocks)
    if budget < 100:
        return clipboard
    query = terms(question)
    ranked = []
    overview = bool(WHOLE_DOCUMENT.search(fold_text(question)))
    for number, file in enumerate(files, 1):
        name_match = len(query & terms(file.path.stem))
        for index, passage in enumerate(file.passages):
            score = 2 * len(query & passage.words) + name_match
            label = f'[Archivo {number} · {file.path.name} · líneas {passage.first}–{passage.last}]'
            ranked.append((-score, index, number, f'{label}\n{passage.text}'))
    overview = overview or not any(score for score, _, _, _ in ranked)
    if not overview:
        ranked = [item for item in ranked if item[0]]
    if sum(len(block) + 2 for _, _, _, block in ranked) <= budget:
        if included is not None:
            included.extend(number for _, _, number, _ in ranked)
        return '\n\n'.join([*blocks, *(block for _, _, _, block in ranked)])
    marker = '[Archivos recortados: se muestran los fragmentos seleccionados para esta pregunta.]'
    budget -= len(marker) + 2
    selected = []
    if overview:
        positions = [section_order(len(file.passages)) for file in files]
        ranked.sort(key=lambda item: (positions[item[2] - 1][item[1]], item[2]))
    else:
        ranked.sort()
    for _, index, number, block in ranked:
        size = len(block) + 2
        if size <= budget:
            selected.append((number, index, block))
            if included is not None:
                included.append(number)
            budget -= size
    blocks.extend(block for _, _, block in sorted(selected))
    blocks.append(marker)
    return '\n\n'.join(blocks)


