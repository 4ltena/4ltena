#!/usr/bin/env python3
"""README の画像（assets/ の生成分）と、README.md の目印の間を、公開データから作り直す。

使い方：python3 readme/build.py [--data DIR]
  --data DIR  取得の代わりに DIR の github.json・timeline.md・en.js を使う（手元での確認用）
Actions では GITHUB_TOKEN を API に付ける。言語の割合は GraphQL なのでトークンが要る。
手元で個人のトークンを使わないこと（非公開のリポジトリが数に混ざる）。

Python の標準ライブラリだけで動く。字は readme/glyphs.json の輪郭（Geist・Geist Mono、OFL）を埋め込む。
画像はすべて一時フォルダーに作り、確認が全部通ってから入れ替える。途中で止まれば何も変えない。
"""
import argparse, html, json, os, re, shutil, subprocess, sys, tempfile, unicodedata
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(ROOT, 'readme')
ASSETS = os.path.join(ROOT, 'assets')
USER = '4ltena'
OWNERS = [USER, 'Altena-Works']  # 自分の持ち物（OSS 貢献から除き、Stars・リポジトリを数える）
OSS_MIN_STARS = 100              # OSS 貢献の対象：他者が持つ、star が 100 以上の公開リポジトリ
TIMELINE_MD = 'https://altena.me/portfolio/timeline.md'
TIMELINE_URL = 'https://altena.me/portfolio/timeline.html'
EN_JS = 'https://altena.me/portfolio/assets/site/en.js'
MAX_BYTES = 60_000
GENERATED = re.compile(r'^(github|timeline|skills|projects|altenaworks|series-.+|tile-.+|oss|oss-.+)-(dark|light)\.svg$')
W = 840  # SVG の幅。スマホ（約 340px）で 0.4 倍になるので、字は 26 以上にする

THEMES = {
    'dark': dict(paper='#090d0e', card='#141819', muted='#202526', fg='#ebeff0', label='#cdd2d3', sub='#b1b5b6',
                 subtle='#95999a', line='#212526', strong='#2b3031', accent='#90d7e2'),
    'light': dict(paper='#f4f7f7', card='#f4f7f7', muted='#e4e9ea', fg='#151c1d', label='#4d5455', sub='#4d5455',
                  subtle='#606667', line='#dcdede', strong='#c8cbcb', accent='#176a76'),
}
# 経歴の英語名：資格は altena.me の英語版（en.js の CERT）、学校とコンテストはここ
EVENT_EN = {'入学': 'Started at KOSEN', '第二学年進学': 'Started 2nd year', '第三学年進学': 'Started 3rd year',
            '第四学年進学': 'Started 4th year', '第2回 さくらのAIハッカソン with Kloud 最優秀賞': 'Grand Prize, 2nd Sakura AI Hackathon with Kloud'}
# 外から来る文字（OSS の説明・PR の題）で字形のない記号の置き換え
SUBST = {'‘': "'", '’': "'", '“': '"', '”': '"', '–': '-', '—': '-', '…': '...', ' ': ' '}

GLYPHS = json.load(open(os.path.join(HERE, 'glyphs.json'), encoding='utf-8'))
CONTENT = json.load(open(os.path.join(HERE, 'content.json'), encoding='utf-8'))
GH = TL = CERT_EN = None  # load() で入れる


class Stop(Exception):
    """作り直しを止める（何も書き換えない）"""


# ---- 取得 ----
def get(url, body=None):
    """curl で読む。3 回までやり直す。トークンは引数に出さず、標準入力の設定で渡す"""
    cmd = ['curl', '-sSfL', '-m', '30', '--retry', '3', '--retry-delay', '5', '--retry-all-errors', '-K', '-']
    conf = ''
    if url.startswith('https://api.github.com/'):
        conf += 'header = "Accept: application/vnd.github+json"\n'
        if os.environ.get('GITHUB_TOKEN'):
            conf += f'header = "Authorization: Bearer {os.environ["GITHUB_TOKEN"]}"\n'
    if body is not None:
        cmd += ['-H', 'Content-Type: application/json', '--data-binary', json.dumps(body)]
    r = subprocess.run(cmd + [url], input=conf, capture_output=True, text=True)
    if r.returncode:
        raise Stop(f'取得できませんでした: {url}（{r.stderr.strip()}）')
    return r.stdout


def api(path):
    return json.loads(get('https://api.github.com/' + path))


def graphql(query, **variables):
    if not os.environ.get('GITHUB_TOKEN'):
        raise Stop('言語の割合には GITHUB_TOKEN が要ります（手元では --data を使う）')
    res = json.loads(get('https://api.github.com/graphql', dict(query=query, variables=variables)))
    if res.get('errors'):  # GraphQL は失敗しても HTTP 200 で返る
        raise Stop(f'GraphQL の失敗: {res["errors"]}')
    return res['data']


def contributions():
    """プロフィールの貢献カレンダー（日ごとの数。プロフィールに出ている数と同じ）"""
    page = get(f'https://github.com/users/{USER}/contributions')
    dates = {v: k for k, v in re.findall(r'data-date="(\d{4}-\d{2}-\d{2})" id="(contribution-day-component-\d+-\d+)"', page)}
    days = {}
    for target, text in re.findall(r'<tool-tip[^>]*for="(contribution-day-component-\d+-\d+)"[^>]*>([^<]*)</tool-tip>', page):
        m = re.match(r'([\d,]+) contributions?', text)
        days[dates[target]] = int(m[1].replace(',', '')) if m else 0
    if not days:
        raise Stop('貢献のカレンダーを読めませんでした（ページの作りが変わった可能性）')
    return dict(sorted(days.items()))


def languages():
    """コミットの多い言語の上位 5（今までの統計カードと同じ定義：年ごとに 100 リポジトリまで、全期間を足す）"""
    years = graphql('query($login:String!){user(login:$login){contributionsCollection{contributionYears}}}', login=USER)
    q = ('query($login:String!,$from:DateTime,$to:DateTime){user(login:$login){contributionsCollection(from:$from,to:$to){'
         'commitContributionsByRepository(maxRepositories:100){repository{primaryLanguage{name}}contributions{totalCount}}}}}')
    count = {}
    for y in years['user']['contributionsCollection']['contributionYears']:
        data = graphql(q, login=USER, **{'from': f'{y}-01-01T00:00:00Z', 'to': f'{y}-12-31T23:59:59Z'})
        for n in data['user']['contributionsCollection']['commitContributionsByRepository']:
            lang = n['repository']['primaryLanguage']
            if lang: count[lang['name']] = count.get(lang['name'], 0) + n['contributions']['totalCount']
    top = sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    if not top:
        raise Stop('言語の割合を出せませんでした')
    total = sum(v for _, v in top)
    return [dict(name=k, share=round(v / total, 4)) for k, v in top]


def search_count(q):
    return api('search/issues?per_page=1&q=' + q.replace(' ', '+'))['total_count']


def stats():
    """Stats の内訳。どれも公開のリポジトリだけ"""
    pr, merged, pr_open = (search_count(f'author:{USER} type:pr'), search_count(f'author:{USER} type:pr is:merged'),
                           search_count(f'author:{USER} type:pr is:open'))
    iss, iss_open = search_count(f'author:{USER} type:issue'), search_count(f'author:{USER} type:issue is:open')
    commits = api(f'search/commits?per_page=1&q=author:{USER}')['total_count']
    commits_own = api(f'search/commits?per_page=1&q=author:{USER}+' + '+'.join(f'user:{o}' for o in OWNERS))['total_count']
    repos = []
    for o in OWNERS:
        kind = 'users' if o == USER else 'orgs'
        repos += [dict(owner=o, name=r['name'], stars=r['stargazers_count'])
                  for r in api(f'{kind}/{o}/repos?per_page=100&type=owner') if not r['fork'] and not r['private']]
    stars = sorted([r for r in repos if r['stars']], key=lambda r: (-r['stars'], r['name']))
    return dict(
        commits=dict(total=commits, parts=[['Own repos', commits_own], ['Other repos', commits - commits_own]]),
        prs=dict(total=pr, parts=[['Merged', merged], ['Open', pr_open], ['Closed', pr - merged - pr_open]]),
        issues=dict(total=iss, parts=[['Closed', iss - iss_open], ['Open', iss_open]]),
        # 同じ名前のリポジトリが両方の持ち主にあるときは、持ち主を付けて見分ける
        stars=dict(total=sum(r['stars'] for r in stars),
                   parts=[[r['name'] if sum(x['name'] == r['name'] for x in stars) == 1 else f"{r['owner']}/{r['name']}", r['stars']] for r in stars]),
        repos=dict(total=len(repos), parts=[[o, sum(1 for r in repos if r['owner'] == o)] for o in OWNERS]),
    )


def oss():
    """OSS 貢献：他者の公開リポジトリ（star が OSS_MIN_STARS 以上）で merge された自分の PR"""
    q = f'author:{USER} type:pr is:merged ' + ' '.join(f'-user:{o}' for o in OWNERS)
    out = {}
    for it in api('search/issues?per_page=100&sort=created&q=' + q.replace(' ', '+'))['items']:
        full = it['repository_url'].split('/repos/')[1]
        if full not in out:
            r = api('repos/' + full)
            if r.get('private'): continue
            out[full] = dict(repo=full, url=r['html_url'], stars=r['stargazers_count'], desc=r['description'] or '', prs=[])
        out[full]['prs'].append(dict(number=it['number'], title=it['title'], url=it['html_url'], merged=it['pull_request']['merged_at'][:10]))
    return sorted([v for v in out.values() if v['stars'] >= OSS_MIN_STARS], key=lambda v: -v['stars'])


def load(data_dir):
    """GH（GitHub の数字）・TL（経歴）・CERT_EN（資格の英語名）を入れる"""
    global GH, TL, CERT_EN
    if data_dir:
        GH = json.load(open(os.path.join(data_dir, 'github.json'), encoding='utf-8'))
        GH = dict(user=GH['user'], days=GH['days'], total=GH['total'], languages=GH['languages'], stats2=GH['stats2'], oss=GH['oss'])
        tl, en = (open(os.path.join(data_dir, f), encoding='utf-8').read() for f in ('timeline.md', 'en.js'))
    else:
        days = contributions()
        GH = dict(user=USER, days=days, total=sum(days.values()), languages=languages(), stats2=stats(), oss=oss())
        tl, en = get(TIMELINE_MD), get(EN_JS)
    TL = []
    for line in tl.splitlines():
        m = re.match(r'- (\d{4})/(\d{2})/(\d{2}) — (.+) \((\w+)\)$', line.strip())
        if m: TL.append((int(m[1]), int(m[2]), f'{m[1]}/{m[2]}/{m[3]}', m[4], m[5]))
    if not TL:
        raise Stop('経歴を読めませんでした')
    try:
        CERT_EN = dict(re.findall(r"^\s*'([^']+)': '([^']+)',$", en.split('const CERT = {')[1].split('};')[0], re.M))
    except IndexError:
        raise Stop('資格の英語名（en.js の CERT）を読めませんでした')


def en_name(n):
    """経歴の名前の英語。訳がなければ止める（日本語のまま画像に出さない）"""
    if n in EVENT_EN: return EVENT_EN[n]
    if n in CERT_EN: return CERT_EN[n]
    if not re.search(r'[　-鿿]', n): return n
    raise Stop(f'英語の名前がない経歴: {n}（altena.me の en.js か readme/build.py の EVENT_EN に足す）')


def fit(text):
    """外から来る文字を、字形のある字だけにする。(整えた文字列, 字形のない字を落としたか)"""
    out, lost = [], False
    for ch in unicodedata.normalize('NFKC', text):
        if ch in GLYPHS['sans/400']: out.append(ch)
        elif ch in SUBST: out.append(SUBST[ch])
        elif unicodedata.category(ch) in ('So', 'Sk', 'Cf', 'Mn', 'Me', 'Cs', 'Co'): pass  # 絵文字や結合用の印は消す
        else: lost = True
    return re.sub(r'\s+', ' ', ''.join(out)).strip(), lost


def plural(n, one, many=None):
    return f'{n:,} {one if n == 1 else many or one + "s"}'


# ---- SVG ----
def mix(a, b, t):
    a, b = [int(a[i:i + 2], 16) for i in (1, 3, 5)], [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(x + (y - x) * t):02x}' for x, y in zip(a, b))


class Svg:
    def __init__(s, h, theme, label, w=W):
        s.h, s.w, s.c, s.label = h, w, (THEMES[theme] if isinstance(theme, str) else theme), label
        s.defs, s.body, s.css, s.motion = {}, [], [], []

    def _g(s, ch, fam, wt):
        k = (ch, fam, wt)
        if k not in s.defs:
            g = GLYPHS[f'{fam}/{wt}'].get(ch)
            if g is None:
                raise Stop(f'字形のない字: {ch!r}（{fam} {wt}）')
            s.defs[k] = (f'g{len(s.defs)}', g[0], g[1])
        return s.defs[k]

    def width(s, text, size, fam='sans', wt=400, ls=0):
        return sum(s._g(ch, fam, wt)[2] + ls * 1000 for ch in text) * size / 1000

    def text(s, text, x, y, size, fill, fam='sans', wt=400, ls=0, anchor='start'):
        if anchor == 'end': x -= s.width(text, size, fam, wt, ls)
        uses, cx = [], 0.0
        for ch in text:
            gid, d, adv = s._g(ch, fam, wt)
            if d: uses.append(f'<use href="#{gid}" x="{cx:.0f}"/>')
            cx += adv + ls * 1000
        s.body.append(f'<g fill="{fill}" transform="translate({x:.1f} {y:.1f}) scale({size / 1000:g})">{"".join(uses)}</g>')
        return x + cx * size / 1000

    def add(s, *parts): s.body.extend(parts)

    def svg(s):
        defs = ''.join(f'<path id="{gid}" d="{d}"/>' for gid, d, _ in s.defs.values() if d)
        css = ''.join(s.css)
        if s.motion: css += '@media (prefers-reduced-motion:no-preference){' + ''.join(s.motion) + '}'
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{s.w}" height="{s.h}" viewBox="0 0 {s.w} {s.h}" role="img" aria-label="{html.escape(s.label)}">'
                + (f'<style>{css}</style>' if css else '') + f'<defs>{defs}</defs>' + ''.join(s.body) + '</svg>\n')


def panel(s, color):
    s.add(f'<rect width="{s.w}" height="{s.h}" rx="2" fill="{color}"/>')


def band(theme, kind):
    """帯の色。dark はサイトのダーク（黒と濃い灰の帯）、light はサイトの明るい帯（明るい地と灰の帯）"""
    if theme == 'dark':
        if kind == 'graphite':
            return THEMES['dark'] | dict(paper='#1a1f20', card='#23292a', muted='#2e3435', line=mix('#1a1f20', '#ffffff', .1), strong=mix('#1a1f20', '#ffffff', .16))
        return THEMES['dark']
    if kind == 'graphite':
        return THEMES['light'] | dict(paper='#dfe4e5', card='#edf1f2', muted='#d1d7d8', line=mix('#dfe4e5', '#000000', .12), strong=mix('#dfe4e5', '#000000', .2))
    return THEMES['light']


def sec_head(s, y, title, meta=None):
    """節の見出し（大きい題・右に補い・下に罫線）。罫線の位置を返す"""
    c = s.c
    s.text(title, 32, y + 44, 44, c['fg'], wt=500, ls=-.03)
    if meta: s.text(meta, s.w - 32, y + 44, 26, c['subtle'], anchor='end')
    s.add(f'<rect x="32" y="{y + 72}" width="{s.w - 64}" height="1" fill="{c["strong"]}"/>')
    return y + 72


def sub_head(s, y, title, value=None, rule=True):
    c = s.c
    if rule: s.add(f'<rect x="32" y="{y - 44}" width="{W - 64}" height="1" fill="{c["line"]}"/>')
    s.text(title, 32, y, 28, c['label'])
    if value: s.text(value, W - 32, y, 28, c['fg'], wt=500, anchor='end')


def band_head(theme, title, meta=None):
    s = Svg(132, band(theme, 'paper'), title); panel(s, s.c['paper'])
    sec_head(s, 40, title, meta)
    return s


def wrap(s, text, size, maxw, sep=', '):
    """英字の並びを sep で区切って maxw に収まるよう行に分ける"""
    lines, cur = [], ''
    for part in text.split(sep):
        nxt = cur + sep + part if cur else part
        if cur and s.width(nxt, size) > maxw: lines.append(cur + sep.rstrip()); cur = part
        else: cur = nxt
    return lines + [cur]


# GitHub の区画
def draw_contrib(s, top, hmax=124, anim=False):
    """週ごとの貢献数の棒を top から描き、月の数字の下端を返す。anim なら左から順に下から伸びる"""
    c = s.c; days = list(GH['days'].items())
    weeks = [days[i:i + 7] for i in range(0, len(days), 7)]
    sums = [sum(n for _, n in w) for w in weeks]
    pitch, bw, base = (W - 64) / len(weeks), 9, top + hmax
    s.add(f'<rect x="32" y="{base}" width="{W - 64}" height="1" fill="{c["line"]}"/>')
    tone = mix(c['muted'], c['accent'], .65)
    for i, n in enumerate(sums):
        if n:
            h = max(2, hmax * n / max(sums))
            a = f' class="gy" style="animation-delay:{i * .012:.3f}s"' if anim else ''
            s.add(f'<rect{a} x="{32 + i * pitch + (pitch - bw) / 2:.1f}" y="{base - h:.1f}" width="{bw}" height="{h:.1f}" fill="{tone}"/>')
    prev = None
    for i, w in enumerate(weeks):
        m = int(w[0][0][5:7])
        if prev is not None and m != prev:
            s.text(str(m), 32 + i * pitch + (pitch - s.width(str(m), 26, 'mono')) / 2, base + 40, 26, c['subtle'], fam='mono')
        prev = m
    return base + 40


def lang_tones(c, dark):
    return [c['accent']] + (['#b1b5b6', '#8a8f90', '#656a6b', '#454a4b'] if dark else ['#4d5455', '#737a7b', '#9ba1a2', '#c1c6c7'])


def stack_bar(s, y, shares, tones, t0=None):
    """割合の帯（左から順に積む）。t0 があれば、その時刻から左から順に伸びる"""
    x = 32.0
    for i, (v, t) in enumerate(zip(shares, tones)):
        w = (W - 64) * v
        a = f' class="gx" style="animation-delay:{t0 + i * .08:.2f}s"' if t0 is not None else ''
        s.add(f'<rect{a} x="{x:.1f}" y="{y}" width="{max(w - 2, 2):.1f}" height="12" fill="{t}"/>'); x += w


def draw_langs(s, y, dark, t0=None):
    """言語：y に 1 本の帯、その下に 2 列の一覧（1 位だけ差し色）。一覧の下端を返す"""
    c = s.c; langs, tones = GH['languages'], lang_tones(s.c, dark)
    stack_bar(s, y, [l['share'] for l in langs], tones, t0)
    for i, (l, t) in enumerate(zip(langs, tones)):
        col, row = i // 3, i % 3
        x0, x1, ry = 32 + col * 408, 32 + col * 408 + 368, y + 40 + row * 48
        if row: s.add(f'<rect x="{x0}" y="{ry}" width="368" height="1" fill="{c["line"]}"/>')
        s.add(f'<rect x="{x0}" y="{ry + 16}" width="16" height="16" fill="{t}"/>')
        s.text(l['name'], x0 + 30, ry + 34, 28, c['fg'])
        s.text(f"{l['share'] * 100:.1f}%", x1, ry + 34, 28, c['label'], fam='mono', anchor='end')
    return y + 40 + 3 * 48


def stats_rows():
    S = GH['stats2']
    return [('Commits', S['commits']), ('Pull requests', S['prs']), ('Issues', S['issues']), ('Stars', S['stars']), ('Repositories', S['repos'])]


def fold(parts, n=3):
    """内訳が多いときは上位 n 件と「ほか」にまとめる"""
    return parts if len(parts) <= n + 1 else parts[:n] + [[f'{len(parts) - n} others', sum(v for _, v in parts[n:])]]


def draw_stats(s, y, dark, t0=None):
    """Stats のグラフ：項目ごとに、題と合計、内訳の帯、色の見本つきの内訳。下端を返す"""
    c = s.c; tones = lang_tones(c, dark)
    for i, (label, d) in enumerate(stats_rows()):
        parts = fold(d['parts'])
        if i: s.add(f'<rect x="32" y="{y}" width="{W - 64}" height="1" fill="{c["line"]}"/>')
        s.text(label, 32, y + 52, 28, c['label'])
        s.text(f"{d['total']:,}", W - 32, y + 56, 40, c['fg'], fam='mono', anchor='end')
        if d['total']:  # 0 件なら帯は描かない
            stack_bar(s, y + 80, [v / d['total'] for _, v in parts], tones, None if t0 is None else t0 + i * .15)
        x, ly = 32.0, y + 80 + 12 + 40
        for (name, v), t in zip(parts, tones):
            num = f'{v:,}'
            w = 24 + s.width(name, 26) + 10 + s.width(num, 26, 'mono')
            if x > 32 and x + w > W - 32: x, ly = 32.0, ly + 40
            s.add(f'<rect x="{x:.0f}" y="{ly - 18}" width="14" height="14" fill="{t}"/>')
            s.text(name, x + 24, ly, 26, c['label'])
            s.text(num, x + 24 + s.width(name, 26) + 10, ly, 26, c['fg'], fam='mono')
            x += w + 32
        y = ly + 34
    return y


def alt_github():
    contrib = f"Contributions in the last year: {GH['total']:,}"
    langs = 'Top languages by commit: ' + ', '.join(f"{l['name']} {l['share'] * 100:.1f}%" for l in GH['languages'])
    st = 'Stats: ' + '; '.join(f"{label} {d['total']:,} (" + ', '.join(f'{n} {v:,}' for n, v in fold(d['parts'])) + ')' for label, d in stats_rows())
    return contrib, langs, st


GROW = ('@keyframes gy{from{transform:scaleY(0)}}@keyframes gx{from{transform:scaleX(0)}}'
        '.gy{transform-box:fill-box;transform-origin:50% 100%;animation:gy .5s cubic-bezier(.2,0,0,1) both}'
        '.gx{transform-box:fill-box;transform-origin:0 50%;animation:gx .45s cubic-bezier(.2,0,0,1) both}')


def band_github(theme):
    """GitHub の区画。最初の表示で、貢献の棒が左から、言語と Stats の帯が上から順に伸びる"""
    s = Svg(3000, band(theme, 'paper'), ' / '.join(alt_github())); panel(s, s.c['paper'])  # 高さは最後に決める（地は大きめに敷いて切る）
    dark = theme == 'dark'
    sec_head(s, 40, 'GitHub', '@' + USER)
    sub_head(s, 176, 'Contributions in the last year', f"{GH['total']:,}", rule=False)
    y = draw_contrib(s, 204, hmax=120, anim=True)
    sub_head(s, y + 76, 'Top languages by commit')
    y = draw_langs(s, y + 104, dark, t0=.75)
    sub_head(s, y + 76, 'Stats')
    y = draw_stats(s, y + 92, dark, t0=1.2)
    s.h = y + 24
    s.motion.append(GROW)
    return s


# Projects
AW_MARK = '<path d="M5.5 48 19.5 20" clip-path="url(#aw-cut)"/><path d="M12.5 34H20"/><path d="M26 24V42H36"/><path d="M36 18H46V36"/><path d="M52 18H60"/>'


def alt_of(it):
    return f"{it['name']} — " + ', '.join(x for x in (it['category'], it['label'], it['lang']) if x)  # 画像に出ている字だけ


def tile(theme, it, w, h, side=None, cover=None):
    """作品タイル。地に名前をごく薄く大きく置き、右へはみ出させる。
    左上に版や状態（live なら差し色の点）、右上に言語、左下に分野と名前。
    side が left / right のときは、2 枚を隙間なく並べるので、内側に 4 ずつの溝を画像の中に取る"""
    c = band(theme, 'paper'); s = Svg(h, c, alt_of(it), w=w)
    x0, x1 = (0, w - 4) if side == 'left' else (4, w) if side == 'right' else (0, w)
    s.add(f'<clipPath id="cv"><rect x="{x0}" width="{x1 - x0}" height="{h}" rx="2"/></clipPath>'
          f'<rect x="{x0}" width="{x1 - x0}" height="{h}" rx="2" fill="{c["card"]}"/><g clip-path="url(#cv)">')
    cv, cs = cover or it['name'], h * .62
    # 左から 3 割の位置に置く。短い名前で右の端に届かないときは、右へ寄せて最後の字を端で切る
    cx = max(x0 + (x1 - x0) * .3, x1 + cs * .3 - s.width(cv, cs, wt=500, ls=-.04))
    s.text(cv, cx, h * .58, cs, mix(c['card'], c['fg'], .07), wt=500, ls=-.04)
    s.add('</g>')
    x = x0 + 28
    if it.get('live'):
        s.add(f'<circle cx="{x0 + 33}" cy="{48 - 9}" r="5" fill="{c["accent"]}"/>'); x = x0 + 46
    if it['label']: s.text(it['label'], x, 48, 26, c['label'], fam='mono' if re.match(r'v\d', it['label']) else 'sans')
    if it['lang']: s.text(it['lang'], x1 - 28, 48, 26, c['subtle'], fam='mono', anchor='end')
    big = x1 - x0 > 500
    s.text(it['category'], x0 + 28, h - 28 - (60 if big else 48), 26, c['label'])
    size = 56 if big else 40
    size = min(size, (x1 - x0 - 56) / (s.width(it['name'], 1000, wt=500, ls=-.02) / 1000))  # 長い名前は枠に収まる大きさまで縮める
    s.text(it['name'], x0 + 28, h - 28, size, c['fg'], wt=500, ls=-.02)
    return s


def aw_head(theme):
    """Altena Works の見出し：Altena Works の印・名前・サイトへの矢印"""
    c = band(theme, 'paper'); s = Svg(120, c, 'Altena Works — altenaworks.dev'); panel(s, c['paper'])
    s.add(f'<svg x="28" y="30" width="52" height="52" viewBox="0 0 64 64"><clipPath id="aw-cut"><rect y="24" width="64" height="20"/></clipPath>'
          f'<g fill="none" stroke="{c["fg"]}" stroke-width="4">{AW_MARK}</g></svg>')
    s.text('Altena Works', 92, 72, 36, c['fg'], wt=500, ls=-.02)
    ax, ay = W - 32 - 12, 72 - 15
    s.add(f'<path d="M{ax} {ay + 12}L{ax + 12} {ay}M{ax + 3} {ay}H{ax + 12}V{ay + 9}" fill="none" stroke="{c["subtle"]}" stroke-width="2.2"/>')
    s.text('altenaworks.dev', ax - 10, 72, 26, c['subtle'], anchor='end')
    s.add(f'<rect x="32" y="100" width="{W - 64}" height="1" fill="{c["strong"]}"/>')
    return s


def series_head(theme, se):
    """シリーズの見出し：名前・件数・説明（メンバーのタイルが下に続く）"""
    c = band(theme, 'paper'); probe = Svg(1, c, '')
    lines = wrap(probe, se['desc'], 26, W - 56, ' ')
    s = Svg(96 + len(lines) * 38 + 24, c, f"{se['name']} series ({plural(len(se['members']), 'project')}): {se['desc']}")
    s.add(f'<rect width="{W}" height="{s.h}" rx="2" fill="{c["card"]}"/>')
    s.text(f"{se['name']} series", 28, 70, 44, c['fg'], wt=500, ls=-.03)
    s.text(plural(len(se['members']), 'project'), W - 28, 70, 26, c['subtle'], anchor='end')
    for i, t in enumerate(lines): s.text(t, 28, 116 + i * 38, 26, c['label'])
    return s


def grid(items):
    """2 枚ずつ（left / right）。奇数なら最後の 1 枚を全幅"""
    out = []
    for i, it in enumerate(items):
        if len(items) % 2 and i == len(items) - 1: out.append((it, None))
        else: out.append((it, 'left' if i % 2 == 0 else 'right'))
    return out


def slug(name): return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')


def project_count():
    aw = CONTENT['altenaWorks']
    return 1 + len(aw['projects']) + sum(len(se['members']) for se in aw['series'])


# OSS Contributions
def oss_list():
    """表示に使う形：説明は字形のない字が残れば出さない、題はその字を除く"""
    out = []
    for r in GH['oss']:
        desc, lost = fit(r['desc'])
        prs = [dict(p, title=fit(p['title'])[0]) for p in r['prs']]
        out.append(dict(r, desc='' if lost else desc, prs=prs))
    return out


def oss_meta(rs):
    return plural(sum(len(r['prs']) for r in rs), 'merged PR')


def oss_link(r):
    return r['prs'][0]['url'] if len(r['prs']) == 1 else f"{r['url']}/pulls?q=is%3Apr+author%3A{USER}+is%3Amerged"


def oss_alt(r):
    prs = '; '.join(f"#{p['number']} {p['title']} ({p['merged']})".replace('  ', ' ') for p in r['prs'])
    desc = f" {r['desc']}" if r['desc'] else ''
    return f"{r['repo']} ({plural(r['stars'], 'star')}):{desc} Merged {'PR' if len(r['prs']) == 1 else 'PRs'}: {prs}"


def oss_card(theme, r):
    """OSS 貢献の 1 リポジトリ：名前と star の数、説明、merge された PR（番号・題・日付）"""
    c = band(theme, 'paper'); probe = Svg(1, c, '')
    desc = wrap(probe, r['desc'], 26, W - 56, ' ') if r['desc'] else []
    rows = [(p, wrap(probe, p['title'], 28, W - 28 - 116 - 180, ' ') if p['title'] else []) for p in r['prs']]
    gap = 16 if desc else 0  # 題と説明の間
    h = 64 + gap + len(desc) * 38 + 40 + sum(max(len(t), 1) * 40 + 32 for _, t in rows) + 8
    s = Svg(h, c, oss_alt(r))
    s.add(f'<rect width="{W}" height="{h}" rx="2" fill="{c["card"]}"/>')
    s.text(r['repo'], 28, 62, 34, c['fg'], wt=500, ls=-.02)
    s.text(f"{r['stars']:,}", W - 28, 62, 28, c['fg'], fam='mono', anchor='end')
    s.text('Stars', W - 28 - s.width(f"{r['stars']:,}", 28, 'mono') - 10, 62, 26, c['subtle'], anchor='end')
    y = 62 + gap
    for t in desc: y += 38; s.text(t, 28, y, 26, c['label'])
    y += 28
    for p, title in rows:
        s.add(f'<rect x="28" y="{y}" width="{W - 56}" height="1" fill="{c["line"]}"/>')
        s.text(f"#{p['number']}", 28, y + 44, 26, c['subtle'], fam='mono')
        for j, t in enumerate(title): s.text(t, 144, y + 44 + j * 40, 28, c['fg'])
        s.text(p['merged'], W - 28, y + 44, 26, c['subtle'], fam='mono', anchor='end')
        y += max(len(title), 1) * 40 + 32
    return s


# Skills と Timeline
def band_skills(theme):
    c = band(theme, 'graphite'); skills = CONTENT['skills']
    probe = Svg(1, c, ''); rows = []
    for k, v in skills:
        rows.append((wrap(probe, k, 26, 240, ' '), wrap(probe, v, 28, 500)))
    h = 112 + sum(max(len(a), len(b)) * 42 + 30 for a, b in rows) + 40
    s = Svg(h, c, 'Skills: ' + ' / '.join(f'{k}: {v}' for k, v in skills)); panel(s, c['paper'])
    y = sec_head(s, 40, 'Skills')
    for i, (lab, val) in enumerate(rows):
        if i: s.add(f'<rect x="32" y="{y}" width="{W - 64}" height="1" fill="{c["line"]}"/>')
        for j, t in enumerate(lab): s.text(t, 32, y + 46 + j * 42, 26, c['label'])
        for j, t in enumerate(val): s.text(t, 308, y + 46 + j * 42, 28, c['fg'])
        y += max(len(lab), len(val)) * 42 + 30
    return s


def draw_heatmap(s, y0):
    """年×月の濃淡を y0 から描き、凡例の下端を返す"""
    c = s.c; years = sorted({r[0] for r in TL}, reverse=True)
    count = {}
    for y, m, *_ in TL: count[(y, m)] = count.get((y, m), 0) + 1
    lv = [c['muted'], mix(c['muted'], c['accent'], .35), mix(c['muted'], c['accent'], .65), c['accent']]
    x0, pitch, cw, ch = 132, 49.5, 43, 38
    for m in range(1, 13): s.text(str(m), x0 + (m - 1) * pitch + cw / 2 - s.width(str(m), 26, 'mono') / 2, y0 + 72, 26, c['subtle'], fam='mono')
    for i, y in enumerate(years):
        top = y0 + 96 + i * 52
        s.text(str(y), 32, top + 29, 28, c['label'], fam='mono')
        for m in range(1, 13):
            s.add(f'<rect x="{x0 + (m - 1) * pitch:.1f}" y="{top}" width="{cw}" height="{ch}" rx="2" fill="{lv[min(count.get((y, m), 0), 3)]}"/>')
        n = sum(v for (yy, _), v in count.items() if yy == y)
        s.text(str(n), W - 32, top + 29, 28, c['fg'], fam='mono', anchor='end')
    ly = y0 + 96 + len(years) * 52 + 36
    x = W - 32 - s.width('More', 26)
    s.text('More', x, ly + 18, 26, c['subtle'])
    for k in range(3, -1, -1):
        x -= 8 + 22; s.add(f'<rect x="{x:.1f}" y="{ly}" width="22" height="22" rx="2" fill="{lv[k]}"/>')
    s.text('Less', x - 8 - s.width('Less', 26), ly + 18, 26, c['subtle'])
    return ly + 22


def band_timeline(theme):
    """Timeline：年×月の濃淡と最新 6 件（名前は英語、長い名前は折り返す）"""
    rows = [(d.replace('/', '-'), en_name(n)) for _, _, d, n, _ in TL]; c = band(theme, 'paper')
    entries = plural(len(rows), 'entry', 'entries')
    s = Svg(3000, c, f'Timeline: {entries}. Latest: ' + '; '.join(f'{d} {n}' for d, n in rows[:6])); panel(s, c['paper'])
    y = sec_head(s, 40, 'Timeline', entries)
    y = draw_heatmap(s, y + 4)
    y += 96
    s.text('Latest', 32, y, 26, c['label'])
    y += 24
    for d, n in rows[:6]:
        s.add(f'<rect x="32" y="{y}" width="{W - 64}" height="1" fill="{c["line"]}"/>')
        s.text(d, 32, y + 38, 26, c['subtle'], fam='mono')
        lines = wrap(s, n, 28, W - 32 - 232, ' ')
        for j, t in enumerate(lines): s.text(t, 232, y + 38 + j * 40, 28, c['fg'])
        y += 56 + (len(lines) - 1) * 40
    s.add(f'<rect x="32" y="{y}" width="{W - 64}" height="1" fill="{c["line"]}"/>')
    s.h = y + 48
    return s


# ---- まとめて作る ----
def images():
    """{ファイル名: SVG の文字列}"""
    out, aw, rs = {}, CONTENT['altenaWorks'], oss_list()
    for t in THEMES:
        out[f'github-{t}.svg'] = band_github(t)
        out[f'projects-{t}.svg'] = band_head(t, 'Projects', plural(project_count(), 'project'))
        out[f"tile-{slug(CONTENT['featured']['name'])}-{t}.svg"] = tile(t, CONTENT['featured'], W, 360)
        out[f'altenaworks-{t}.svg'] = aw_head(t)
        for se in aw['series']:
            out[f"series-{slug(se['name'])}-{t}.svg"] = series_head(t, se)
        # シリーズの作品は、地の大きな名前からシリーズ名を外す（combu-corpus → corpus）
        for group, pre in [(aw['projects'], None)] + [(se['members'], se['name']) for se in aw['series']]:
            for it, side in grid(group):
                cover = re.sub(f'^{re.escape(pre)}[-_ ]?', '', it['name'], flags=re.I) if pre else None
                out[f"tile-{slug(it['name'])}-{t}.svg"] = tile(t, it, 420 if side else W, 264 if side else 300, side, cover)
        if rs:
            out[f'oss-{t}.svg'] = band_head(t, 'OSS Contributions', oss_meta(rs))
            for r in rs: out[f"oss-{slug(r['repo'])}-{t}.svg"] = oss_card(t, r)
        out[f'skills-{t}.svg'] = band_skills(t)
        out[f'timeline-{t}.svg'] = band_timeline(t)
    return {k: v.svg() for k, v in out.items()}


def pic(base, alt, href=None, width='100%'):
    p = (f'<picture><source media="(prefers-color-scheme: dark)" srcset="assets/{base}-dark.svg">'
         f'<img src="assets/{base}-light.svg" width="{width}" alt="{html.escape(alt)}"></picture>')
    return f'<a href="{href}">{p}</a>' if href else p


def blocks():
    """README.md の目印の間に入れる部分"""
    aw, rs = CONTENT['altenaWorks'], oss_list()
    tpic = lambda it, side: pic('tile-' + slug(it['name']), alt_of(it), it['url'], width='50%' if side else '100%')
    # 2 枚ずつ隙間なく（空白を入れると 50% + 50% を超えて折り返す）。溝はタイルの画像の中にある
    tiles = lambda items: ''.join(tpic(it, side) for it, side in grid(items))
    series = '\n\n'.join(pic('series-' + slug(se['name']), f"{se['name']} series: {se['desc']}", se.get('url')) + '\n' + tiles(se['members'])
                         for se in aw['series'])
    projects = (f"{pic('projects', 'Projects')}\n{tpic(CONTENT['featured'], None)}\n\n"
                f"{pic('altenaworks', 'Altena Works', aw['url'])}\n{tiles(aw['projects'])}\n\n{series}")
    oss = '' if not rs else (pic('oss', f'OSS Contributions — {oss_meta(rs)}') + '\n'
                             + '\n'.join(pic('oss-' + slug(r['repo']), oss_alt(r), oss_link(r)) for r in rs))
    return dict(
        github=pic('github', 'GitHub — ' + ' / '.join(alt_github())),
        projects=projects,
        oss=oss,
        skills=pic('skills', 'Skills — ' + ' / '.join(f'{k}: {v}' for k, v in CONTENT['skills'])),
        timeline=pic('timeline', 'Timeline — ' + plural(len(TL), 'entry', 'entries'), TIMELINE_URL),
    )


def fill(readme, parts):
    for name, body in parts.items():
        pat = re.compile(f'(<!-- {name}:start -->\n).*?(\n<!-- {name}:end -->)', re.S)
        if len(pat.findall(readme)) != 1:
            raise Stop(f'README.md に目印 <!-- {name}:start --> / <!-- {name}:end --> が 1 組ありません')
        readme = pat.sub(lambda m: m[1] + body + m[2], readme)
    return readme


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--data', help='取得の代わりに使う github.json・timeline.md・en.js のフォルダー')
    args = ap.parse_args()
    try:
        load(args.data)
        svgs = images()
        readme_path = os.path.join(ROOT, 'README.md')
        readme = fill(open(readme_path, encoding='utf-8').read(), blocks())
        for name, text in svgs.items():  # 書く前に全部確かめる
            if len(text.encode()) > MAX_BYTES: raise Stop(f'{name} が {MAX_BYTES:,} バイトを超えました')
            ET.fromstring(text)
    except Stop as e:
        sys.exit(f'止めました（何も変えていません）: {e}')
    # 一時フォルダーに書いてから入れ替える。生成分で今回作らなかったもの（OSS から外れたリポジトリなど）は消す
    os.makedirs(ASSETS, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in svgs.items():
            open(os.path.join(tmp, name), 'w', encoding='utf-8').write(text)
        for name in os.listdir(ASSETS):
            if GENERATED.match(name) and name not in svgs: os.remove(os.path.join(ASSETS, name))
        for name in svgs: shutil.copyfile(os.path.join(tmp, name), os.path.join(ASSETS, name))
    open(readme_path, 'w', encoding='utf-8').write(readme)
    print(f"画像 {len(svgs)} 枚（最大 {max(len(t.encode()) for t in svgs.values()):,} バイト）と README.md の生成部分を作りました")


if __name__ == '__main__':
    main()
