"""Reading copies of reports as one self-contained HTML file (no network, no external library).

Everything that came from a model or the web is escaped; the only scripts are the fixed ones below,
which read their data from an inert JSON block. Links are limited to http(s).
"""
import html
import json
import re

esc = html.escape
LINK = re.compile(r'https?://[^\s<>"\'`\]\[)(|]+')


def _inline(text):
    """Bold, italic, code, links and bare URLs; everything else is escaped text."""
    out, position = [], 0
    pattern = re.compile(r'`([^`\n]+)`|\[([^\]\n]+)\]\((https?://[^\s)]+)\)|(https?://[^\s<>"\'`\]\[)(|]+)|\*\*([^*\n]+)\*\*|(?<![\w*])\*([^*\n]+)\*(?![\w*])')
    for match in pattern.finditer(text):
        out.append(esc(text[position:match.start()]))
        code, label, target, bare, bold, italic = match.groups()
        if code is not None:
            out.append('<code>' + esc(code) + '</code>')
        elif label is not None:
            out.append('<a href="' + esc(target) + '" target="_blank" rel="noopener noreferrer">' + _inline(label) + '</a>')
        elif bare is not None:
            url = bare.rstrip('.,;:!?*_')
            out.append('<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(url) + '</a>' + esc(bare[len(url):]))
        elif bold is not None:
            out.append('<strong>' + _inline(bold) + '</strong>')
        else:
            out.append('<em>' + _inline(italic) + '</em>')
        position = match.end()
    out.append(esc(text[position:]))
    return ''.join(out)


def _cells(line):
    line = line.strip()
    if line.startswith('|'):
        line = line[1:]
    if line.endswith('|') and not line.endswith('\\|'):
        line = line[:-1]
    return [cell.strip().replace('\\|', '|') for cell in re.split(r'(?<!\\)\|', line)]


def _list(lines):
    """Nested bullet/numbered list from indented item lines."""
    item = re.compile(r'^(\s*)([-*+]|\d+[.)])\s+(.*)$')
    out, stack = [], []  # stack of (indent, tag)
    for line in lines:
        match = item.match(line)
        if not match:  # continuation of the previous item
            out.append(' ' + _inline(line.strip()))
            continue
        indent, tag = len(match.group(1).expandtabs(4)), 'ul' if match.group(2) in '-*+' else 'ol'
        while stack and indent < stack[-1][0]:
            out.append('</li></' + stack.pop()[1] + '>')
        if stack and indent == stack[-1][0]:
            out.append('</li>')
            if stack[-1][1] != tag:
                out.append('</' + stack.pop()[1] + '>')
                stack.append((indent, tag))
                out.append('<' + tag + '>')
        else:
            stack.append((indent, tag))
            out.append('<' + tag + '>')
        text = match.group(3)
        box = re.match(r'\[([ xX])\]\s+(.*)$', text)
        out.append('<li>' + (('☑ ' if box.group(1) != ' ' else '☐ ') + _inline(box.group(2)) if box else _inline(text)))
    while stack:
        out.append('</li></' + stack.pop()[1] + '>')
    return ''.join(out)


def convert(markdown):
    """(html, headings) for a Markdown text. headings: [(level, text, id)] of level 1-3."""
    lines, out, headings, index, used = markdown.replace('\r\n', '\n').split('\n'), [], [], 0, set()
    starts_list = re.compile(r'^\s*([-*+]|\d+[.)])\s+')
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        fence = re.match(r'^\s*(```|~~~)', line)
        if fence:
            body, index = [], index + 1
            while index < len(lines) and not lines[index].strip().startswith(fence.group(1)):
                body.append(lines[index])
                index += 1
            index += 1
            out.append('<pre><code>' + esc('\n'.join(body)) + '</code></pre>')
            continue
        heading = re.match(r'^(#{1,6})\s+(.*?)\s*#*\s*$', line)
        if heading:
            level, text = len(heading.group(1)), heading.group(2)
            if level <= 3:
                anchor = base = 's' + str(len(headings) + 1)
                while anchor in used:
                    anchor = base + 'x'
                used.add(anchor)
                headings.append((level, re.sub(r'[*`_]', '', text), anchor))
                out.append('<h%d id="%s">%s</h%d>' % (level, anchor, _inline(text), level))
            else:
                out.append('<h%d>%s</h%d>' % (level, _inline(text), level))
            index += 1
            continue
        if re.match(r'^\s*([-*_])(\s*\1){2,}\s*$', line):
            out.append('<hr>')
            index += 1
            continue
        if '|' in line and index + 1 < len(lines) and re.match(r'^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$', lines[index + 1]):
            head, rows, index = _cells(line), [], index + 2
            while index < len(lines) and '|' in lines[index] and lines[index].strip():
                rows.append(_cells(lines[index]))
                index += 1
            out.append('<div class="table-wrap"><table><thead><tr>' + ''.join('<th>' + _inline(cell) + '</th>' for cell in head) + '</tr></thead><tbody>'
                       + ''.join('<tr>' + ''.join('<td>' + _inline(cell) + '</td>' for cell in (row + [''] * len(head))[:max(len(head), len(row))]) + '</tr>' for row in rows)
                       + '</tbody></table></div>')
            continue
        if line.lstrip().startswith('>'):
            body = []
            while index < len(lines) and lines[index].lstrip().startswith('>'):
                body.append(re.sub(r'^\s*>\s?', '', lines[index]))
                index += 1
            out.append('<blockquote>' + convert('\n'.join(body))[0] + '</blockquote>')
            continue
        if starts_list.match(line):
            body = []
            while index < len(lines) and (starts_list.match(lines[index]) or (lines[index].strip() and lines[index].startswith((' ', '\t')))):
                body.append(lines[index])
                index += 1
            out.append(_list(body))
            continue
        body = []
        while index < len(lines) and lines[index].strip() and not re.match(r'^\s*(```|~~~|#{1,6}\s|>)', lines[index]) and not starts_list.match(lines[index]) \
                and not ('|' in lines[index] and index + 1 < len(lines) and re.match(r'^\s*\|?\s*:?-{2,}', lines[index + 1])):
            body.append(lines[index].strip())
            index += 1
        if not body:  # a line no rule took: keep it as text rather than loop on it
            body, index = [line.strip()], index + 1
        out.append('<p>' + '<br>'.join(_inline(item) for item in body) + '</p>')
    return '\n'.join(out), headings


STYLE = ''':root{--ink:#19352f;--muted:#63746c;--paper:#f6f5ef;--card:#fff;--line:#dce2d9;--green:#23664b;--lime:#dfedb8;--orange:#ab5a2c}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--paper);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Noto Sans KR",sans-serif;font-size:15px;line-height:1.7}
button,input,select,textarea{font:inherit}
button{cursor:pointer;border:1px solid var(--line);background:#fff;color:var(--ink);border-radius:9px;padding:9px 14px;font-weight:650}
button:hover{background:#edf2e7}button.primary{background:var(--green);color:#fff;border-color:var(--green)}
a{color:var(--green);text-underline-offset:4px;overflow-wrap:anywhere}
button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible,summary:focus-visible,textarea:focus-visible{outline:3px solid #cc8d4b;outline-offset:3px}
header{border-bottom:1px solid var(--line);background:#fafaf6}
nav{max-width:1120px;margin:auto;padding:16px 28px;display:flex;align-items:center;justify-content:space-between;gap:20px;flex-wrap:wrap}
nav .brand{font-weight:800;letter-spacing:.09em;font-size:13px}nav .brand span{color:#8a9a8c}
nav .links{display:flex;gap:20px;font-size:13px;flex-wrap:wrap}nav a{text-decoration:none}
main{max-width:1120px;margin:auto;padding:42px 28px 70px}
.eyebrow{font-size:12px;letter-spacing:.14em;font-weight:750;color:var(--green);text-transform:uppercase}
.hero{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(0,1fr);gap:28px;align-items:start}
.hero h1{font-size:clamp(28px,4.2vw,46px);line-height:1.22;letter-spacing:-.045em;margin:14px 0 16px}
.sub{font-size:16px;color:#3c5249;white-space:pre-wrap;overflow-wrap:anywhere}
.small{font-size:13px;color:var(--muted)}
aside{background:var(--lime);border-radius:16px;padding:22px}aside strong{display:block;font-size:19px;line-height:1.4;margin:8px 0}
aside p{margin:6px 0 0;white-space:pre-wrap;overflow-wrap:anywhere}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:30px 0 8px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px}.stat strong{display:block;font-size:26px;letter-spacing:-.03em}.stat span{font-size:13px;color:var(--muted)}
.note{background:#fff7e8;border:1px solid #ecd9b4;border-radius:12px;padding:14px 18px;margin:18px 0;font-size:14px}
section{margin-top:44px}.section-head{display:flex;justify-content:space-between;align-items:end;gap:16px;flex-wrap:wrap;margin-bottom:14px}
h2{font-size:24px;letter-spacing:-.03em;line-height:1.35;margin:6px 0 4px}h3{font-size:18px;margin:22px 0 6px}h4{font-size:15px;margin:18px 0 4px}
.box{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:8px 26px 22px}
.doc{counter-reset:part}.doc h1{font-size:26px;letter-spacing:-.03em;margin:22px 0 8px}
.doc h2{margin-top:34px;padding-top:22px;border-top:1px solid var(--line)}.doc h2::before{counter-increment:part;content:counter(part,decimal-leading-zero) " / ";color:var(--green);font-size:13px;letter-spacing:.12em;font-weight:750;display:block}
.doc>h2:first-child{border-top:0;margin-top:14px;padding-top:0}
.doc p{margin:10px 0}.doc ul,.doc ol{padding-left:22px;margin:8px 0}.doc li{margin:4px 0}
.doc blockquote{margin:12px 0;padding:4px 16px;border-left:4px solid var(--lime);color:#3c5249;background:#fafaf6}
.doc hr{border:0;border-top:1px solid var(--line);margin:26px 0}
code{font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;background:#eef1e8;border-radius:5px;padding:1px 5px}
pre{background:#14241f;color:#e6efe2;border-radius:12px;padding:14px 16px;overflow:auto}pre code{background:none;color:inherit;padding:0}
.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:12px;margin:14px 0;background:#fff}
table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:9px 12px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}th{background:#f1f4ea;white-space:nowrap}tr:last-child td{border-bottom:0}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px;margin-top:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px}.card.on{border-color:var(--green);box-shadow:0 0 0 2px var(--lime)}
.card h3{margin:2px 0 8px;font-size:17px}.card dl{margin:0}.card dt{font-size:12px;font-weight:700;color:var(--muted);margin-top:8px}.card dd{margin:2px 0 0;overflow-wrap:anywhere}
.card label{display:flex;gap:8px;align-items:center;font-size:13px;color:var(--muted)}
.priorities{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
.priority{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px}.priority h3{margin:4px 0 6px;font-size:16px}.priority p{margin:8px 0 0;font-size:14px}
.rank{font-size:11px;letter-spacing:.12em;font-weight:750;color:var(--orange)}meter{width:100%;height:10px}
.tools{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px}
.toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.toolbar+.toolbar{margin-top:10px}
input[type=search],input[type=text],textarea,select{border:1px solid #b7c2b6;border-radius:9px;padding:9px 12px;background:#fff;color:var(--ink)}
input[type=search]{flex:1;min-width:200px}textarea{width:100%;min-height:84px;resize:vertical}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px}.chips button{border-radius:999px;padding:6px 14px;font-size:13px}.chips button[aria-pressed=true]{background:var(--green);color:#fff;border-color:var(--green)}
.two-col{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px}
.sources{padding-left:20px;font-size:14px}.sources li{margin:4px 0}
.question{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:22px 24px;margin:16px 0}.question h2{font-size:19px;margin:0 0 8px}
.question label{display:block;margin:9px 0}.question input[type=radio]{margin-right:9px;width:17px;height:17px;accent-color:var(--green)}
#output{min-height:240px;font:13px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace}#status{min-height:26px;color:var(--green)}
footer{max-width:1120px;margin:auto;padding:22px 28px 40px;color:var(--muted);font-size:12px;border-top:1px solid var(--line)}
.toast{position:fixed;left:50%;bottom:26px;transform:translateX(-50%);background:var(--ink);color:#fff;padding:10px 18px;border-radius:999px;font-size:14px;opacity:0;transition:opacity .2s;pointer-events:none}.toast.show{opacity:1}
@media(max-width:760px){.hero{grid-template-columns:1fr}main{padding:28px 18px 54px}nav{padding:14px 18px}.box{padding:6px 18px 18px}}
@media print{header,.no-print,.toast{display:none!important}body{background:#fff}main{padding:0;max-width:none}.box,.stat,.card,.question{break-inside:avoid}details{display:block}details>summary{display:none}a{color:inherit}}
'''

COMMON_SCRIPT = '''const D=JSON.parse(document.getElementById('data').textContent),$=id=>document.getElementById(id);
function toast(text){const t=$('toast');t.textContent=text;t.classList.add('show');clearTimeout(toast.timer);toast.timer=setTimeout(()=>t.classList.remove('show'),1800);}
async function copyText(text,done){try{await navigator.clipboard.writeText(text);toast(done);}catch(e){const box=document.createElement('textarea');box.value=text;document.body.appendChild(box);box.select();let ok=false;try{ok=document.execCommand('copy');}catch(x){}box.remove();toast(ok?done:'복사하지 못했습니다. 본문을 직접 선택해 복사하세요.');}}
function save(name,text,type){const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type}));a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);}
document.querySelectorAll('[data-act=print]').forEach(b=>b.onclick=()=>window.print());
document.querySelectorAll('[data-act=copy-md]').forEach(b=>b.onclick=()=>copyText(D.markdown,'MD 원문을 복사했습니다.'));
'''

DIGEST_SCRIPT = '''(function(){const items=D.digest.items,selected=new Set();let category='전체';
const h=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const cats=['전체',...new Set(items.map(i=>i.category).filter(Boolean))];
function visible(){const q=$('search').value.trim().toLowerCase();return items.map((item,i)=>[item,i]).filter(([item])=>(category==='전체'||item.category===category)&&(!q||JSON.stringify(item).toLowerCase().includes(q)));}
function draw(){
 $('categories').innerHTML=cats.length>2?cats.map(c=>'<button type="button" data-cat="'+h(c)+'" aria-pressed="'+(c===category)+'">'+h(c)+'</button>').join(''):'';
 const rows=visible();
 $('cards').innerHTML=rows.map(([item,i])=>'<article class="card'+(selected.has(i)?' on':'')+'"><label><input type="checkbox" data-pick="'+i+'"'+(selected.has(i)?' checked':'')+'> 선택'+(item.category?' · '+h(item.category):'')+'</label><h3>'+h(item.name)+'</h3><dl>'+
  [['좋은 점',item.good],['아쉬운 점',item.bad],['우리 적용 아이디어',item.idea],['메모',item.note]].filter(f=>f[1]).map(f=>'<dt>'+f[0]+'</dt><dd>'+h(f[1])+'</dd>').join('')+
  (item.urls.length?'<dt>참고 링크</dt><dd>'+item.urls.map(u=>'<a href="'+h(u)+'" target="_blank" rel="noopener noreferrer">'+h(u)+'</a>').join('<br>')+'</dd>':'')+'</dl></article>').join('')||'<p class="small">조건에 맞는 항목이 없습니다.</p>';
 $('count').textContent='표시 '+rows.length+' / 전체 '+items.length+' · 선택 '+selected.size;}
const columns=['이름','분류','좋은 점','아쉬운 점','우리 적용 아이디어','메모','참고 링크'];
function tsv(){const picked=selected.size?items.filter((_,i)=>selected.has(i)):visible().map(r=>r[0]);const cell=v=>String(v||'').replace(/[\\t\\r\\n]+/g,' ');
 return ($('includeHeader').checked?columns.join('\\t')+'\\n':'')+picked.map(i=>[i.name,i.category,i.good,i.bad,i.idea,i.note,i.urls.join(' ')].map(cell).join('\\t')).join('\\n');}
$('search').oninput=draw;
$('categories').onclick=e=>{const b=e.target.closest('[data-cat]');if(b){category=b.dataset.cat;draw();}};
$('cards').onchange=e=>{const i=Number(e.target.dataset.pick);if(e.target.checked)selected.add(i);else selected.delete(i);draw();};
$('selectVisible').onclick=()=>{visible().forEach(r=>selected.add(r[1]));draw();};
$('clear').onclick=()=>{selected.clear();draw();};
$('copySelected').onclick=()=>copyText(tsv(),'표 붙여넣기용으로 복사했습니다. 시트의 빈 행에 붙여넣으세요.');
$('download').onclick=()=>save(D.name+'.tsv',tsv(),'text/tab-separated-values;charset=utf-8');
draw();})();
'''

QUESTION_SCRIPT = '''(function(){const form=$('form');
function render(){const lines=['# 결정 질문 답변','작업: '+D.title,''];
 D.questions.forEach((q,i)=>{const pick=form.querySelector('input[name="q'+i+'"]:checked'),detail=$('d'+i).value.trim();
  lines.push('## '+(i+1)+'. '+q.question,pick?pick.value:(detail?'직접 입력':'미응답'));if(detail)lines.push('상세: '+detail);lines.push('');});
 lines.push('## 추가 지시',$('extra').value.trim()||'없음','','미응답은 승인으로 처리하지 않습니다.');$('output').value=lines.join('\\n');return $('output').value;}
form.addEventListener('input',render);
$('copy').onclick=async()=>{const text=render();try{await navigator.clipboard.writeText(text);$('status').textContent='복사했습니다. 작업 화면의 결정 질문 또는 대화에 붙여넣어 주세요.';}catch(e){$('output').focus();$('output').select();$('status').textContent='아래 답변이 선택되었습니다. ⌘C 또는 Ctrl+C로 복사해 주세요.';}};
$('downloadAnswers').onclick=()=>{save(D.name+'_답변.md',render(),'text/markdown;charset=utf-8');$('status').textContent='답변 파일을 다운로드했습니다.';};
render();})();
'''


def _data(value):
    """JSON that cannot end the script element it is placed in."""
    return json.dumps(value, ensure_ascii=False).replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')


def _document(title, brand, links, body, data, scripts):
    return ('<!doctype html>\n<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="referrer" content="no-referrer"><title>' + esc(title) + '</title><style>' + STYLE + '</style></head>\n<body>\n'
            '<header><nav><div class="brand">' + esc(brand[0]) + ' <span>/ ' + esc(brand[1]) + '</span></div><div class="links">'
            + ''.join('<a href="#' + esc(anchor) + '">' + esc(label) + '</a>' for label, anchor in links) + '</div></nav></header>\n<main>'
            + body + '</main>\n<footer>' + esc(brand[0]) + ' · 단일 HTML · 외부 라이브러리와 네트워크 요청 없음 · AI가 작성한 내용이므로 수치와 출처는 직접 확인하세요.</footer>'
            '<div class="toast" id="toast" role="status" aria-live="polite"></div>\n<script type="application/json" id="data">' + _data(data) + '</script>\n<script>'
            + COMMON_SCRIPT + ''.join(scripts) + '</script></body></html>\n')


def _hero(eyebrow, title, sub, small, aside):
    return ('<div class="hero" id="overview"><div><div class="eyebrow">' + esc(eyebrow) + '</div><h1>' + esc(title) + '</h1>'
            + ('<p class="sub">' + esc(sub) + '</p>' if sub else '') + '<span class="small">' + esc(small) + '</span></div>'
            + ('<aside><div class="eyebrow">' + esc(aside[0]) + '</div>' + ('<strong>' + esc(aside[1]) + '</strong>' if aside[1] else '')
               + '<p class="small">' + esc(aside[2]) + '</p></aside>' if aside else '') + '</div>')


def _stats(stats):
    return '<div class="stats">' + ''.join('<div class="stat"><strong>' + esc(str(value)) + '</strong><span>' + esc(label) + '</span></div>' for value, label in stats) + '</div>'


def _digest(digest):
    """Sections built from the structured digest an AI extracted from the report (see research.DIGEST)."""
    parts, links = [], []
    if digest['highlights']:
        links.append(('먼저 볼 것', 'highlights'))
        parts.append('<section id="highlights"><div class="section-head"><div><div class="eyebrow">먼저 볼 것</div><h2>우선순위</h2><p class="small">AI가 보고서에서 뽑은 우선순위입니다. 점수는 보고서의 주관적 추정입니다.</p></div></div><div class="priorities">'
                     + ''.join('<article class="priority"><span class="rank">PRIORITY %02d</span><h3>%s</h3>%s<p>%s</p></article>' % (
                         index + 1, esc(item['title']),
                         '<strong>%s</strong><span class="small"> / 5</span><meter min="0" max="5" value="%s"></meter>' % (esc(str(item['score'])), esc(str(item['score']))) if item['score'] is not None else '',
                         esc(item['detail'])) for index, item in enumerate(digest['highlights'])) + '</div></section>')
    if digest['items']:
        links.append(('항목 비교', 'items'))
        parts.append('<section id="items"><div class="section-head"><div><div class="eyebrow">항목 비교</div><h2>항목별 강점과 적용 아이디어</h2><p class="small">보고서에 나온 항목 %d개입니다. 필요한 항목을 골라 표(시트)에 붙여넣을 수 있습니다.</p></div></div>'
                     '<div class="tools no-print"><div class="toolbar"><input id="search" type="search" placeholder="이름, 기능, 키워드 검색" aria-label="항목 검색"></div>'
                     '<div class="toolbar"><button type="button" id="selectVisible">검색 결과 모두 선택</button><button type="button" id="clear">선택 해제</button>'
                     '<label><input id="includeHeader" type="checkbox"> 열 제목 포함</label><span class="small" id="count"></span>'
                     '<button type="button" id="copySelected" class="primary">선택 행 복사</button><button type="button" id="download">선택 행 TSV 저장</button></div>'
                     '<p class="small">선택한 항목이 없으면 현재 검색 결과 전체를 복사합니다. 열 순서: 이름 · 분류 · 좋은 점 · 아쉬운 점 · 우리 적용 아이디어 · 메모 · 참고 링크</p></div>'
                     '<div class="chips no-print" id="categories"></div><div class="cards" id="cards"></div></section>' % len(digest['items']))
    if digest['takeaways'] or digest['checks']:
        links.append(('해석', 'notes'))
        column = lambda title, values: '<div class="box"><h3>' + title + '</h3><ul>' + ''.join('<li>' + esc(value) + '</li>' for value in values) + '</ul></div>' if values else ''
        parts.append('<section id="notes"><div class="section-head"><div><div class="eyebrow">해석과 다음 확인</div><h2>가져올 점과 확인할 점</h2></div></div><div class="two-col">'
                     + column('그대로 가져올 강점', digest['takeaways']) + column('개발 전 확인할 부분', digest['checks']) + '</div></section>')
    return ''.join(parts), links


def research_page(*, project, kind, topic, when, worker, searches, seconds, markdown, sources, name, digest=None):
    opening = re.match(r'\A\s*# ([^\n]*)\n', markdown)  # a leading title moves to the page header instead of repeating
    body, headings = convert(markdown[opening.end():] if opening else markdown)
    first = re.sub(r'[*`_]', '', opening.group(1)).strip() if opening else None
    sections = [(text, anchor) for level, text, anchor in headings if level == 2]
    minutes = '%d분 %d초' % divmod(seconds, 60) if seconds >= 60 else '%d초' % seconds
    extra, extra_links = _digest(digest) if digest else ('', [])
    title = (digest or {}).get('headline') or first or kind + ' 리서치'
    hero = _hero(kind + ' · 리서치 보고서', title, (digest or {}).get('summary') or '', when + ' 기준 · ' + worker + ' · 외부 서비스 실사용 검증 없음',
                 ('핵심 가설', digest['hypothesis']['title'], digest['hypothesis']['detail']) if digest and digest.get('hypothesis') else ('조사 주제', '', topic))
    stats = _stats(([(len(digest['items']), '비교 항목'), (len({item['category'] for item in digest['items'] if item['category']}), '분류')] if digest and digest['items'] else [])
                   + [(searches, '웹 조회'), (len(sources), '출처 링크'), (len(sections), '보고서 섹션'), (minutes, '조사 시간')])
    note = ('<div class="note"><b>읽기 전에</b> &nbsp; AI가 웹을 조사해 쓴 보고서입니다. 수치·가격·법규는 추정이나 오래된 정보일 수 있으니 출처를 열어 직접 확인하세요.'
            + (' 위쪽 요약·카드는 AI가 보고서에서 다시 뽑아 구성한 것이고, 원문은 아래 「보고서 원문」에 그대로 있습니다.' if digest else '') + '</div>')
    topic_box = '<section id="topic"><div class="section-head"><div><div class="eyebrow">조사 주제</div><h2>무엇을 물었나</h2></div></div><div class="box"><p class="sub">' + esc(topic) + '</p></div></section>' if digest else ''
    report = ('<section id="report"><div class="section-head"><div><div class="eyebrow">보고서 원문</div><h2>' + ('보고서 원문' if digest else '보고서') + '</h2></div>'
              '<div class="toolbar no-print"><button type="button" data-act="copy-md">MD 원문 복사</button><button type="button" data-act="print">인쇄 / PDF</button></div></div>'
              '<div class="box doc">' + body + '</div></section>')
    listed = ('<section id="sources"><div class="section-head"><div><div class="eyebrow">출처</div><h2>출처 링크 ' + str(len(sources)) + '개</h2><p class="small">새 창으로 열립니다. 링크의 현재 내용은 보고서 작성 시점과 다를 수 있습니다.</p></div></div><div class="box"><ol class="sources">'
              + ''.join('<li><a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(url) + '</a></li>' for url in sources if LINK.fullmatch(url)) + '</ol></div></section>') if sources else ''
    links = [('요약', 'overview')] + extra_links + ([] if digest else [item for item in sections if item[0] != '출처'][:3]) + [('보고서', 'report')] + ([('출처', 'sources')] if sources else [])
    return _document(title + ' · ' + project, (project, 'RESEARCH NOTES'), links, hero + stats + note + extra + topic_box + report + listed,
                     dict(markdown=markdown, name=name, digest=digest or None), [DIGEST_SCRIPT] if digest and digest['items'] else [])


def task_page(*, project, title, status, when, stats, summary, markdown, name):
    # The page's own header carries the title; the report's first heading would repeat it.
    body, headings = convert(re.sub(r'\A# [^\n]*\n', '', markdown))
    sections = [(text, anchor) for level, text, anchor in headings if level == 2]
    hero = _hero('작업 보고서 · ' + status, title, '', when + ' 기준 · 저장된 실행 기록으로 만든 보고서 (AI가 새로 작성하지 않음)', ('목표', '', summary))
    report = ('<section id="report"><div class="section-head"><div><div class="eyebrow">작업 기록</div><h2>보고서</h2></div>'
              '<div class="toolbar no-print"><button type="button" data-act="copy-md">MD 원문 복사</button><button type="button" data-act="print">인쇄 / PDF</button></div></div>'
              '<div class="box doc">' + body + '</div></section>')
    return _document(title + ' · ' + project, (project, 'TASK REPORT'), [('요약', 'overview')] + sections[:5], hero + _stats(stats) + report,
                     dict(markdown=markdown, name=name), [])


def questions_page(*, project, title, goal, when, questions, name):
    """Standalone decision form: answers are composed on the page and copied or saved, never sent."""
    cards = []
    for index, item in enumerate(questions):
        options = ''.join('<label><input type="radio" name="q%d" value="%s">%s</label>' % (index, esc(option), esc(option)) for option in item['options'])
        cards.append('<article class="question"><h2>%d. %s</h2>%s%s<label><input type="radio" name="q%d" value="보류">보류 — 이 질문에 의존하는 부분만 미확정으로 두고 진행</label>'
                     '<textarea id="d%d" aria-label="%d번 질문 상세 답변" placeholder="직접 입력하거나 선택한 답에 조건을 덧붙이세요.">%s</textarea></article>' % (
                         index + 1, esc(item['question']), '<p class="small">' + esc(item['reason']) + '</p>' if item['reason'] else '', options, index, index, index + 1,
                         esc(item.get('detail', ''))))
    hero = _hero('결정 요청 · ' + when, '결정이 필요한 질문 %d개' % len(questions),
                 '아래 질문에 답한 뒤 「답변 전체 복사」를 눌러 작업 화면의 결정 질문 또는 대화에 붙여넣어 주세요. 자동으로 선택된 답은 없습니다.',
                 '이 페이지의 입력은 어디에도 전송되지 않습니다. 새로고침하거나 닫기 전에 복사·다운로드하세요.', ('대상 작업', title, goal))
    form = ('<form id="form">' + ''.join(cards) + '<article class="question"><h2>추가 지시 <span class="small">(선택)</span></h2>'
            '<textarea id="extra" aria-label="추가 지시" placeholder="함께 반영할 조건이 있으면 적어 주세요."></textarea></article></form>'
            '<article class="question"><h2>일괄 답변</h2><div class="toolbar no-print"><button type="button" id="copy" class="primary">답변 전체 복사</button>'
            '<button type="button" id="downloadAnswers">답변 MD 다운로드</button><button type="button" data-act="print">인쇄 / PDF</button></div>'
            '<p id="status" role="status" aria-live="polite"></p><textarea id="output" readonly aria-label="전체 답변 미리보기"></textarea>'
            '<span class="small">미응답은 승인으로 처리하지 않습니다.</span></article>')
    return _document('결정 질문 · ' + title, (project, 'DECISION QUESTIONS'), [], hero + form,
                     dict(markdown='', name=name, title=title, questions=[dict(question=item['question']) for item in questions]), [QUESTION_SCRIPT])
