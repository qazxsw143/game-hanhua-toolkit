# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['app.py'],
    pathex=['.', 'gtcore/vendor/unrpyc'],
    binaries=[],
    datas=[('assets', 'assets'),
           ('gtcore/vendor/unrpyc', 'gtcore/vendor/unrpyc')],
    hiddenimports=['service', 'prefill', 'gtcore.engines',
                   'gtcore.renpypatch', 'unrpyc', 'deobfuscate',
                   'decompiler', 'decompiler.magic', 'decompiler.util',
                   'decompiler.renpycompat'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['numpy', 'PIL', 'unittest'],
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
