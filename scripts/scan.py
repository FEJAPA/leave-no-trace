#!/usr/bin/env python3
"""Find (and optionally remove) AI watermarks in files: attribution lines and hidden Unicode.

Usage:
  python scan.py <path> [<path> ...]            report only (default)
  python scan.py <path> --fix                   remove attribution and hidden characters
  python scan.py <path> --fix --strings         also clean hidden characters inside string literals of code and JSON
  python scan.py <path> --fix --typography      also normalise smart quotes/dashes in code files
  python scan.py --text "some text"             scan a string (commit message, PR body)
  python scan.py --git origin/main..HEAD        report on the commits of a range (or --git 20: the last 20)
  python scan.py --stdin [--fix]                scan stdin; with --fix prints the cleaned text

--fix only touches what is certain: a line or comment that is nothing but an attribution, and characters with no use where
they stand. Anything else is reported as [review] and left alone. Word, PowerPoint and Excel files are read, never changed.
Exit code: 0 = clean, 1 = findings, 2 = error.
"""
import argparse
import bisect
import html
import os
import re
import subprocess
import sys
import unicodedata
import zipfile

SKIP_DIRS = {'.git', 'node_modules', '.venv', 'venv', '__pycache__', 'dist', 'build', '.next', '.cache', 'target', '.idea', '.vscode'}
PROSE_EXT = {'.md', '.mdx', '.txt', '.rst', '.adoc', '.tex', '.html', '.htm', '.csv'}
CODE_EXT = {
    '.css', '.scss', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.json', '.yml', '.yaml', '.toml', '.ini', '.cfg', '.py',
    '.rb', '.go', '.rs', '.java', '.kt', '.c', '.h', '.cpp', '.hpp', '.cs', '.php', '.swift', '.sh', '.ps1', '.bat', '.sql',
    '.vue', '.svelte', '.xml', '.svg', '.gitignore', '.dockerfile', '.v', '.sv', '.vhd', '.vhdl', '.m', '.r', '.lua',
}
TEXT_EXT = PROSE_EXT | CODE_EXT
CODE_NAMES = {'dockerfile', 'makefile', '.gitignore', '.env.example'}
PROSE_NAMES = {'license', 'readme', 'commit_editmsg'}
OFFICE_EXT = {'.docx', '.pptx', '.xlsx'}
UNREAD_EXT = {'.pdf', '.doc', '.ppt', '.xls', '.odt', '.rtf', '.pages'}

# ---------- attribution ----------
# Names that are also ordinary words need their capital letter: "created with cursor" is about databases.
MODEL = r'(?:\s+code)?(?:[\s-]+(?:opus|sonnet|haiku|fable|instant))?(?:[\s-]+v?\d[\w.]*)?(?:[\s-]+(?:opus|sonnet|haiku|fable))?(?:\s*\([^()]*\))?'
NAME = (r'(?:(?:anthropic(?:\'s)?\s+)?claude' + MODEL + r'|(?:openai(?:\'s)?\s+)?(?:chatgpt|(?-i:Codex)|gpt-?\d[\w.]*)(?:[\s-]+[\d.]+\w*)?'
        r'|(?:github\s+)?copilot|(?:google\s+)?(?-i:Gemini)(?:\s+[\w.]+){0,2}|(?-i:Cursor)(?:\s+ai|\s+agent)?|(?-i:Devin)(?:\s+ai)?|(?-i:Amp)|(?-i:Jules)|aider|opencode|codeium|windsurf(?:\s+cascade)?|openai|anthropic'
        r'|(?-i:Cline|Kiro|Junie|Kimi|Grok|Mistral|Qwen|Perplexity|Antigravity)(?:[\s-]+(?:code|coder|cli|agent|ai|chat))?(?:[\s-]?v?\d[\w.]*)?(?:[\s-]+(?:code|coder))?|(?-i:Roo\s+Code|Factory\s+Droid|Replit\s+Agent|Bolt\.new)|deepseek(?:[\s-]+(?:chat|coder|[vr]\d[\w.]*))?)')
# Tools named after an ordinary word or another product (Warp is also a web framework): reported, never removed by name.
WORDY = r'(?-i:Crush|Goose|Warp|Lovable|Bolt|Replit|v0(?:\.(?:dev|app))?)'
AI_EN = r'(?:' + NAME + r'|(?:an?\s+)?(?:ai|artificial intelligence)(?:\s+(?:assistant|model|tool|agent)s?)?)'
AI_PT = r'(?:(?:[oa]\s+)?' + NAME + r'|(?:uma?\s+|a\s+)?(?:ia|intelig\u00eancia artificial)|(?:um\s+)?(?:assistente|modelo|ferramenta)\s+de\s+ia)'
THING_EN = r'(?:(?:this|the)\s+(?:file|code|text|document|page|script|content|commit|pr|pull request)\s+(?:was|is|has been)\s+)?'
THING_PT = r'(?:(?:(?:est[ea]|ess[ea]|[oa])\s+)?(?:arquivo|c\u00f3digo|texto|documento|p\u00e1gina|script|conte\u00fado|commit|relat\u00f3rio|trabalho)\s+(?:[^\W\d_]+\s+)?)?(?:foi\s+)?'
HELP_EN = r'(?:(?:the\s+)?(?:help|aid|assistance|support)\s+of\s+)?'
HELP_PT = r'(?:(?:[oa]\s+)?(?:ajuda|aux[i\u00ed]lio|apoio|assist[e\u00ea]ncia)\s+d[aeo]\s+)?'
TAIL = r'(?:\s*[-\u2013\u2014|:,]?\s*\(?https?://\S+)?'
# Addresses the tools themselves sign with. A person who works at one of these companies has another address and is kept.
BOT_MAIL = (r'(?:noreply@(?:anthropic\.com|openai\.com|opencode\.ai)|cursoragent@cursor\.com|(?:aider|noreply)@aider\.chat|amp@ampcode\.com|copilot@github\.com|qwen-coder@alibabacloud\.com|crush@charm\.land|junie@(?:jetbrains\.com|air\.dev)|noreply@(?:x\.ai|cline\.bot|kiro\.dev|moonshot\.(?:cn|ai))|kiro@amazon\.com|goose@(?:block\.xyz|aaif\.dev)|cascade@windsurf\.ai'
            r'|(?:\d+\+)?(?:copilot|(?:copilot-swe-agent|gemini-code-assist|google-labs-jules|devin-ai-integration|claude|cursor|chatgpt-codex-connector|factory-droid|cline-cloud|windsurf-bot)\[bot\]|kiro-agent|windsurf-agent)@users\.noreply\.github\.com)')
WHOLE = [(re.compile(r'(?:' + p + r')' + TAIL, re.I), n) for p, n in [
    (THING_EN + r'(?:(?:automatically|auto|fully|partially)[\s-]+)?(?:generated|written|created|authored|drafted|produced|made|built)\s+(?:with|by|using)\s+' + HELP_EN
     + AI_EN + r'(?:\s+(?:and|&|via|in)\s+' + AI_EN + r')?', 'generated-with footer'),
    (r'ai[\s-]generated(?:\s+(?:code|content|file|text|by\s+' + AI_EN + r'))?', 'AI comment'),
    (THING_PT + r'(?:gerad|escrit|criad|feit|produzid|redigid|elaborad|desenvolvid)[oa]s?\s+(?:automaticamente\s+)?(?:com|por|pel[oa]|usando|via)\s+' + HELP_PT
     + AI_PT + r'(?:\s+e\s+' + AI_PT + r')?', 'generated-with footer (pt)'),
    (r'co-?autor(?:ia|a)?\s*:\s*' + AI_PT + r'(?:\s*<' + BOT_MAIL + r'>)?', 'co-author note (pt)'),
    (r'(?:co-authored|assisted|generated)-by:\s*' + NAME + r'(?::[\w.\-]+)?', 'co-author trailer'),
    (r'(?:co-authored|assisted|generated|signed-off)-by:[^<>]*<' + BOT_MAIL + r'>', 'co-author trailer'),
    (r'(?:claude-session|claude-session-id|amp-thread-id):\s*\S+', 'session trailer'),
    (r'link to devin (?:run|session):\s*https?://app\.devin\.ai/sessions/\S+', 'session trailer'),
    (r'(?:(?:claude(?:\s+code)?(?:[\s-]+session)?|session)\s*:?\s*)?<?https?://(?:www\.)?claude\.(?:ai|com)/(?:code|share)/[\w-]+\S*', 'Claude Code link'),
]]
# The same subject anywhere in a line: worth a look, never removed.
MENTION = re.compile(r'\b(?:generated|written|created|authored|drafted|produced)\s+(?:with|by|using)\s+' + HELP_EN + AI_EN + r'\b'
                     r'|\b(?:is|was|are|were|been|fully|this)\s+ai-generated\b|\b(?:gerad|escrit|criad|redigid|produzid)[oa]s?\s+(?:automaticamente\s+)?(?:com|por|pel[oa]|usando|via)\s+' + HELP_PT + AI_PT + r'\b'
                     r'|\b(?:co-authored-by|assisted-by|generated-by|co-?autor(?:ia|a)?)\s*:.*\b(?:claude|anthropic|chatgpt|openai|copilot|aider|opencode|(?-i:Gemini)|(?-i:Cursor)|(?-i:Devin)|(?-i:Jules))\b'
                     r'|\bco-authored-by\s*:\s*(?:' + NAME + '|' + WORDY + r')(?![\w-])|\b(?:generated|made|built|written|created|gerad[oa]|feit[oa]|criad[oa])\s+(?:with|by|com|por|pel[oa])\s+(?:o\s+)?' + WORDY + r'(?![\w-])'
                     r'|https?://(?:www\.)?claude\.(?:ai|com)/(?:code|claude-code)'
                     r'|https?://(?:chatgpt\.com/(?:share|codex)|chat\.openai\.com/share|g\.co/gemini/share|gemini\.google\.com/share|app\.devin\.ai/sessions|jules\.google\.com/(?:task|session)|cursor\.com/(?:background-agent|agents))', re.I)
# Assistant voice leaking into the deliverable: always for a person or agent to decide.
REVIEW_RE = [(re.compile(p, re.I), n) for p, n in [
    (r':contentReference\[oaicite:\d+\]|\u3010\d+(?::\d+)?\u2020[^\u3011\n]*\u3011|\ue200\w+\ue202|\b(?:cite|navlist|filecite)?turn\d+(?:search|view|news|image|file|fetch)\d+\b|\[cite_start\]|\[cite:\s*\d[\d,\s]*\]', 'citation mark left by a chat'),
    (r'[?&]utm_source=(?:chatgpt\.com|openai|perplexity|copilot\.com|claude\.ai)|\bsandbox:/mnt/data/', 'link copied from a chat'),
    (r'\bas an ai( language model| assistant)?\b|\bcomo (uma? )?(ia|intelig\u00eancia artificial|modelo de linguagem)\b,?\s+(eu|n\u00e3o)\b', 'assistant voice'),
    (r"\b(i hope this helps|i can't browse|i don't have access)\b|\b(espero (ter ajudado|que (isso )?ajude))\b", 'assistant voice'),
    (r"\b(certainly|sure|of course|absolutely)!\s+(here('s| is|\s+are)|i('ll| can))\b|\b(claro|com certeza|certo|perfeito)!\s+(aqui est(\u00e1|\u00e3o)|segue|vou)\b", 'chat preamble'),
    (r"\bhere('s| is) (the|an?) (updated|revised|improved|complete) (version|code|file)\b|\b(aqui est\u00e1|segue) (a|o|abaixo a|abaixo o) (vers\u00e3o|c\u00f3digo|arquivo|texto) (atualizad|revisad|corrigid|melhorad|complet)[oa]\b", 'chat preamble'),
    (r'\blet me know if you (need|want|would like)\b|\bfeel free to (ask|reach out)\b|\b(me avise|me diga|avise-me) se (precisar|quiser|voc\u00ea)\b|\bse (precisar|quiser) de (algo|ajuda|mais)\b|\bfique \u00e0 vontade para (perguntar|pedir)\b', 'chat sign-off'),
    (r'\bnote:? (i|claude) (have|has) (added|changed|updated)\b|\b(added|changed|fixed|updated) by (claude|the ai|ai assistant)\b|\b(adicionad|alterad|corrigid|atualizad)[oa]s? pel[oa] (claude|ia)\b', 'assistant note'),
    (r'\[(your|insert|placeholder|add your|seu|sua|insira|inserir|coloque)\s[^\]]{1,40}\](?!\()|\[placeholder\]', 'unfilled placeholder'),
]]
EMOJI_DECOR = '\U0001F916\u2728\U0001F680\u26A1'
# Claude, Devin, Jules, Kimi, Junie and Cline are also people: a bare name is an attribution to a tool only next to "generated", or for Claude next to "with".
PERSON = re.compile(r'(?:(?:by|with|using|and|&|via|com|por|pel[oa]|usando|e)\s+(?:[oa]\s+)?|:\s*)(claude|devin|jules|cline|kimi|junie|kiro)', re.I)
TOOL_VERB = re.compile(r'\b(?:generated|gerad[oa]s?)\b', re.I)
WITH_CLAUDE = re.compile(r'\b(?:with|using|com|usando)\s+(?:o\s+)?claude$', re.I)


def plain(s):
    """The text of a line without link syntax, emphasis and decoration around it."""
    s = re.sub(r'\[([^\]]*)\]\([^)\s]*\)', r'\1', s)
    if re.match(r'\s*[*+-]\s', s):  # an item of a list is content, not a signature
        return s
    s = re.sub(r'[*_`]{1,3}', '', s).strip()
    s = re.sub(r'^[\s\u2013\u2014' + EMOJI_DECOR + r'\uFE0F]+', '', s)
    return re.sub(r'[\s.!' + EMOJI_DECOR + r'\uFE0F]+$', '', s)


def whole(s):
    s = plain(s)
    name = next((n for rx, n in WHOLE if rx.fullmatch(s)), None)
    who = PERSON.search(s)
    if name and who and who.end() == len(s) and not TOOL_VERB.search(s.split(':')[0]) and not WITH_CLAUDE.search(s):
        return None
    return name


# ---------- where the comments and strings of a file are ----------
DQ, SQ = r'"(?:\\.|[^"\\\n])*"?', r"'(?:\\.|[^'\\\n])*'?"
DQM, SQM = r'"(?:\\.|[^"\\])*"?', r"'(?:\\.|[^'\\])*'?"
T3 = r'"""(?:\\.|[^\\])*?(?:"""|\Z)'
T3S = r"'''(?:\\.|[^\\])*?(?:'''|\Z)"
CHAR = r"'(?:\\[^\n']{1,8}|\\'|[^\\'\n])'"
SLASH, BLOCK = r'//[^\n]*', r'/\*.*?(?:\*/|\Z)'
HASH = r'(?:(?<=\s)|(?<![\s\S]))#(?!!)[^\n]*'
LINE_HASH = r'(?m:^)[ \t]*#(?!!)[^\n]*'
REGEX = r'/(?![/*])(?:\\[^\n]|\[(?:\\[^\n]|[^\]\\\n])*\]|[^/\\\[\n])+/'
C_RAW = r'@"(?:""|[^"])*"?|R"(?P<d>[^()\s\\"]*)\(.*?(?:\)(?P=d)"|\Z)'
# language: (comments, strings)
LANG = {
    'js': (SLASH + '|' + BLOCK, '|'.join((DQ, SQ))),
    'c': (SLASH + '|' + BLOCK, '|'.join((C_RAW, T3, DQ, CHAR, '`[^`]*`?'))),
    'verilog': (SLASH + '|' + BLOCK, DQ),
    'rust': (SLASH + '|' + BLOCK, r'\bb?r(?P<h>#*)".*?(?:"(?P=h)|\Z)|' + DQM + '|' + CHAR),
    'php': (r'(?://|#(?!\[))(?:(?!\?>)[^\n])*|' + BLOCK, r'<<<[ \t]*(?P<q>["\']?)(?P<t>\w+)(?P=q)\r?\n.*?(?:\n[ \t]*(?P=t)\b|\Z)|' + DQM + '|' + SQM),
    'css': (BLOCK, DQ + '|' + SQ),
    'py': (r'#(?!!)[^\n]*', '|'.join((T3, T3S, DQ, SQ))),
    'toml': (HASH, '|'.join((T3, r"'''.*?(?:'''|\Z)", DQ, r"'[^'\n]*'?"))),
    'sh': (HASH, r"\\.|" + DQM + r"|'[^']*'?"),
    'rb': (HASH, r"(?m:^)=begin\b.*?(?:\n=end\b|\Z)|\\.|" + DQM + '|' + SQM),
    'r': (HASH, DQM + '|' + SQM + '|`[^`\n]*`?'),
    'ps1': (r'<#.*?(?:#>|\Z)|' + HASH, r'@"\s*\n.*?(?:\n"@|\Z)|@' + r"'\s*\n.*?(?:\n'@|\Z)|" + r'"(?:`.|[^"`])*"?|' + r"'[^']*'?"),
    'sql': (r'--[^\n]*|' + BLOCK, r"\$(?P<t>\w*)\$.*?(?:\$(?P=t)\$|\Z)|'[^']*'?|" + '"[^"]*"?'),
    'lua': (r'--\[(?P<h>=*)\[.*?(?:\](?P=h)\]|\Z)|--[^\n]*', r'\[(?P<g>=*)\[.*?(?:\](?P=g)\]|\Z)|' + DQ + '|' + SQ),
    'vhdl': (r'--[^\n]*', '"[^"\n]*"?|' + r"'[^\n]'"),
    'yaml': (HASH, r"(?:(?<=[:\-,?]\s)|(?<=[\[{(]))(?:" + DQM + r"|'[^']*'?)|(?<=\s)(?:" + DQ + r"|'[^'\n]*'?)"),
    'ini': (r'(?m:^)[ \t]*[#;][^\n]*', ''),
    'hash': (LINE_HASH, DQ + '|' + SQ),
    'bat': (r'(?mi:^)[ \t]*(?:(?i:rem)(?=\s)|::)[^\n]*', DQ),
    'm': (r'(?m:^)[ \t]*(?:%|//)[^\n]*', DQ + '|' + SQ),
    'tex': (r'(?m:^)[ \t]*%[^\n]*', r'\\begin\{(?P<v>verbatim|lstlisting|minted)\}.*?(?:\\end\{(?P=v)\}|\Z)'),
    'markup': (r'<!--.*?(?:-->|\Z)', ''),
}
EXT_LANG = {e: k for k, v in {
    'js': '.js .mjs .cjs .ts .tsx .jsx .json', 'c': '.go .java .kt .c .h .cpp .hpp .cs .swift', 'verilog': '.v .sv', 'rust': '.rs', 'css': '.css', 'c scss': '.scss', 'py': '.py',
    'toml': '.toml', 'sh': '.sh', 'rb': '.rb', 'r': '.r', 'ps1': '.ps1', 'sql': '.sql', 'lua': '.lua', 'vhdl': '.vhd .vhdl', 'yaml': '.yml .yaml', 'ini': '.ini .cfg', 'bat': '.bat', 'm': '.m',
    'tex': '.tex', 'markup': '.html .htm .xml .svg .vue .svelte .php .md .mdx',
}.items() for e in v.split()}
LANG['c scss'] = (r'(?<!:)' + SLASH + '|' + BLOCK, DQ + '|' + SQ)
RX = {k: re.compile('(?P<C>' + c + ')' + (f'|(?P<S>{s})' if s else '') + ((r'|(?P<R>' + REGEX + r')|(?P<B>[`{}])') if k == 'js' else ''), re.S) for k, (c, s) in LANG.items()}
HEREDOC = re.compile(r'<<[-~]?[ \t]*(["\']?)([A-Za-z_]\w*)\1[^\n]*\n(?P<x>.*?)^[ \t]*\2[ \t]*\r?$', re.S | re.M)
BLOCK_SCALAR = re.compile(r'^(?P<i>[ ]*(?:-[ ]+)*)(?:[^\s#\'"][^\n]*?:[ \t]+|(?:"[^"\n]*"|\'[^\'\n]*\')[ \t]*:[ \t]+|(?<=[ ]))(?:[!&]\S+[ \t]+)*[|>][-+0-9]*[ \t]*(?:#[^\n]*)?\r?$')
PLAIN_VALUES = {'yaml', 'ini', 'hash', 'sh', 'ps1', 'bat', 'm'}  # text without quotes can be a value there


PHP_OPEN = re.compile(r'<\?(?:php\b|=)', re.I)
PHP_TOKEN = re.compile(r'\?>|' + RX['php'].pattern, re.S)
COPY_DATA = re.compile(r'^COPY\b[^;]*\bFROM\s+stdin\b[^;]*;(?P<x>.*?)^\\\.', re.S | re.M | re.I)
SQL_ESCAPES = re.compile(RX['sql'].pattern.replace("'[^']*'?", SQM), re.S)
TEMPLATE = re.compile(r'\\.|`|\$\{', re.S)


def lex_js(text, a, z):
    """Comments and strings of JavaScript, with template literals and regular expressions."""
    com, st, stack, pos, last = [], [], [], a, a

    def template(p):
        q = p
        while q < z:
            m = TEMPLATE.search(text, q, z)
            if not m or m[0] == '`':
                st.append((p, m.end() if m else z))
                return m.end() if m else z
            q = m.end()
            if m[0] == '${':
                st.append((p, q))
                stack.append(0)
                return q
        st.append((p, z))
        return z

    while pos < z:
        m = RX['js'].search(text, pos, z)
        if not m:
            break
        s, pos = m.start(), m.end()
        if m['C']:
            com.append((s, pos))
            continue
        if m['S']:
            st.append((s, pos))
        elif m['R']:
            k = s - 1
            while k >= last and text[k] in ' \t':
                k -= 1
            before = text[k] if k >= a else '\n'
            word = re.search(r'(?:^|[^\w$.])(return|typeof|case|in|of|delete|void|throw|new|else|do|await|yield)$', text[max(a, k - 12):k + 1]) if before.isalpha() else None
            if before in '(,=:[!&|?{};+-*%~^>\n' or word:
                st.append((s, pos))
            else:
                pos = s + 1
        elif m['B'] == '`':
            pos = template(s + 1)
        elif stack:
            if m['B'] == '{':
                stack[-1] += 1
            elif stack[-1]:
                stack[-1] -= 1
            else:
                stack.pop()
                pos = template(pos)
    return com, st


def lex_part(text, lang, a, z, guard=()):
    """Comments and strings of text[a:z]; nothing inside the guarded spans is looked at."""
    if lang == 'js':
        return lex_js(text, a, z)
    com, st, pos, guard = [], list(guard), a, sorted(guard)
    while pos < z:
        m = RX[lang].search(text, pos, z)
        if not m:
            break
        g = next((g for g in guard if g[1] > m.start()), None)
        if g and g[0] < m.end() and g[0] <= m.start():
            pos = g[1]
            continue
        pos = max(m.end(), m.start() + 1)
        (com if m['C'] else st).append(m.span())
    return com, st


def md_blocks(text, ext):
    """Spans of code blocks in documents: fences (also inside quotes and lists) and indented text."""
    out, fence, start, pos, blank, code = [], None, 0, 0, True, False
    rx = re.compile(r'(`{3,}|~{3,}|-{4,}\s*$|\.{4,}\s*$)' if ext == '.adoc' else r'(`{3,}|~{3,})')
    indent = re.compile(r' {1,}\S|\t' if ext == '.rst' else r'(?: {4}|\t)\s*\S')
    for line in text.split('\n'):
        end = pos + len(line)
        if fence:
            lead = re.match(r'[\s>]*', line)[0]
            m = rx.match(line[len(lead):])
            # a fence with other quote marks or more indentation is part of the example
            if m and m[1].strip().startswith(fence[0]) and not line.strip(' \t\r>`~-.') and lead.count('>') == fence[2] and len(lead) <= fence[1] + 3:
                out.append((start, end))
                fence = None
        else:
            lead = re.match(r'\s*(?:>\s?|[-*+]\s+|\d+[.)]\s+)*\s*', line)[0]
            m = rx.match(line[len(lead):])
            if m and '`' not in line[len(lead) + len(m[1]):]:
                fence, start = (m[1].strip(), len(lead), lead.count('>')), pos
            else:
                code = bool(indent.match(line)) and (blank or code)
                if code:
                    out.append((pos, end))
        blank = not line.strip()
        pos = end + 1
    if fence:
        out.append((start, len(text)))
    return out


def yaml_blocks(text):
    """Spans of block scalars (key: | and key: >)."""
    out, pos, col, start = [], 0, None, 0
    for line in text.split('\n'):
        if col is not None and line.strip() and len(line) - len(line.lstrip(' ')) <= col:
            out.append((start, pos))
            col = None
        if col is None:
            m = BLOCK_SCALAR.match(line)
            if m:
                lead = m['i']
                col, start = (len(lead) if re.match(r'[^|>]', line[len(lead):]) else lead.rstrip().rfind('-')), pos + len(line) + 1
        pos += len(line) + 1
    if col is not None:
        out.append((start, len(text)))
    return out


def lex(text, ext, is_code):
    """(comments, protected): spans where an attribution can go, and spans of strings, code blocks and data where nothing may change."""
    lang = EXT_LANG.get(ext, 'hash' if is_code else 'markup')
    if lang in ('sh', 'rb', 'hash'):
        return lex_part(text, lang, 0, len(text), [m.span('x') for m in HEREDOC.finditer(text)])
    if lang == 'yaml':
        return lex_part(text, lang, 0, len(text), yaml_blocks(text))
    if lang == 'sql':
        com, st = lex_part(text, lang, 0, len(text), [m.span('x') for m in COPY_DATA.finditer(text)])
        if "\\'" in text:  # MySQL escapes a quote with \\, standard SQL does not: trust only what is a comment both ways
            both = {m.span() for m in SQL_ESCAPES.finditer(text) if m['C']}
            com = [c for c in com if c in both]
        return com, st
    if lang != 'markup':
        return lex_part(text, lang, 0, len(text))
    com, st, parts = [], [], []
    if ext not in ('.html', '.htm', '.xml', '.svg', '.vue', '.svelte', '.php'):
        st = md_blocks(text, ext)
    else:
        st = [m.span() for m in re.finditer(r'<!\[CDATA\[.*?(?:\]\]>|\Z)', text, re.S)]
    if ext == '.php':
        pos = 0
        while m := PHP_OPEN.search(text, pos):  # up to the first ?> that is not in a string or a comment
            start = pos = m.end()
            while (m := PHP_TOKEN.search(text, pos)) and m[0] != '?>':
                pos = max(m.end(), m.start() + 1)
            pos = m.end() if m else len(text)
            parts.append((start, pos, 'php'))
    elif ext in ('.html', '.htm', '.vue', '.svelte'):
        parts = [(*m.span(2), 'js' if m[1].lower() == 'script' else 'css') for m in re.finditer(r'<(script|style)\b[^>]*>(.*?)</\1\s*>', text, re.S | re.I)]
        st += [m.span(2) for m in re.finditer(r'<(pre|code|textarea)\b[^>]*>(.*?)</\1\s*>', text, re.S | re.I)]
    c, _ = lex_part(text, 'markup', 0, len(text), st + [p[:2] for p in parts])
    com += c
    if ext == '.mdx':
        com += [m.span(1) for m in re.finditer(r'\{(/\*.*?\*/)\}', text, re.S) if not any(a <= m.start() < z for a, z in st)]
    for a, z, k in parts:
        c, t = lex_part(text, k, a, z)
        com, st = com + c, st + t
    if ext not in PROSE_EXT or ext in ('.html', '.htm'):  # values of attributes
        for m in re.finditer(r'<[A-Za-z][^<>]*>', text):
            if not any(a <= m.start() < z for a, z, _ in parts):
                st += [(m.start() + q.start(), m.start() + q.end()) for q in re.finditer(r'"[^"]*"|\'[^\']*\'', m[0])]
    return sorted(com), sorted(st)


def comment_text(s):
    """What a comment says, without its marks."""
    s = re.sub(r'(?:\*+/|-->|#>|\]=*\])\s*$', '', s)
    return re.sub(r'^\s*(?:/\*+!?|//+!?|<!--|<#|--\[=*\[|--+|#+|;+|%+|::|rem\b)', '', s, flags=re.I).strip(' \t\r*')


def broken(before, here, after):
    """True when the line is a piece of a sentence that starts in the line before or goes on in the next."""
    before, here, after = before.strip().rstrip('*_`"\')\u201d'), here.strip(), after.strip()
    return bool(before and here[:1].islower() and before[-1] not in '.!?:;' or after and (after[0].islower() or after[0] in '(&`') and here[-1:] not in '.!?')


TAG_END = re.compile(r'(?:</[\w.:-]*>|/>|(?:^|[\s(>{])<[A-Za-z][^<>]*>|<>)$')
LABEL = re.compile(r'[,\[(]$|[=:(]\s*\{$')


SENTENCE = ('generated-with footer', 'AI comment', 'generated-with footer (pt)')
MAYBE = re.compile(r'\b(?:ai|ia|artificial|assistente|modelo|ferramenta|claude|chatgpt|codex|gpt|copilot|gemini|cursor|devin|amp|jules|aider|opencode|codeium|windsurf|openai|anthropic|cline|kiro|junie|kimi|grok|mistral|qwen|perplexity|antigravity|roo|factory|replit|bolt|deepseek|crush|goose|warp|lovable|v0)|gpt|claude', re.I)


def attribution(text, ext, is_code):
    """({line: (kind, name)}, {first position: (end, text to put there)}) of the attributions in a text. Lines count from 0."""
    if not MAYBE.search(text):
        return {}, []
    comments, protected = lex(text, ext, is_code)
    lines = text.split('\n')
    starts = [0]
    for ln in lines:
        starts.append(starts[-1] + len(ln) + 1)
    found, edits, commented = {}, [], {}

    def line_of(p):
        return bisect.bisect_right(starts, p) - 1

    def cut_lines(a, b):
        edits.append((starts[a], starts[b + 1], None))

    spans = []
    for s, e in comments:
        while e > s and text[e - 1] in '\r\n':
            e -= 1
        a, b = line_of(s), line_of(max(s, e - 1))
        if re.match(r'/\*|<!--|<#', text[s:s + 4]) and not re.search(r'(?:\*/|-->|#>)$', text[max(s + 2, e - 3):e]):
            continue  # never closed: not a comment one can judge
        spans.append((s, e, a, b, text[starts[a]:s].strip(), text[e:starts[b + 1] - 1].strip()))
        if a == b and not spans[-1][4] and not spans[-1][5]:
            commented[a] = comment_text(text[s:e])
    for s, e, a, b, left, right in spans:
        if not MAYBE.search(text, s, e):
            continue
        braces = left.endswith('{') and right.startswith('}')
        if a == b:
            says = comment_text(text[s:e])
            name = whole(says)
            if not name:
                continue
            full = not left and not right or braces and left == '{' and right == '}'
            sure = not (name in SENTENCE and broken(commented.get(a - 1, ''), says, commented.get(a + 1, '')))
            before = text[:s].rstrip()[:-1].rstrip() if braces else (left or (lines[a - 1].strip() if a else ''))
            if braces:  # {/* */} is a comment only between tags; anywhere else the braces are code
                sure = sure and (ext == '.mdx' or ext in ('.jsx', '.tsx', '.js') and bool(TAG_END.search(before)))
            elif text[s] == '/' and ext in ('.jsx', '.tsx', '.js', '.vue', '.svelte'):  # // between tags is text on the page
                sure = sure and not (before.endswith('>') and not before.endswith('=>')) and not (ext in ('.jsx', '.tsx') and re.search(r'[\w.!?]$', before))
            if is_code and LABEL.search(before):  # in a list, a comment may say where a value came from
                sure = False
            if full:
                found[a] = ('remove' if sure else 'review', name if sure else name + ' that may be part of the content')
                if sure:
                    cut_lines(a, a)
                continue
            # after code: "AI = 2, // AI-generated" explains the value, it does not sign the file
            tools = [w.lower() for w in re.findall(r'[A-Za-z]{2,}', ' '.join(MAYBE.findall(says)))]
            tail = right in ('', '}') and (not right or braces)
            sure = sure and tail and name != 'AI comment' and not re.search(r'\b(?:an?\s+|uma?\s+)?(?:ai|ia|artificial)\b', says, re.I) and not any(t in left.lower() for t in tools)
            found[a] = ('remove' if sure else 'review', name + ' after code')
            if sure:
                p = text[:s].rstrip()
                p = p[:-1].rstrip() if braces else p
                edits.append((len(p), e + (text[e:].index('}') + 1 if braces else 0), ''))
            continue
        inner = [comment_text(ln) for ln in text[s:e].split('\n')]
        named = [whole(t) if t else None for t in inner]
        if not any(named):
            continue
        if not left and not right and all(n for n, t in zip(named, inner) if t):
            for k in range(a, b + 1):
                if named[k - a]:
                    found[k] = ('remove', named[k - a])
            cut_lines(a, b)
            continue
        for k, name in enumerate(named):
            if name:
                sure = 0 < k < len(inner) - 1 and not (name in SENTENCE and broken(inner[k - 1], inner[k], inner[k + 1]))
                found[a + k] = ('remove' if sure else 'review', name if sure else name + ' in a comment of several lines')
                if sure:
                    cut_lines(a + k, a + k)

    guard, in_comment = Spans(protected), Spans(comments)
    for i, ln in enumerate(lines):
        if i in found or not MAYBE.search(ln):
            continue
        p = starts[i] + len(ln) - len(ln.lstrip())
        inside = guard.at(p) or guard.at(max(p, starts[i] + len(ln.rstrip()) - 1))
        name = None if in_comment.at(p) else whole(ln)
        if name and not is_code and ext != '.csv' and not inside and name != 'AI comment' and not (
                name in SENTENCE and broken(lines[i - 1] if i else '', ln, lines[i + 1] if i + 1 < len(lines) else '')):
            found[i] = ('remove', name)
            cut_lines(i, i)
        elif name or MENTION.search(ln):
            found[i] = ('review', 'attribution inside a code block' if inside and not is_code else 'mentions AI authorship')
    return found, edits


class Spans:
    """Fast answer to: is this position inside one of these spans?"""

    def __init__(self, spans):
        self.items = []
        for a, z in sorted(spans):
            if self.items and a <= self.items[-1][1]:
                self.items[-1][1] = max(z, self.items[-1][1])
            elif z > a:
                self.items.append([a, z])
        self.first = [a for a, _ in self.items]

    def at(self, p):
        k = bisect.bisect_right(self.first, p) - 1
        return k >= 0 and p < self.items[k][1]

# ---------- hidden characters ----------
def span(*parts):
    return {c for p in parts for c in (range(p[0], p[1] + 1) if isinstance(p, tuple) else (p,))}


INVISIBLE = span(0x00AD, 0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, (0x180B, 0x180F), (0x200B, 0x200D), (0x2060, 0x2064), (0x206A, 0x206F), 0x3164, 0xFEFF,
                 0xFFA0, (0xFFF9, 0xFFFB), (0xFE00, 0xFE0F), (0xE0000, 0xE007F), (0xE0100, 0xE01EF))
BIDI = span(0x061C, 0x200E, 0x200F, (0x202A, 0x202E), (0x2066, 0x2069))
SPACES = span(0x00A0, 0x1680, (0x2000, 0x200A), 0x2028, 0x2029, 0x202F, 0x205F, 0x3000)
WATCH = INVISIBLE | BIDI | SPACES
WATCH_RX = re.compile('[' + ''.join(map(chr, sorted(WATCH))) + ']')
FLAG = re.compile('\U0001F3F4[\U000E0030-\U000E0039\U000E0061-\U000E007A]{3,6}\U000E007F')
LOOKALIKE = re.compile('[\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u0455\u0456\u0458\u0410\u0412\u0415\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0425\u03bf\u0391\u0392\u0395\u0397\u0399\u039a\u039c\u039d\u039f\u03a1\u03a4\u03a7]')


def cjk(c):
    return bool(c) and (0x2E80 <= ord(c) <= 0x9FFF or 0xAC00 <= ord(c) <= 0xD7A3 or 0xF900 <= ord(c) <= 0xFAFF or 0xFF00 <= ord(c) <= 0xFFEF or 0x20000 <= ord(c) <= 0x3FFFF)


def rtl(c):
    return bool(c) and unicodedata.bidirectional(c) in ('R', 'AL')


def symbol(c):
    return bool(c) and (unicodedata.category(c) in ('So', 'Sm', 'Sk') or c in '#*0123456789\u203C\u2049\u2139\u3030\u303D')


def needed(line, i):
    """True when the special character at i does real work there: emoji, flags, scripts that need joiners, typographic spaces."""
    c = ord(line[i])
    a, b = line[i - 1] if i else '', line[i + 1] if i + 1 < len(line) else ''
    if c in (0x200C, 0x200D):
        if c == 0x200D and b and symbol(b) and (symbol(a) or a == '\uFE0F'):
            return True
        # Arabic, Syriac, Indic, Sinhala, Tibetan, Myanmar, Khmer, Mongolian
        return bool(a) and (0x0600 <= ord(a) <= 0x0DFF or 0x0F00 <= ord(a) <= 0x109F or 0x1780 <= ord(a) <= 0x18AF)
    if c == 0x200B:  # Thai, Lao, Myanmar and Khmer mark the end of a word with it
        return all(x and (0x0E00 <= ord(x) <= 0x0EFF or 0x1000 <= ord(x) <= 0x109F or 0x1780 <= ord(x) <= 0x17FF) for x in (a, b))
    if c in (0xFE0E, 0xFE0F):
        return symbol(a)
    if 0xFE00 <= c <= 0xFE0D:
        return cjk(a) or (bool(a) and unicodedata.category(a) == 'Sm')
    if c >= 0xE0100:
        return cjk(a)
    if 0x180B <= c <= 0x180F:
        return bool(a) and 0x1820 <= ord(a) <= 0x18AA
    if c in (0x115F, 0x1160):
        return any(x and 0x1100 <= ord(x) <= 0x11FF for x in (a, b))
    if c == 0x3000:
        return cjk(a) or cjk(b)
    if c in (0x00A0, 0x202F, 0x2009):
        # number and unit, thousands, abbreviations, French punctuation
        return a.isdigit() or b.isdigit() or a in ('\u00AB', '>') or (b != '' and b in ';:!?\u00BB%<') or (c == 0x00A0 and bool(re.search(r'(?:\b(?:n|art|p|pp|fig|dr|sr|sra|mr|mrs)\.|[\u00a7\u00ba$\u20ac\u00a3])$', line[max(0, i - 6):i], re.I)))
    return False


def hidden(line, start, keep, first):
    """(characters to remove, characters to review, cleaned line). keep(position) says where a character may be there on purpose."""
    if not WATCH_RX.search(line):
        return [], [], line
    flags = {i for m in FLAG.finditer(line) for i in range(*m.span())}
    has_rtl = any(rtl(c) for c in line)
    cut, look, out, ticks = [], [], [], 0
    for i, ch in enumerate(line):
        c = ord(ch)
        ticks += ch == '`'
        if c not in WATCH or i in flags or (first and i == 0 and c == 0xFEFF) or needed(line, i):
            out.append(ch)
        elif (c in BIDI and has_rtl) or (keep and keep(start + i, line, i, ticks)):
            look.append(ch)
            out.append(ch)
        else:
            cut.append(ch)
            out.append(' ' if c in SPACES else '')
    return cut, look, ''.join(out)


def payload(chars):
    """Text smuggled in tag characters or variation selectors, decoded so that the user sees what was hidden."""
    raw = bytes(c - 0xE0000 if 0xE0020 <= c <= 0xE007E else c - 0xFE00 if 0xFE00 <= c <= 0xFE0F else c - 0xE0100 + 16
                for c in map(ord, chars) if 0xE0020 <= c <= 0xE007E or 0xFE00 <= c <= 0xFE0F or 0xE0100 <= c <= 0xE01EF)
    text = raw.decode('utf-8', 'ignore')
    return f' hiding the text {ascii(text[:80])}' if len(text) > 3 and text.isprintable() else ''


def codes(chars):
    n = sorted({f'U+{ord(c):04X}' for c in chars})
    return ','.join(n[:6]) + (f' and {len(n) - 6} more' if len(n) > 6 else '')


CONTROL = re.compile('[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]')  # terminal escapes and other codes no text needs
TYPO = {'\u2018': "'", '\u2019': "'", '\u201c': '"', '\u201d': '"', '\u2013': '-', '\u2014': '--', '\u2026': '...'}
TYPO_RX = re.compile('[' + ''.join(TYPO) + ']')


# ---------- scanning ----------
def on_purpose(text, ext, is_code):
    """A function that says whether a hidden character may be there on purpose: in a string, a regular expression, a code block, a value."""
    comments, protected = lex(text, ext, is_code)
    comments, protected = Spans(comments), Spans(protected)
    lang = EXT_LANG.get(ext, 'hash' if is_code else 'markup')
    values = lang in PLAIN_VALUES or ext in ('.xml', '.svg', '.vue', '.svelte', '.php', '.sql', '.jsx', '.tsx')

    def keep(p, line, i, ticks):
        if comments.at(p):
            return False
        if protected.at(p) or values:
            return True
        if not is_code:
            return ticks % 2 == 1
        a, b = line[:i], line[i + 1:]
        return ord(line[i]) in SPACES or ('/' in a and '/' in b) or ('>' in a and '<' in b)
    return keep


def scan_text(text, is_code=False, fix=False, typography=False, ext='', strings=False):
    findings, clean = [], text
    if WATCH_RX.search(text):
        keep, rows, pos = None if strings else on_purpose(text, ext, is_code), [], 0
        for i, line in enumerate(text.split('\n'), 1):
            shown = ascii(line.strip()[:80])
            cut, look, new = hidden(line, pos, keep, i == 1)
            if cut:
                findings.append((i, 'hidden', 'hidden characters ' + codes(cut) + payload(cut), shown))
            if look:
                findings.append((i, 'review', 'hidden characters ' + codes(look) + (' inside a string or value' if is_code else ' in code or right-to-left text'), shown))
            rows.append(new)
            pos += len(line) + 1
        clean = '\n'.join(rows)
    found, edits = attribution(clean, ext, is_code)
    typo = on_purpose(clean, ext, is_code) if is_code and typography and TYPO_RX.search(clean) else None
    pos = 0
    for i, line in enumerate(clean.split('\n'), 1):
        shown = line.strip()[:120]
        if CONTROL.search(line.removesuffix('\r')):
            findings.append((i, 'review', 'control characters ' + codes(CONTROL.findall(line.removesuffix('\r'))), ascii(shown[:80])))
        a = found.get(i - 1)
        if a:
            findings.append((i, *a, shown))
        if not a or a[0] == 'review':
            for name in dict.fromkeys(n for rx, n in REVIEW_RE if rx.search(line)):
                findings.append((i, 'review', name, shown))
        if LOOKALIKE.search(line):
            for w in re.findall(r'[^\W\d_]+', line):
                if LOOKALIKE.search(w) and re.search('[A-Za-z]', w):
                    findings.append((i, 'review', 'letter from another alphabet in a word ' + codes(LOOKALIKE.findall(w)), ascii(w)))
        if typo:
            spots = [pos + m.start() for m in TYPO_RX.finditer(line)]
            free = [p for p in spots if not typo(p, line, p - pos, 0)]
            if free:
                findings.append((i, 'typography', 'smart quotes/dashes in code', shown[:80]))
                edits += [(p, p + 1, TYPO[clean[p]]) for p in free]
            if len(free) < len(spots):
                findings.append((i, 'review', 'smart quotes/dashes inside a string or value', shown[:80]))
        pos += len(line) + 1
    findings.sort(key=lambda f: f[0])
    return findings, apply(clean, edits) if fix else text


def apply(text, edits):
    out, pos = [], 0
    tail = False
    for a, z, new in sorted(edits, key=lambda e: (e[0], -e[1])):
        if a < pos:
            continue
        out.append(text[pos:a] + (new or ''))
        pos = z
        tail = new is None and not text[z:].strip()
    out = ''.join(out) + text[pos:]
    if not tail:
        return out
    # the footer was the end of the file: no blank tail
    body = out.rstrip()
    if not body:
        return ''
    rest = out[len(body):]
    m = re.match(r'[ \t]*(\r?\n)', rest)
    return body + (m[1] if m and text.endswith('\n') else '')


def scan_office(path):
    """Report only: text of the document by paragraph, plus author and comments of the file."""
    found = []
    with zipfile.ZipFile(path) as z:
        for n in sorted(z.namelist()):
            if not re.search(r'(word/(document|header|footer|footnotes|comments)\w*|ppt/(slides|notesSlides)/\w+|xl/sharedStrings|docProps/(core|app))\.xml$', n):
                continue
            xml = z.read(n).decode('utf-8', 'replace')
            blocks = re.findall(r'<(dc:creator|cp:lastModifiedBy|dc:description|cp:keywords|Application)>(.*?)</', xml) if n.startswith('docProps') else None
            texts = [t for _, t in blocks] if blocks is not None else [''.join(re.findall(r'<(?:w|a|x)?:?t(?:\s[^>]*)?>([^<]*)</', p)) for p in re.split(r'</(?:w:p|a:p|si)>', xml)]
            for k, t in enumerate(texts, 1):
                t = html.unescape(t)
                if blocks is not None and re.fullmatch(NAME + '|python-docx|python-pptx', t.strip(), re.I):
                    found.append((k, 'review', f'file property {blocks[k - 1][0]}', t))
                found += [(k, 'review', name, s) for _, _, name, s in scan_text(t)[0]]
            found = [(k if isinstance(k, str) else f'{n}:{k}', *r) for k, *r in found]
    return found


def scan_git(spec):
    """Report only: messages, authors and committers of the commits in a range, or of the last N."""
    n = re.fullmatch(r'\d+', spec)
    r = subprocess.run(['git', 'log', '--format=%h%x00%an <%ae>%x00%cn <%ce>%x00%B%x01', *(['-n', spec] if n else [spec]), '--'], capture_output=True)
    if r.returncode:
        sys.exit('git: ' + r.stderr.decode('utf-8', 'replace').strip())
    out = []
    for entry in r.stdout.decode('utf-8', 'replace').split('\x01'):
        if '\x00' not in entry:
            continue
        h, author, committer, body = entry.strip('\n').split('\x00')
        for role, who in (('author', author), ('committer', committer)):
            if re.fullmatch(r'[^<>]*<' + BOT_MAIL + r'>|.*\(aider\)\s*<.*', who, re.I):
                out.append((h, [(0, 'review', f'AI tool as {role}', who)]))
        out.append((h, scan_text(body)[0]))
    return out


def kind_of(path):
    """'code', 'prose', 'office', 'unread' (a document this script cannot read) or None (not a text file)."""
    name = os.path.basename(path).lower()
    ext = os.path.splitext(name)[1]
    if ext in CODE_EXT or name in CODE_NAMES:
        return 'code'
    if ext in PROSE_EXT or name in PROSE_NAMES:
        return 'prose'
    if ext in OFFICE_EXT:
        return 'office'
    if ext in UNREAD_EXT:
        return 'unread'
    if ext == '':
        try:
            with open(path, 'rb') as fh:
                chunk = fh.read(4096)
            if chunk and b'\0' not in chunk:
                return 'code' if chunk.startswith(b'#!') else 'prose'
        except OSError:
            pass
    return None


def iter_files(paths):
    for p in paths:
        if os.path.isfile(p):
            yield p, kind_of(p) or 'prose'  # named by the user: always read it
        else:
            for root, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                for f in sorted(files):
                    fp = os.path.join(root, f)
                    k = kind_of(fp)
                    if k:
                        yield fp, k


def report(label, findings):
    for line_no, kind, name, snippet in findings:
        print(f'{label}:{line_no}: [{kind}] {name}: {snippet}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('paths', nargs='*')
    ap.add_argument('--fix', action='store_true', help='remove attribution and hidden characters in place')
    ap.add_argument('--strings', action='store_true', help='with --fix: also clean hidden characters inside string literals')
    ap.add_argument('--typography', action='store_true', help='also flag/fix smart quotes and dashes in code files')
    ap.add_argument('--text', help='scan a string instead of files')
    ap.add_argument('--git', metavar='RANGE|N', help='scan commit messages, authors and committers (report only): origin/main..HEAD, or 20 for the last 20')
    ap.add_argument('--stdin', action='store_true', help='scan stdin')
    a = ap.parse_args()
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, 'reconfigure'):
            s.reconfigure(encoding='utf-8', errors='backslashreplace')

    if a.git:
        found = [(h, f) for h, f in scan_git(a.git) if f]
        for h, f in found:
            report(h, f)
        print(f'\n{sum(len(f) for _, f in found)} finding(s).' + ('' if found else '\nClean.'))
        return 1 if found else 0
    if a.text is not None or a.stdin:
        text = a.text if a.text is not None else sys.stdin.buffer.read().decode('utf-8', 'replace')
        findings, cleaned = scan_text(text, fix=a.fix)
        if a.fix:
            sys.stdout.buffer.write(cleaned.encode('utf-8'))  # bytes: Windows must not turn LF into CRLF
            for f in findings:
                print(f'[{f[1]}] {f[2]}: {f[3]}', file=sys.stderr)
        else:
            report('<text>', findings)
        return 1 if findings else 0

    if not a.paths:
        ap.print_help()
        return 2
    missing = [p for p in a.paths if not os.path.exists(p)]
    if missing:
        print('not found: ' + ', '.join(missing), file=sys.stderr)
        return 2
    total, changed, unread = 0, 0, []
    for fp, kind in iter_files(a.paths):
        if kind == 'unread':
            unread.append(fp)
            continue
        try:
            if kind == 'office':
                findings = scan_office(fp)
                total += len(findings)
                report(fp, findings)
                continue
            with open(fp, 'r', encoding='utf-8', newline='') as fh:
                text = fh.read()
        except (UnicodeDecodeError, OSError, zipfile.BadZipFile):
            unread.append(fp)
            continue
        findings, cleaned = scan_text(text, kind == 'code', a.fix, a.typography, os.path.splitext(fp)[1].lower(), a.strings)
        total += len(findings)
        report(fp, findings)
        if a.fix and cleaned != text:
            with open(fp, 'w', encoding='utf-8', newline='') as fh:
                fh.write(cleaned)
            changed += 1
    for fp in unread:
        print(f'{fp}: not read (format or encoding): check it by hand')
    print(f'\n{total} finding(s)' + (f', {changed} file(s) rewritten' if a.fix else '') + (f', {len(unread)} file(s) not read' if unread else '') + '.')
    print('[remove] and [hidden] are fixed by --fix; [review] items need a human/agent decision.' if total else 'Clean.' if not unread else 'Clean in the files that were read.')
    return 1 if total else 0


if __name__ == '__main__':
    sys.exit(main())
