# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# UnityPy 在 import 阶段就会加载 PIL（Texture2D / Sprite 转换），
# 纹理解码还直接依赖 astc_encoder / texture2ddecoder 两个 C 扩展。
# 早期为了压体积把 PIL 放进了 excludes，结果打出来的 exe 一碰 Unity 游戏就报
# ModuleNotFoundError: No module named 'PIL'。这里必须把整条链显式收进来。
hidden = [
    'service', 'prefill', 'gtcore.engines',
    'gtcore.renpypatch', 'unrpyc', 'deobfuscate',
    'decompiler', 'decompiler.magic', 'decompiler.util',
    'decompiler.renpycompat',
    'UnityPy', 'astc_encoder', 'texture2ddecoder',
    'astc_encoder._encoder_avx2', 'astc_encoder._encoder_sse41',
    'astc_encoder._encoder_sse2', 'astc_encoder._encoder_none',
]
hidden += collect_submodules('PIL')
# UnityPy 的 classes 是按资源类型惰性 import 的，静态分析抓不全，
# 漏掉的后果是 exe 能打开资源但数不出 TextAsset（扫到 0 条）。
hidden += collect_submodules('UnityPy')

# astc_encoder 用 archspec 探测 CPU，archspec 运行时读自带的 json 数据表，
# 缺了会在 import 阶段抛 FileNotFoundError（不是 ImportError，拦不住）。
datas = collect_data_files('archspec', includes=['json/**'])
# UnityPy 解压压缩资源时要读包内的 resources/*.tpk，缺了不会报 import 错，
# 只会让每个 TextAsset 都读失败（扫描结果变成 0 条），更难发现。
datas += collect_data_files('UnityPy')

a = Analysis(
    ['app.py'],
    pathex=['.', 'gtcore/vendor/unrpyc'],
    binaries=[],
    datas=datas + [('assets', 'assets'),
                   ('gtcore/vendor/unrpyc', 'gtcore/vendor/unrpyc')],
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['numpy', 'unittest'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='游戏汉化工具箱',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
