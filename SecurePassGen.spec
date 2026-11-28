# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files

block_cipher = None

datas = [
    ('assets/icon.ico', 'assets'),
    ('assets/default_bg.jpg', 'assets'),
] + collect_data_files('customtkinter')

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[
        'pystray',
        'pystray._win32',
        'PIL._tkinter_finder',
        'PIL.IcoImagePlugin',
        'cryptography.fernet',
        'bcrypt',
        'spg.core.debug_log',
        'spg.core.lockout',
        'spg.core.obfuscate',
        'spg.core.recovery',
        'spg.core.webdav',
        'spg.ui.animator',
        'spg.ui.backdrop',
        'spg.ui.shell',
        'spg.ui.pages.generator',
        'spg.ui.pages.entropy',
        'spg.ui.pages.ssh',
        'spg.ui.pages.vault',
        'spg.ui.pages.health',
        'spg.ui.pages.sync',
        'spg.ui.pages.settings',
        'spg.ui.pages.about',
        'spg.ui.pages.license',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='SecurePassGen',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/icon.ico',
    uac_admin=False,
)
