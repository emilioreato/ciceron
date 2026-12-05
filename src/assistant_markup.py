"""Local Markdown and readable common LaTeX notation for assistant replies."""
from html import escape
from functools import lru_cache
from math import ceil
import re

from PySide6.QtCore import QByteArray
from PySide6.QtGui import QImage, QPainter, QTextDocument
from PySide6.QtSvg import QSvgRenderer


MATH_COMMANDS = (r'alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|vartheta|iota|kappa|lambda|mu|nu|xi|'
                 r'pi|varpi|rho|sigma|varsigma|tau|upsilon|phi|varphi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Xi|'
                 r'Pi|Sigma|Upsilon|Phi|Psi|Omega|infty|sum|prod|int|partial|sqrt|times|cdot|cdots|ldots|dots|div|'
                 r'pm|mp|approx|sim|simeq|equiv|cong|propto|le|leq|ge|geq|ne|neq|to|rightarrow|leftarrow|'
                 r'Rightarrow|Leftarrow|Leftrightarrow|iff|implies|mapsto|in|notin|subset|subseteq|supset|supseteq|'
                 r'cup|cap|setminus|forall|exists|emptyset|varnothing|Re|Im|lim|log|ln|sin|cos|tan|cdot|colon|mid|'
                 r'frac|dfrac|tfrac|operatorname|text|mathrm|mathbf|mathit|mathsf|mathtt|mathbb|mathcal|boldsymbol|'
                 r'overline|underline|hat|widehat|bar|tilde|widetilde|left|right|displaystyle|textstyle|quad|qquad|'
                 r'big|Big|bigg|Bigg|begin|end')
BARE_MATH = rf'(?m:^[ \t]*\\(?:{MATH_COMMANDS})\b[^\n]*$)'
RAW_MATH = (rf'\\(?:{MATH_COMMANDS})\b(?:[ \t]*\{{[^{{}}\n]*\}}){{0,2}}'
            r'[\\A-Za-z0-9ζ-ϖΑ-Ωα-ω{}()[\]^_+\-*/=<>.,|:]*')
SCRIPT_MATH = r'(?<![\w`])[A-Za-zΑ-Ωα-ω][A-Za-zΑ-Ωα-ω0-9]*(?:[_^](?:\{[^{}\n]+\}|[A-Za-z0-9+\-]))+(?![\w])'
STRUCTURE = re.compile(r'(?m)^\s*(?:#{1,6}\s|[-*+]\s|\d+\.\s|>\s|\|)|\*\*|__|\x60|\[[^\n]+\]\(|\\[\[(]|\$|'
                       + BARE_MATH + r'|' + RAW_MATH + r'|' + SCRIPT_MATH)
TOKENS = re.compile(
    r'(?P<code>\x60{3}.*?\x60{3}|\x60[^\x60\n]*\x60)'
    r'|(?P<display_bracket>\\\[(.*?)\\\])'
    r'|(?P<inline_paren>\\\((.*?)\\\))'
    r'|(?P<display_dollar>\$\$(.*?)\$\$)'
    r'|(?P<inline_dollar>(?<!\\)\$(?![\s\d$])([^\n$]+?)\$(?![\d$]))'
    r'|(?P<bare>' + BARE_MATH + r')'
    r'|(?P<raw>' + RAW_MATH + r')'
    r'|(?P<script>' + SCRIPT_MATH + r')', re.S)

SYMBOLS = {
    'alpha': 'α', 'beta': 'β', 'gamma': 'γ', 'delta': 'δ', 'epsilon': 'ε', 'varepsilon': 'ϵ', 'zeta': 'ζ',
    'eta': 'η', 'theta': 'θ', 'vartheta': 'ϑ', 'iota': 'ι', 'kappa': 'κ', 'lambda': 'λ', 'mu': 'μ', 'nu': 'ν',
    'xi': 'ξ', 'pi': 'π', 'varpi': 'ϖ', 'rho': 'ρ', 'sigma': 'σ', 'varsigma': 'ς', 'tau': 'τ', 'upsilon': 'υ',
    'phi': 'φ', 'varphi': 'ϕ', 'chi': 'χ', 'psi': 'ψ', 'omega': 'ω', 'Gamma': 'Γ', 'Delta': 'Δ', 'Theta': 'Θ',
    'Lambda': 'Λ', 'Xi': 'Ξ', 'Pi': 'Π', 'Sigma': 'Σ', 'Upsilon': 'Υ', 'Phi': 'Φ', 'Psi': 'Ψ', 'Omega': 'Ω',
    'infty': '∞', 'sum': '∑', 'prod': '∏', 'int': '∫', 'partial': '∂', 'sqrt': '√',
    'times': '×', 'cdot': '·', 'div': '÷', 'pm': '±', 'mp': '∓', 'approx': '≈', 'sim': '∼', 'simeq': '≃',
    'equiv': '≡', 'cong': '≅', 'propto': '∝', 'cdots': '…', 'ldots': '…', 'dots': '…',
    'le': '≤', 'leq': '≤', 'ge': '≥', 'geq': '≥', 'ne': '≠', 'neq': '≠', 'to': '→', 'rightarrow': '→',
    'leftarrow': '←', 'Rightarrow': '⇒', 'Leftarrow': '⇐', 'Leftrightarrow': '⇔', 'iff': '⟺', 'implies': '⟹',
    'mapsto': '↦', 'in': '∈', 'notin': '∉', 'subset': '⊂', 'subseteq': '⊆', 'supset': '⊃', 'supseteq': '⊇',
    'cup': '∪', 'cap': '∩', 'setminus': '∖', 'forall': '∀', 'exists': '∃', 'emptyset': '∅',
    'varnothing': '∅', 'Re': 'ℜ', 'Im': 'ℑ', 'colon': ':', 'mid': '|',
}
WRAPPERS = {'text', 'mathrm', 'mathbf', 'mathit', 'mathsf', 'mathtt', 'boldsymbol', 'overline', 'underline',
            'mathcal', 'hat', 'widehat', 'bar', 'tilde', 'widetilde'}
BLACKBOARD = {'R': 'ℝ', 'C': 'ℂ', 'N': 'ℕ', 'Z': 'ℤ', 'Q': 'ℚ'}


def _read_argument(source, index):
    """Read one TeX argument, supporting nested braces and single-token forms."""
    while index < len(source) and source[index].isspace():
        index += 1
    if index >= len(source):
        return '', index
    if source[index] != '{':
        if source[index] == '\\':
            command = re.match(r'\\[A-Za-z]+|\\.', source[index:])
            if command:
                return command[0], index + len(command[0])
        return source[index], index + 1

    start = index + 1
    depth = 1
    index = start
    while index < len(source):
        if source[index] == '\\':
            # Escaped braces are content, not group boundaries.
            index += 2
            continue
        if source[index] == '{':
            depth += 1
        elif source[index] == '}':
            depth -= 1
            if depth == 0:
                return source[start:index], index + 1
        index += 1
    return source[start - 1:], len(source)


def _simple_operand(source):
    return bool(re.fullmatch(r'\\?[A-Za-zΑ-Ωα-ω0-9]+|[∞π∑∏∫√ℜℑℝℂℕℤℚ]+', source.strip()))


def _math_sequence(source):
    """Translate common TeX into safe HTML while keeping the chat's font."""
    output = []
    index = 0
    while index < len(source):
        char = source[index]
        if char == '\\':
            command = re.match(r'\\([A-Za-z]+)|\\(.)', source[index:], re.S)
            if not command:
                output.append('\\')
                index += 1
                continue
            name = command[1]
            symbol = command[2]
            index += len(command[0])
            if symbol is not None:
                if symbol == '\\':
                    output.append('; ')
                    continue
                if symbol in {',', ';', ':'}:
                    output.append({',': ' ', ';': ' ', ':': ' '}[symbol])
                    continue
                if symbol == '!':
                    continue
                output.append(escape({'%': '%', '$': '$', '_': '_', '{': '{', '}': '}', '&': '&'}.get(symbol, symbol)))
                continue
            if name in {'left', 'right', 'displaystyle', 'textstyle', 'big', 'Big', 'bigg', 'Bigg'}:
                continue
            if name in {'quad', 'qquad'}:
                output.append('　' if name == 'qquad' else ' ')
                continue
            if name == 'begin' or name == 'end':
                _, index = _read_argument(source, index)
                continue
            if name in {'frac', 'dfrac', 'tfrac'}:
                numerator, after_numerator = _read_argument(source, index)
                denominator, after_denominator = _read_argument(source, after_numerator)
                if after_numerator == index or after_denominator == after_numerator:
                    output.append('frac')
                    continue
                top = _math_sequence(numerator)
                bottom = _math_sequence(denominator)
                if not _simple_operand(numerator):
                    top = '(' + top + ')'
                if not _simple_operand(denominator):
                    bottom = '(' + bottom + ')'
                output.append(top + '/' + bottom)
                index = after_denominator
                continue
            if name == 'sqrt':
                root_index = index
                while root_index < len(source) and source[root_index].isspace():
                    root_index += 1
                degree = ''
                if root_index < len(source) and source[root_index] == '[':
                    close = source.find(']', root_index + 1)
                    if close >= 0:
                        degree = source[root_index + 1:close]
                        root_index = close + 1
                radicand, after_radicand = _read_argument(source, root_index)
                if after_radicand != index:
                    root = _math_sequence(degree) + '√' if degree else '√'
                    output.append(root + '(' + _math_sequence(radicand) + ')')
                    index = after_radicand
                else:
                    output.append('√')
                continue
            if name == 'operatorname':
                if index < len(source) and source[index] == '*':
                    index += 1
                operator, after_operator = _read_argument(source, index)
                if after_operator != index:
                    output.append(_math_sequence(operator))
                    index = after_operator
                else:
                    output.append('operatorname')
                continue
            if name == 'mathbb':
                operand, after_operand = _read_argument(source, index)
                if after_operand != index:
                    plain = operand.strip()
                    output.append(escape(BLACKBOARD.get(plain, plain)))
                    index = after_operand
                else:
                    output.append('mathbb')
                continue
            if name in WRAPPERS:
                operand, after_operand = _read_argument(source, index)
                if after_operand != index:
                    content = _math_sequence(operand)
                    if name in {'overline', 'widehat', 'hat', 'bar', 'tilde', 'widetilde'}:
                        style = 'overline' if name == 'overline' else ''
                        if style:
                            content = '<span style="text-decoration:overline">' + content + '</span>'
                        else:
                            accent = {'widehat': 'ˆ', 'hat': 'ˆ', 'bar': '¯', 'tilde': '˜', 'widetilde': '˜'}[name]
                            content = escape(accent) + content
                    output.append(content)
                    index = after_operand
                continue
            if name in {'lim', 'log', 'ln', 'sin', 'cos', 'tan'}:
                output.append(name)
                continue
            output.append(escape(SYMBOLS.get(name, name)))
            continue

        if char in '^_':
            operand, after_operand = _read_argument(source, index + 1)
            if after_operand == index + 1:
                output.append(char)
                index += 1
                continue
            tag = 'sup' if char == '^' else 'sub'
            output.append(f'<{tag}>' + _math_sequence(operand) + f'</{tag}>')
            index = after_operand
            continue
        if char == '{':
            group, after_group = _read_argument(source, index)
            output.append(_math_sequence(group))
            index = after_group
            continue
        if char == '}' or char == '&':
            index += 1
            continue
        if char == '\n':
            output.append('; ')
        else:
            output.append(escape(char))
        index += 1
    return ''.join(output)


def formula_html(source):
    """Render delimited or raw math as readable text in the message font."""
    if len(source) > 1024 or source.count('{') > 96:
        return escape(source)
    rendered = _math_sequence(source.strip())
    return '<span>' + rendered + '</span>'


@lru_cache(maxsize=128)
def formula_image(source, pixels, display):
    if len(source) > 1024 or source.count('{') > 96:
        return None
    try:
        from ziafont import config as svg_config
        from ziamath import Latex

        # QtSvg renders direct glyph paths, but skips Ziafont's SVG2 symbols.
        original_svg2, svg_config.svg2 = svg_config.svg2, False
        try:
            size_px = max(21, round(pixels * 1.40)) if display else max(15, pixels + 1)
            svg = Latex(source, size=size_px, inline=not display, color='#eef0f4').svg()
        finally:
            svg_config.svg2 = original_svg2
        renderer = QSvgRenderer(QByteArray(svg.encode('utf-8')))
        size = renderer.defaultSize()
        if not renderer.isValid() or size.isEmpty():
            return None
        scale = min(1.0, 380 / size.width(), 240 / size.height())
        width, height = ceil(size.width() * scale), ceil(size.height() * scale)
        image = QImage(width * 2, height * 2, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QPainter(image)
        try:
            renderer.render(painter)
        finally:
            painter.end()
        return image, width, height
    except (ImportError, ValueError, KeyError, TypeError, IndexError, RecursionError, ZeroDivisionError, OSError):
        return None


def reply_html(text, font=None, resources=None):
    formulas = {}
    marker = 'CICERONFORMULA'
    while marker in text:
        marker += 'X'

    def replace(match):
        if match.group('code') is not None:
            return match.group('code')
        raw = match.group('raw') or match.group('script')
        if raw is not None:
            source = raw
        elif match.group('bare') is not None:
            source = match.group('bare').strip()
        elif match.group('display_bracket') is not None:
            source = match.group('display_bracket')[2:-2]
        elif match.group('inline_paren') is not None:
            source = match.group('inline_paren')[2:-2]
        elif match.group('display_dollar') is not None:
            source = match.group('display_dollar')[2:-2]
        else:
            source = match.group('inline_dollar')[1:-1]
        token = f'{marker}{len(formulas)}END'
        display = any(match.group(name) is not None for name in ('display_bracket', 'display_dollar', 'bare'))
        pixels = font.pixelSize() if font is not None else -1
        graphic = (formula_image(source.strip(), pixels if pixels > 0 else 14, display)
                   if resources is not None and len(resources) < 80 else None)
        rendered = formula_html(source) if graphic is None else ''
        if graphic is not None:
            image, width, height = graphic
            url = f'ciceron-math:/{token}'
            resources[url] = image
            rendered = (f'<img src="{url}" width="{width}" height="{height}" '
                        f'alt="{escape(source, quote=True)}" style="vertical-align:middle" />')
        formulas[token] = rendered, display
        return f'\n\n{token}\n\n' if display else token

    markdown = TOKENS.sub(replace, text)
    document = QTextDocument()
    if font is not None:
        document.setDefaultFont(font)
    document.setMarkdown(markdown, QTextDocument.MarkdownFeature.MarkdownDialectGitHub |
                         QTextDocument.MarkdownFeature.MarkdownNoHTML)
    html = document.toHtml()
    html = re.sub(r'<img\b[^>]*>', '', html, flags=re.I).replace('color:#0000ff', 'color:#a7d1ff')
    html = re.sub(r'(margin-(?:top|bottom):)12px', r'\g<1>6px', html)
    for token, (rendered, display) in formulas.items():
        if display:
            html = re.sub(r'<p\b[^>]*>' + token + r'</p>',
                          lambda _: '<p align="center" style="margin-top:8px; margin-bottom:8px">'
                                    + rendered + '</p>', html)
        html = html.replace(token, rendered) if token in html and f'/{token}' not in html else html
    return html
