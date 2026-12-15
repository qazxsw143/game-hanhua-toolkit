"""从 Unity 资源文件里提取英文台词候选。

用法：
    py -3 预翻译提取.py <游戏目录>          # 只统计，打印样句
    py -3 预翻译提取.py <游戏目录> --dump out.txt
"""
import re
import sys
from collections import Counter
from pathlib import Path

RUN = re.compile(rb'[\x20-\x7e\x80-\xbf]{12,}')
BAD_CHARS = set('/\\=<>{}[]_|~^*`')
BAD_WORDS = (' SDF', 'Material', 'Shader', 'Mesh', 'Texture', 'Atlas', 'Prefab',
             'Button', 'Canvas', 'Font', 'Collider', 'Renderer', 'Animator',
             'Instance', 'Clone', 'Light', 'Camera', 'Audio', 'Sprite')


def looks_like_sentence(s: str) -> bool:
    if len(s) < 15 or len(s.split()) < 3:
        return False
    if any(c in BAD_CHARS for c in s):
        return False
    if any(b in s for b in BAD_WORDS):
        return False
    if not any(c.islower() for c in s):
        return False
    letters = sum(c.isalpha() or c in ' ' or c in "',.!?;:-" for c in s)
    if letters / len(s) < 0.85:
        return False
    if max((len(w) for w in s.split()), default=0) > 40:
        return False
    return True


def extract_files(game_dir: Path):
    data_dirs = [d for d in game_dir.glob('*_Data') if d.is_dir()]
    files = []
    for d in data_dirs:
        for p in d.iterdir():
            if not p.is_file():
                continue
            if p.suffix.lower() in ('.ress', '.resource'):
                continue
            name = p.name.lower()
            if (name.startswith('level') or name.startswith('sharedassets')
                    or name in ('resources.assets', 'globalgamemanagers.assets')):
                files.append(p)
    files.sort()
    return files


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    game = Path(sys.argv[1])
    found = Counter()
    per_file = {}
    for f in extract_files(game):
        try:
            buf = f.read_bytes()
        except Exception:
            continue
        hits = []
        for m in RUN.finditer(buf):
            raw = m.group()
            try:
                s = raw.decode('utf-8')
            except UnicodeDecodeError:
                continue
            s = s.strip().strip('\x00')
            if looks_like_sentence(s):
                hits.append(s)
        if hits:
            per_file[f.name] = (len(hits), sum(len(h) for h in hits))
            found.update(hits)
    print('文件 %d 个，去重台词 %d 句，共 %d 字符' % (len(per_file), len(found), sum(len(s) for s in found)))
    for name, (n, c) in sorted(per_file.items(), key=lambda x: -x[1][0])[:10]:
        print('  %-26s %5d 句 / %6d 字符' % (name, n, c))
    print('--- 样例 15 句 ---')
    for s in list(found)[:15]:
        print('  [%3d] %s' % (len(s), s[:100]))
    if '--dump' in sys.argv:
        out = Path(sys.argv[sys.argv.index('--dump') + 1])
        out.write_text('\n'.join(found), encoding='utf-8')
        print('已写入', out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
