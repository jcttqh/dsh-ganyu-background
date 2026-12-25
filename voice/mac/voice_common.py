"""Reply cleanup and voice controls shared by the two local Apple Silicon backends."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def render_reply(engine, parts, emit, cancelled):
    """One complete, converted waveform per phrase, always in reading order."""
    if len(parts) > 1 and hasattr(engine, "synth_many"):
        return engine.synth_many(parts, emit, cancelled)
    for text in parts:
        if cancelled():
            break
        engine.synth(text, lambda pcm, text=text: emit(text, pcm), cancelled)


def mood(text):
    if re.search('出错|失败|抱歉|没有成功|不能|无法|异常|注意|很遗憾|风险|损坏|离线|警告|错误|有问题', text):
        return 'focused'
    if re.search('你好|谢谢|喜欢|晚安|早安|陪你|好呀|做好|通过|开心|完成|修好|好消息|没问题|成功', text):
        return 'warm'
    return 'neutral'


def spoken(text):
    text = re.sub(r'<\|[^<>]*\|>', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    text = re.sub(r'(\d+(?:\.\d+)?)\s*[%％]', r'百分之\1', text)
    text = re.sub(r'(?i)(\d+(?:\.\d+)?)\s*khz\b', r'\1千赫兹', text)
    text = re.sub(r'(?i)(\d+(?:\.\d+)?)\s*hz\b', r'\1赫兹', text)
    if not text or len(text) > 160:
        raise ValueError('Invalid statement')
    return text if text[-1] in '。…！？!?，,.；;”’」' else text + '。'


def sentences(markdown):
    """Read final public prose, never interpret it as a command. No text is logged."""
    text = markdown[:32768].replace('\r', '\n')
    text = re.sub(r'(?is)<(?:think|analysis|script|style|details|system|developer|tool_call)\b[^>]*>.*?(?:</(?:think|analysis|script|style|details|system|developer|tool_call)>|\Z)', '', text)
    text = re.sub(r'(?s)<!--.*?(?:-->|\Z)|-----BEGIN [^-\n]*PRIVATE KEY-----.*?(?:-----END [^-\n]*PRIVATE KEY-----|\Z)', '', text)
    text = re.sub(r'[\u200b-\u200f\ufe00-\ufe0f\ufeff]', '', text)
    chunks, marker = [], None
    for raw in text.splitlines():
        line = raw.lstrip(' >\t')
        if line.startswith(('~~~', chr(96)*3)):
            if marker is None:
                marker = line[:3]
            elif marker == line[:3]:
                marker = None
            continue
        if marker or not line or line.startswith(('::', '<!--')):
            continue
        if re.search(r'(?i)api.?key|secret|password|authorization|cookie|access.token|密钥|密码|验证码|令牌|口令|\bbearer\s|(?:sk-|gh[pousr]_|github_pat_|hf_)[a-z0-9_-]{8,}', line):
            continue
        if re.match(r'(?i)^(?:[$>{}\[]|(?:git|npm|node|python3?|pip|brew|sudo|curl|source|chmod|export|cd|function|class|import|return|const|def|let)\s)', line):
            continue
        line = re.sub(r'!\[[^\]]{0,150}\]\([^)]*\)', '', line)
        line = re.sub(r'\[([^\]]{1,180})\]\((?:[^()\n]|\([^()\n]*\))*\)', r'\1', line)
        line = re.sub(r'\x60[^\x60]*(?:\x60|$)|<[^<>]{0,400}>', '', line)
        line = re.sub(r'(?i)(?:https?://|www\.|file:|sandbox:|mailto:|plugin:|app:|(?:[a-z]:[\\/]|[~/]Users/))[^，。！？、；\s]*', '', line)
        line = re.sub(r'[\w.+-]+@[\w.-]+|[a-zA-Z0-9+/=_-]{32,}', '', line)
        line = re.sub(r'^[#*>•\s-]*(?:\d{1,3}[.)、]\s*)?', '', line)
        line = re.sub(r'\s*\|\s*', '，', line).strip('， ')
        line = re.sub(r'[*#_~\[\]{}]|-{3,}|[\U0001F000-\U0001FAFF]', '', line).strip()
        if re.search(r'[\w\u3400-\u9fff]', line):
            chunks.append(line if line[-1] in '。…！？!?；;.' else line + '。')
    text = ''.join(chunks)[:640]
    output = []
    while text:
        # A six-character lead-in used to be followed by up to 36 characters.
        # Aim for a similar speaking time on consecutive phrases, growing
        # gradually. Only use existing pauses unless the text is too long.
        target = min(18, max(10, len(output[-1]) + 2)) if output else 12
        limit = 29 if not output else 36
        n = min(len(text), limit)
        if len(text) > max(15, target + 4):
            cuts = []
            for mark in re.finditer(r'(?:[。！？!?；;，、：…]+|,(?!\d)|[.:](?=\s))[”’」』）]*', text):
                end = mark.end()
                if end > limit:
                    break
                if end >= 6 and len(text) - end >= 5:
                    # Prefer sentence endings when two options are close.
                    cost = abs(end - target) + (mark[0][0] in '，,、：:')
                    cuts.append((cost, end))
            if cuts:
                n = min(cuts)[1]
            elif limit < len(text) < limit + 6:
                # Do not orphan the last few unpunctuated syllables.
                n = len(text)
            elif len(text) > limit:
                # Keep dates, decimal numbers, identifiers and names intact.
                spaces = [m.start() for m in re.finditer(r'\s+', text[:limit]) if m.start() >= 8]
                if spaces:
                    n = min(spaces, key=lambda i: abs(i - target))
                else:
                    for match in re.finditer(r'[a-zA-Z0-9_]+(?:[.,:/+-][a-zA-Z0-9_]+)*', text):
                        if match.start() < n < match.end():
                            n = match.start() if match.start() >= 8 else min(64, match.end())
                            break
        part, text = text[:n].strip(), text[n:].lstrip()
        if part and re.search(r'\w', part):
            output.append(part)
    return output
