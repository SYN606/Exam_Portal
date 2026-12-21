import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()

_FENCED_CODE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)\r?\n?([\s\S]*?)```")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")


@register.filter(name="format_code")
def format_code(value: str) -> str:
    """Escape HTML first, then render fenced ```code``` blocks and inline `code` safely."""
    if not value:
        return ""

    escaped = escape(str(value))
    blocks: list[str] = []

    def _replace_block(match: re.Match[str]) -> str:
        code = match.group(2).strip("\r\n")
        idx = len(blocks)
        blocks.append(f'<pre class="exam-code-block"><code>{code}</code></pre>')
        return f"@@CODEBLOCK_{idx}@@"

    with_tokens = _FENCED_CODE_RE.sub(_replace_block, escaped)
    with_inline = _INLINE_CODE_RE.sub(
        r'<code class="exam-inline-code">\1</code>', with_tokens
    )
    with_breaks = with_inline.replace("\r\n", "\n").replace("\n", "<br>")

    for idx, block_html in enumerate(blocks):
        with_breaks = with_breaks.replace(f"@@CODEBLOCK_{idx}@@", block_html)

    return mark_safe(with_breaks)
