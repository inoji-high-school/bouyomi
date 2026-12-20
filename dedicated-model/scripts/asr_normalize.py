"""Conservative ASR v2 rules. Never use Whisper to supply text or kana."""
import re
import unicodedata
from pathlib import Path

from inventory import DATA, read
from lexicon import default_dictionary, registered
from prepare import difference, literal_reading, reading
from pronunciation import tokenizer

LOCAL_RULES = DATA / 'normalization.json'
POSTAL_CODE = read(LOCAL_RULES)['postal_code'] if LOCAL_RULES.is_file() else None
REVIEW_FILE = Path(__file__).with_name('asr_listening.json')
REVIEWS = read(REVIEW_FILE) if REVIEW_FILE.is_file() else {}
# Only use these recognizer variants inside the radio corpus. Dictionary
# headwords supply the pronunciation, including the program's ケレケレ.
GROUP = re.compile(
    r'ノッテイコールミー?|乗ってイコールミー|ニュアリーコールジョイ|'
    r'(?<![A-Za-z])not ?(?:colleme|leme)(?![A-Za-z])')
PROGRAM = re.compile(
    r'キレキレ(?=係|ポスター|の?過去[会回]|過ご回|第[0-9０-９]+回|公式|ステッカー|'
    r'名場面|を聞|が始ま|の情報解禁|のオリジナル猫|をよろしく)|'
    r'(?<=しおりの)キレキレ|(?<=詩織の)キレキレ|(?<=栞の)キレキレ')
NETWORK = re.compile(r'(?<![a-zA-Z0-9_])abs(?![a-zA-Z0-9_])')
SOCIAL = re.compile(r'(?<![a-zA-Z0-9_])[xX](?=に|で|の|を|が|と|っ|、|。|\s|$)')
DIGIT = ('ぜろ', 'いち', 'に', 'さん', 'よん', 'ご', 'ろく', 'なな', 'はち', 'きゅう')
DAYS = ('', 'ついたち', 'ふつか', 'みっか', 'よっか', 'いつか', 'むいか',
        'なのか', 'ようか', 'ここのか', 'とおか')
COUNTER = re.compile(r'(?<![0-9.])([0-9]+)(年生(?!ま)|年間|年代|時間|次元|週間|階|回|人|月|日|年|つ|歳|時|枚|円|番|曲|個|分|週|冊|位|代|万|周年|次|ページ|秒|台|度|件|局|本|問|文字|点|巻|名|話|キロ|センチ|通|匹|[ヶか]月)?')


def cardinal(n):
    if n < 10:
        return DIGIT[n]
    for unit, kana in ((1000, 'せん'), (100, 'ひゃく'), (10, 'じゅう')):
        if n >= unit:
            q, r = divmod(n, unit)
            prefix = {300: 'さんびゃく', 600: 'ろっぴゃく', 800: 'はっぴゃく',
                      3000: 'さんぜん', 8000: 'はっせん'}.get(q*unit, ('' if q == 1 else DIGIT[q]) + kana)
            return prefix + (cardinal(r) if r else '')


def count_kana(number, unit, before):
    if number == POSTAL_CODE and not unit:
        return ''.join(DIGIT[int(n)] for n in number)
    if len(number) > 4 or number.startswith('0') or not unit:
        return None
    n = int(number)
    if unit == 'つ':
        return ('', 'ひとつ', 'ふたつ', 'みっつ', 'よっつ', 'いつつ', 'むっつ',
                'ななつ', 'やっつ', 'ここのつ')[n] if n < 10 else None
    if unit == '人' and n <= 2:
        return 'ひとり' if n == 1 else 'ふたり'
    if unit == '日':
        if n == 1 and not before.endswith('月'):
            return None
        if n <= 10:
            return DAYS[n]
        if n in (14, 20, 24):
            return {14: 'じゅうよっか', 20: 'はつか', 24: 'にじゅうよっか'}[n]
    if unit == '歳' and n == 20:
        return 'はたち'
    if unit == '月' and n in (4, 7, 9):
        return {4: 'しがつ', 7: 'しちがつ', 9: 'くがつ'}[n]
    word = cardinal(n)
    if unit in ('時', '時間'):
        word = {4: 'よ', 7: 'しち', 9: 'く'}.get(n, word)
    if unit in ('年', '年生', '年間', '年代', '人', '時', '時間') and word.endswith('よん'):
        word = word[:-1]
    if unit in ('回', '階', '曲', '個', '週', '週間', '件', '局', '冊', '歳', '分', '匹', '本', 'か月', 'ヶ月'):
        for tail, short in [('いち', 'いっ'), ('はち', 'はっ'), ('じゅう', 'じゅっ'), ('ろく', 'ろっ')]:
            if word.endswith(tail) and not (tail == 'ろく' and unit in ('週', '週間', '冊', '歳')):
                word = word[:-len(tail)] + short
                break
    if unit == '分':
        return word + ('ぷん' if word.endswith(('っ', 'ん')) else 'ふん')
    if unit in ('本', '匹'):
        return word + {'本': 'ぽん' if word.endswith('っ') else 'ぼん' if word.endswith('さん') else 'ほん',
                       '匹': 'ぴき' if word.endswith('っ') else 'びき' if word.endswith('さん') else 'ひき'}[unit]
    suffix = {'次元': 'じげん', '週間': 'しゅうかん', '年生': 'ねんせい', '年間': 'ねんかん', '年代': 'ねんだい', '人': 'にん', '月': 'がつ', '日': 'にち', '年': 'ねん', '歳': 'さい', '時': 'じ',
              '時間': 'じかん', '階': 'かい', '回': 'かい', '枚': 'まい', '円': 'えん',
              '番': 'ばん', '曲': 'きょく', '個': 'こ', '週': 'しゅう', '冊': 'さつ', '位': 'い',
              '代': 'だい', '万': 'まん', '周年': 'しゅうねん', '次': 'じ', 'ページ': 'ぺーじ',
              '秒': 'びょう', '台': 'だい', '度': 'ど', '件': 'けん', '局': 'きょく',
              '問': 'もん', '文字': 'もじ', '点': 'てん', '巻': 'かん', '名': 'めい',
              '話': 'わ', 'キロ': 'きろ', 'センチ': 'せんち', '通': 'つう', 'か月': 'かげつ', 'ヶ月': 'かげつ'}
    return word + suffix[unit]


def canonical(text, clip=''):
    dictionary = default_dictionary().entries
    title = dictionary.get('ケレケレ係', '').removesuffix('ガカリ')
    edits = []

    def replace(pattern, value, reason):
        nonlocal text
        def change(m):
            new = value(m)
            if new != m.group():
                edits.append(dict(at=m.start(), before=m.group(), after=new, rule=reason))
            return new
        # Offsets within one pass must also work when applied sequentially.
        start = len(edits)
        text = pattern.sub(change, text)
        edits[start:] = reversed(edits[start:])

    for group in REVIEWS.get(clip, {}).get('groups', []):
        if group not in text and '≠ME' in text:
            continue
        if text.count(group) != 1:
            raise ValueError(f'reviewed group missing: {clip}')
        replace(re.compile(re.escape(group)), lambda _: '≠ME', 'heard_group')
    replace(GROUP, lambda m: '≒JOY' if m.group().startswith('ニュ') else '≠ME', 'group')
    if title:
        replace(PROGRAM, lambda _: title, 'program')
    if POSTAL_CODE:
        network = re.compile(rf'(?<={re.escape(POSTAL_CODE)})abs(?=ラジオ)')
        replace(network, lambda _: ' ABS', 'postal_network')
    replace(NETWORK, lambda _: 'ABS', 'network')
    replace(re.compile(r'(≠ME|≒JOY)(?=[0-9])'), lambda m: m.group() + ' ', 'word_boundary')
    return text, edits


def replay(text, edits):
    for e in edits:
        i = e['at']
        end = i + len(e['before'])
        if i < 0 or text[i:end] != e['before']:
            raise ValueError('edit does not match input')
        text = text[:i] + e['after'] + text[end:]
    return text


def numeric(text, predicted=None):
    applied = []
    def replace(m):
        number, unit = m.groups()
        candidate = count_kana(number, unit, text[:m.start()])
        if unit == '日' and number == '1' and predicted and 'いちにち' in predicted and not candidate:
            candidate = 'いちにち'
        if predicted and candidate and unit == '日' and candidate.endswith('ななにち'):
            alternative = candidate[:-4] + 'しちにち'
            if alternative in predicted and candidate not in predicted:
                candidate = alternative
        if predicted and candidate and unit == '日' and candidate.endswith('きゅうにち'):
            alternative = candidate[:-5] + 'くにち'
            if alternative in predicted and candidate not in predicted:
                candidate = alternative
        if not candidate or (predicted is not None and candidate not in predicted):
            return m.group()
        applied.append(dict(surface=m.group(), kana=candidate, at=m.start()))
        return candidate
    return COUNTER.sub(replace, text), applied


def base_kana(text, clip='', predicted=None):
    for surface, evidence in REVIEWS.get(clip, {}).get('kana', {}).items():
        if text.count(surface) != 1:
            raise ValueError(f'reviewed span missing: {clip} {surface}')
        kana = (default_dictionary().entries[evidence['headword']]
                if 'headword' in evidence else evidence['heard'])
        text = text.replace(surface, kana)
    text = unicodedata.normalize('NFKC', registered(text, comparison=True))
    if predicted and 'きょうわ' in predicted:
        text = text.replace('今日は', 'きょうは')
    if predicted is None or 'えっくす' in predicted:
        text = SOCIAL.sub('えっくす', text)
    if predicted and 'いちにちじゅう' in predicted:
        text = text.replace('1日中', 'いちにちじゅう')
    text, counters = numeric(text, predicted)
    return text, literal_reading(text), counters


def word_corrections(text, base, predicted):
    """Require both a matching Sudachi token and the same local change in chibi."""
    changes = []
    # Exclude names, particles, Latin text and tokens already protected by
    # dictionary replacement. Offsets must map exactly to the baseline kana.
    observed = difference('', base, predicted)['edits']
    for token in tokenizer().tokenize(text):
        surface = token.surface()
        pos = token.part_of_speech()
        if pos[1] == '固有名詞' or not re.search('[一-龯]', surface) or surface in ('私', '何', '全国区', '他'):
            continue
        original = literal_reading(surface)
        candidate = literal_reading(token.reading_form())
        if original == candidate or not re.fullmatch('[ぁ-ゖー]+', candidate):
            continue
        i = len(literal_reading(text[:token.begin()]))
        j = i + len(original)
        if base[i:j] != original or literal_reading(text[:token.end()]) != base[:j]:
            continue
        local = [e for e in observed if i <= e['at'] and e['at'] + len(e['before']) <= j]
        if not local:
            continue
        result = base
        for e in reversed(local):
            k = e['at']
            result = result[:k] + e['after'] + result[k+len(e['before']):]
        if result != base[:i] + candidate + base[j:]:
            continue
        changes.append(dict(at=i, before=original, after=candidate, surface=surface,
                            rule='sudachi_chibi'))
    return list(reversed(changes))


def normalize(row, prediction):
    clip = Path(row['path']).stem
    text, edits = canonical(row['text'], clip)
    if replay(row['text'], edits) != text:
        raise ValueError(clip)
    predicted = literal_reading(prediction['kana']) if prediction else ''
    prepared, base, counters = base_kana(text, clip, predicted)
    words = word_corrections(prepared, base, predicted) if predicted else []
    final = replay(base, words)
    steps = difference(row['id'], row['reading'], base)['edits']
    for step in steps:
        step['rule'] = 'normalized_kana'
    changes = list(reversed(steps)) + words
    if replay(row['reading'], changes) != final:
        raise ValueError(clip)
    return dict(id=row['id'], text=text, reading=final, text_edits=edits, reading_edits=changes,
                counters=counters, reviewed=clip in REVIEWS,
                unresolved_symbols=sorted(set(re.findall('[a-z0-9]+', final))))
