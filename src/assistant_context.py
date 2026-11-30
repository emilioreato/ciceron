"""Selected text files and bounded local retrieval for an assistant turn."""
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
QUOTED_TEXT = re.compile(r'```[\s\S]*?```|`[^`]*`|"[^"]*"|“[^”]*”|«[^»]*»')
COPIED_TEXT_REFERENCE = re.compile(
    r"\b(?:"
    r"(?:lo|esto|eso|texto|fragmento|mensaje|contenido|enlace) que "
    r"(?:recien )?(?:copie|acabo de copiar|tengo copiado)"
    r"|lo (?:de mi|del) portapapeles"
    r"|(?:lo|texto|fragmento|contenido) que (?:hay|tengo|esta) en (?:mi |el )?portapapeles"
    r"|(?:lee|mira|usa|revisa|analiza|traduce|traduci|resume|resumi|consulta|mostrame|dime)\s+"
    r"(?:el texto (?:de|del) |el contenido (?:de|del) )?(?:(?:mi|el) )?portapapeles"
    r"|(?:que (?:hay|tengo|dice)|que texto (?:hay|tengo)) en (?:mi |el )?portapapeles"
    r"|(?:what|the text|the link|the content) i (?:just )?copied"
    r"|(?:what(?:'s| is)|the text) (?:on|in) (?:my |the )?clipboard"
    r"|(?:read|use|check|summarize|translate|analyze) (?:my |the )?clipboard"
    r")\b"
)
COPIED_TEXT_EXCLUSION = re.compile(
    r"\b(?:no|sin|don't|do not|never)\s+(?:(?:me|lo)\s+)?"
    r"(?:uses?|usar|leas?|leer|mires?|mirar|consultes?|consultar|revises?|revisar|tomes?|tomar|"
    r"resumas|resumir|traduzcas|traducir|analices|analizar|envies|enviar|toques|tocar|"
    r"read|use|check|summarize|translate|analyze|send|access)\b"
    r"[^.!?\n]{0,80}\b(?:portapapeles|clipboard|copie|copiar|copied)\b"
)


def fold_text(text):
    folded = unicodedata.normalize('NFKD', text.casefold())
    return ''.join(character for character in folded if not unicodedata.combining(character))


def refers_to_copied_text(question):
    plain = fold_text(QUOTED_TEXT.sub(' ', question)).replace('’', "'")
    plain = ' '.join(plain.split())
    return bool(COPIED_TEXT_REFERENCE.search(plain) and not COPIED_TEXT_EXCLUSION.search(plain))


def terms(text):
    return set(re.findall(r'[^\W_]{3,}', fold_text(text))) - STOP_WORDS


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


def context_for(question, clipboard, files):
    if not files:
        return clipboard
    blocks = [f'[Portapapeles]\n{clipboard}'] if clipboard else []
    budget = CONTEXT_LIMIT - sum(len(block) + 2 for block in blocks)
    if budget < 100:
        return clipboard
    query = terms(question)
    ranked = []
    for number, file in enumerate(files, 1):
        name_match = len(query & terms(file.path.stem))
        for index, passage in enumerate(file.passages):
            score = 2 * len(query & passage.words) + name_match
            ranked.append((-score, index, number, file.path.name, passage))
    ranked.sort(key=lambda item: item[:3])
    matches = bool(ranked and ranked[0][0])
    for score, _, number, name, passage in ranked[:8]:
        if matches and not score:
            break
        label = f'[Archivo {number} · {name} · líneas {passage.first}–{passage.last}]'
        if len(label) + len(passage.text) + 3 > budget:
            continue
        blocks.append(f'{label}\n{passage.text}')
        budget -= len(blocks[-1]) + 2
    return '\n\n'.join(blocks)


