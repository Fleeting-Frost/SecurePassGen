"""Backend unit tests:  python -m unittest discover -s tests -v"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from spg.core import crypto, generator, sshkeys, strength  # noqa: E402
from spg.core.crypto import InvalidPassword  # noqa: E402
from spg.core.settings import Settings  # noqa: E402
from spg.core.vault import Vault, host_of  # noqa: E402

# keep tests fast
crypto.SCRYPT_N = 2 ** 12


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _write(path, data):
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(path, mode, **({} if mode == "wb" else {"encoding": "utf-8"})) as f:
        f.write(data)


class GeneratorTests(unittest.TestCase):
    def test_random_respects_groups(self):
        opts = generator.PasswordOptions(length=24, symbols=False, exclude_ambiguous=True, exclude="abc")
        for _ in range(50):
            pw = generator.generate_password(opts)
            self.assertEqual(len(pw), 24)
            self.assertTrue(any(c.isupper() for c in pw) and any(c.islower() for c in pw)
                            and any(c.isdigit() for c in pw))
            self.assertFalse(set(pw) & (generator.AMBIGUOUS | set("abc") | set(generator.SYMBOLS)))

    def test_short_length_more_groups(self):
        opts = generator.PasswordOptions(length=4, custom="✓")
        self.assertEqual(len(generator.generate_password(opts)), 4)

    def test_empty_charset(self):
        with self.assertRaises(ValueError):
            generator.generate_password(generator.PasswordOptions(upper=False, lower=False, digits=False, symbols=False))

    def test_passphrase_and_pin(self):
        p = generator.generate_passphrase(generator.PassphraseOptions(words=5, separator="."))
        self.assertEqual(len(p.split(".")), 5)
        pin = generator.generate_pin(6)
        self.assertTrue(pin.isdigit() and len(pin) == 6)

    def test_entropy_pool(self):
        pool = generator.EntropyPool(target_bits=20)
        for i in range(20):
            pool.feed(i, i * 2)
        self.assertTrue(pool.ready)
        pw = pool.generate(32, "abc")
        self.assertEqual(len(pw), 32)
        self.assertTrue(set(pw) <= set("abc"))


class StrengthTests(unittest.TestCase):
    def test_ordering(self):
        self.assertEqual(strength.evaluate("").level, -1)
        self.assertEqual(strength.evaluate("password").level, 0)
        self.assertEqual(strength.evaluate("P@ssw0rd!").level, 0)
        self.assertLessEqual(strength.evaluate("aaaaaaaaaaaa").level, 1)
        self.assertLessEqual(strength.evaluate("qwertyuiop123").level, 1)
        self.assertGreaterEqual(strength.evaluate("x7#Kp2!vQz9@Lm4&").level, 4)


class SshTests(unittest.TestCase):
    def test_generate_and_save(self):
        kp = sshkeys.generate("Ed25519 (推荐)", passphrase="pass", comment="me@host")
        self.assertTrue(kp.public_key.startswith("ssh-ed25519 ") and kp.public_key.endswith("me@host"))
        self.assertIn("OPENSSH PRIVATE KEY", kp.private_key)
        self.assertTrue(kp.fingerprint.startswith("SHA256:"))
        kp2 = sshkeys.generate("ECDSA P-256")
        self.assertTrue(kp2.public_key.startswith("ecdsa-sha2-nistp256"))
        with tempfile.TemporaryDirectory() as d:
            priv, pub = sshkeys.save(kp, os.path.join(d, "id_test"))
            self.assertTrue(os.path.exists(priv) and os.path.exists(pub))


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip_and_wrong_password(self):
        v = Vault(self.dir)
        self.assertFalse(v.exists())
        v.create("master-1")
        e = v.add(title="GitHub", username="me", password="pw1", url="github.com", notes="n")
        v.update(e.id, password="pw2")
        self.assertEqual(v.get(e.id).history[0]["password"], "pw1")
        v.lock()
        self.assertFalse(v.is_unlocked)
        raw = _read(v.path)
        self.assertNotIn("GitHub", raw)  # metadata is encrypted too
        with self.assertRaises(InvalidPassword):
            Vault(self.dir).unlock("wrong")
        v2 = Vault(self.dir)
        v2.unlock("master-1")
        self.assertEqual(v2.entries[0].password, "pw2")
        v2.change_master("master-1", "master-2")
        v3 = Vault(self.dir)
        v3.unlock("master-2")
        self.assertEqual(len(v3.entries), 1)

    def test_tamper_detected(self):
        v = Vault(self.dir)
        v.create("m")
        doc = json.loads(_read(v.path))
        doc["kdf"]["r"] = 9
        _write(v.path, json.dumps(doc))
        with self.assertRaises(InvalidPassword):
            Vault(self.dir).unlock("m")

    def test_csv_json_import_export_and_health(self):
        v = Vault(self.dir)
        v.create("m")
        csv_path = os.path.join(self.dir, "in.csv")
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            f.write("name,url,username,password,note\n")
            f.write("a,https://www.a.com/login,u1,123456,\n")
            f.write(",https://b.com,u2,123456,hi\n")
            f.write("c,https://c.com,u3,,\n")
            f.write("a,https://www.a.com/login,u1,123456,\n")
        added, skipped = v.import_csv(csv_path)
        self.assertEqual((added, skipped), (2, 1))
        self.assertTrue(any(e.title == "b.com" for e in v.entries))
        out = os.path.join(self.dir, "out.csv")
        self.assertEqual(v.export_csv(out), 2)
        js = os.path.join(self.dir, "out.json")
        v.export_json(js)
        self.assertEqual(v.import_json(js), (0, 2))
        rep = v.health()
        self.assertEqual(len(rep.weak), 2)
        self.assertEqual(rep.reused_count, 2)
        self.assertLess(rep.score, 50)
        bak = os.path.join(self.dir, "b.spv")
        v.export_backup(bak)
        v.clear()
        self.assertEqual(v.import_backup(bak, "m"), (2, 0))

    def test_legacy_migration(self):
        import base64
        from cryptography.fernet import Fernet
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
        from spg.core import legacy
        legacy.LEGACY_ITERATIONS = 1000
        salt = os.urandom(16)
        key = base64.urlsafe_b64encode(PBKDF2HMAC(hashes.SHA256(), 32, salt, 1000).derive(b"old"))
        f = Fernet(key)
        _write(os.path.join(self.dir, "salt.bin"), salt)
        _write(os.path.join(self.dir, "meta.json"), json.dumps({"verification_token": f.encrypt(b"x").decode()}))
        _write(os.path.join(self.dir, "vault.json"), json.dumps(
            [{"id": "1", "title": "T", "username": "u", "password_encrypted": f.encrypt(b"secret").decode(),
              "url": "", "category": "默认", "notes": "", "created_at": 1.0, "updated_at": 2.0}]))
        v = Vault(self.dir)
        self.assertTrue(v.has_legacy())
        with self.assertRaises(InvalidPassword):
            v.unlock("bad")
        msg = v.unlock("old")
        self.assertIn("升级", msg)
        self.assertEqual(v.entries[0].password, "secret")
        self.assertFalse(v.has_legacy())
        v2 = Vault(self.dir)
        v2.unlock("old")
        self.assertEqual(v2.entries[0].title, "T")

    def test_host(self):
        self.assertEqual(host_of("https://www.Example.com/x"), "example.com")
        self.assertEqual(host_of("example.org/path"), "example.org")
        self.assertEqual(host_of(""), "")

    def test_query_sorting_and_favorite(self):
        import time
        v = Vault(self.dir)
        v.create("m")
        e1 = v.add(title="Zulu", username="u1", password="pw1", favorite=False)
        time.sleep(0.01)
        e2 = v.add(title="Alpha", username="u2", password="pw2", favorite=True)
        time.sleep(0.01)
        e3 = v.add(title="Beta", username="u3", password="pw3", favorite=True)
        favs = v.query(sort="favorite", descending=True)
        self.assertEqual([e.id for e in favs], [e3.id, e2.id, e1.id])
        titles = v.query(sort="title", descending=False)
        self.assertEqual([e.title for e in titles], ["Alpha", "Beta", "Zulu"])
        only_fav = v.query(favorites_only=True)
        self.assertEqual({e.id for e in only_fav}, {e2.id, e3.id})

    def test_merge_remote_sync(self):
        import time
        d2 = tempfile.TemporaryDirectory()
        try:
            v1 = Vault(self.dir)
            v1.create("m")
            a = v1.add(title="KeepOld", username="u1", password="p1")
            b = v1.add(title="UpdateMe", username="u2", password="p2")
            c = v1.add(title="DeleteMe", username="u3", password="p3")
            blob = v1.export_encrypted_bytes()

            # Simulate second device restoring snapshot
            v2 = Vault(d2.name)
            v2.create("m")
            entries, deleted = Vault.decrypt_bytes(blob, "m")
            v2.merge_remote(entries, deleted)

            time.sleep(0.02)
            v2.update(b.id, password="p2_new")
            v2.delete([c.id])
            d = v2.add(title="RemoteOnly", username="u4", password="p4")
            remote_bytes = v2.export_encrypted_bytes()

            r_entries, r_deleted = Vault.decrypt_bytes(remote_bytes, "m")
            stats = v1.merge_remote(r_entries, r_deleted)
            self.assertEqual((stats["added"], stats["updated"], stats["deleted"]), (1, 1, 1))
            self.assertIsNotNone(v1.get(a.id))
            self.assertEqual(v1.get(b.id).password, "p2_new")
            self.assertEqual(v1.get(b.id).history[0]["password"], "p2")
            self.assertIsNone(v1.get(c.id))
            self.assertIsNotNone(v1.get(d.id))
        finally:
            d2.cleanup()

    def test_v4_recovery_and_v3_compat(self):
        from spg.core import recovery
        key_file = os.path.join(self.dir, "key_photo.bin")
        _write(key_file, b"unique-personal-file-content-for-recovery-2026")
        fhash = recovery.hash_file_sha256(key_file)
        codes = recovery.generate_recovery_codes()
        self.assertEqual(len(codes), 6)
        self.assertTrue(all(len(c) == 12 and c.isdigit() for c in codes))

        v = Vault(self.dir)
        v.create("Master!111", file_hash=fhash, recovery_codes=codes)
        v.add(title="Bank", username="me", password="Secret#Bank#99")
        st = v.recovery_status()
        self.assertEqual(st, {"has_file": True, "codes_remaining": 6})
        v.lock()

        # Wrong file & wrong code rejected
        wrong_file = os.path.join(self.dir, "wrong.bin")
        _write(wrong_file, b"other-file")
        with self.assertRaises(InvalidPassword):
            Vault(self.dir).recover_with_file(recovery.hash_file_sha256(wrong_file), "NewMaster!222")
        with self.assertRaises(InvalidPassword):
            Vault(self.dir).recover_with_code("0000 0000 0000", "NewMaster!222")

        # File recovery resets master password and unlocks
        vr = Vault(self.dir)
        vr.recover_with_file(fhash, "NewMaster!222")
        self.assertEqual(vr.entries[0].password, "Secret#Bank#99")
        vr.lock()
        v_check = Vault(self.dir)
        v_check.unlock("NewMaster!222")
        self.assertEqual(v_check.entries[0].title, "Bank")
        v_check.lock()

        # One-time code recovery burns used code
        vc = Vault(self.dir)
        rem = vc.recover_with_code(recovery.format_code(codes[2]), "FinalMaster!333")
        self.assertEqual(rem, 5)
        self.assertEqual(vc.entries[0].password, "Secret#Bank#99")
        vc.lock()
        with self.assertRaises(InvalidPassword):
            Vault(self.dir).recover_with_code(codes[2], "ShouldFail!444")

        # v3 envelope backward compatibility (no "slots" field)
        d_v3 = tempfile.TemporaryDirectory()
        try:
            kdf = crypto.new_kdf_params()
            key = crypto.derive_key("v3pass", kdf)
            hdr = {"app": "SecurePassGen", "version": 3, "kdf": kdf}
            aad = json.dumps(hdr, sort_keys=True, separators=(",", ":")).encode("utf-8")
            payload = crypto.seal(key, json.dumps({
                "entries": [{"title": "LegacyV3", "username": "u", "password": "p"}],
                "saved_at": 1.0,
            }).encode("utf-8"), aad)
            v3_path = os.path.join(d_v3.name, "vault.spv")
            _write(v3_path, json.dumps({**hdr, "payload": payload}))
            v3 = Vault(d_v3.name)
            v3.unlock("v3pass")
            self.assertEqual(v3.entries[0].title, "LegacyV3")
        finally:
            d_v3.cleanup()


class SettingsTests(unittest.TestCase):
    def test_defaults_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "settings.json")
            s = Settings.load(p)
            self.assertEqual((s.bg_dim, s.bg_blur, s.card_opacity), (12, 3, 85))
            self.assertTrue(s.lock_on_hide)
            self.assertTrue(s.debug_mode)
            s.hotkey = "Ctrl+Alt+P"
            s.theme = "light"
            s.start_minimized = True
            s.clipboard_clear_seconds = 60
            s.sync_notice_mute_until = 1_800_000_000
            s.debug_mode = False
            s.save()
            s2 = Settings.load(p)
            self.assertEqual(s2.hotkey, "Ctrl+Alt+P")
            self.assertEqual(s2.theme, "light")
            self.assertTrue(s2.start_minimized)
            self.assertEqual(s2.clipboard_clear_seconds, 60)
            self.assertEqual(s2.sync_notice_mute_until, 1_800_000_000)
            self.assertFalse(s2.debug_mode)

    def test_debug_log_records_ops_generation_and_exceptions(self):
        from spg.core import debug_log
        with tempfile.TemporaryDirectory() as d:
            lp = os.path.join(d, "debug.log")
            debug_log.configure(True, lp)
            try:
                self.assertTrue(debug_log.is_enabled())
                debug_log.log("UI", "test_click", page="settings")
                pw = generator.generate_password(generator.PasswordOptions(length=18))
                pin = generator.generate_pin(6)
                try:
                    raise RuntimeError("boom-trace")
                except RuntimeError:
                    debug_log.log_exception("unit_test")
            finally:
                debug_log.configure(False)
            self.assertFalse(debug_log.is_enabled())
            txt = _read(lp)
            self.assertIn("[UI] test_click", txt)
            self.assertIn("[GEN] random_password", txt)
            self.assertIn(f"result={pw}", txt)
            self.assertIn("[GEN] pin", txt)
            self.assertIn(f"result={pin}", txt)
            self.assertIn("[CRASH] exception in unit_test", txt)
            self.assertIn("RuntimeError: boom-trace", txt)

            debug_log.clear_log(lp)
            self.assertEqual(_read(lp), "")


class ObfuscationAndLockoutTests(unittest.TestCase):
    def test_obfuscated_buffer_exact_deletion(self):
        from spg.core.obfuscate import ObfuscatedBuffer
        buf = ObfuscatedBuffer()
        # First 5 chars always show
        for ch in "12345":
            buf.append(ch, roll_fn=lambda: False)
        self.assertEqual(buf.bullet_count, 5)
        # Repro user scenario: len 9, 6 bullets, 7th char was the trigger (index 6)
        rolls = iter([False, True, False, False])  # positions 6, 7, 8, 9 (1-based)
        for ch in "6789":
            buf.append(ch, roll_fn=lambda: next(rolls))
        self.assertEqual(buf.text, "123456789")
        self.assertEqual(buf.bullet_count, 6)
        # Delete 9 (pos 9 was False) -> still 6 bullets
        self.assertEqual(buf.backspace(), 6)
        # Delete 8 (pos 8 was False) -> still 6 bullets
        self.assertEqual(buf.backspace(), 6)
        # Delete 7 (pos 7 was True!) -> drops to 5 bullets!
        self.assertEqual(buf.backspace(), 5)
        # Delete 6 (pos 6 was False) -> still 5 bullets
        self.assertEqual(buf.backspace(), 5)
        # Delete 5 -> 4 bullets
        self.assertEqual(buf.backspace(), 4)

    def test_lockout_schedule_and_persistence(self):
        from spg.core.lockout import LockoutTracker, cooldown_seconds
        self.assertEqual(cooldown_seconds(3), 0)
        self.assertEqual(cooldown_seconds(4), 0)
        self.assertEqual(cooldown_seconds(5), 10)
        self.assertEqual(cooldown_seconds(6), 10)
        self.assertEqual(cooldown_seconds(7), 30)
        self.assertEqual(cooldown_seconds(8), 45)
        self.assertEqual(cooldown_seconds(9), 60)
        self.assertEqual(cooldown_seconds(10), 300)
        self.assertEqual(cooldown_seconds(11), (5 + (5 + 2 * 11)) * 60)
        self.assertEqual(cooldown_seconds(12), (5 + (5 + 2 * 11) + (5 + 2 * 12)) * 60)

        with tempfile.TemporaryDirectory() as d:
            t0 = 1_700_000_000.0
            lt = LockoutTracker(d)
            for i in range(1, 5):
                self.assertEqual(lt.record_failure(now=t0 + i), 0)
            self.assertTrue(lt.can_show_forgot)
            self.assertFalse(lt.is_locked(now=t0 + 4))
            # 5th failure -> 10s lock
            self.assertEqual(lt.record_failure(now=t0 + 10), 10)
            # Reload from disk simulates app restart
            lt2 = LockoutTracker(d)
            self.assertEqual(lt2.fails, 5)
            self.assertTrue(lt2.is_locked(now=t0 + 14))
            self.assertEqual(lt2.remaining_seconds(now=t0 + 14), 6)
            self.assertFalse(lt2.is_locked(now=t0 + 21))
            # Reset clears fails & lock
            lt2.reset()
            lt3 = LockoutTracker(d)
            self.assertEqual(lt3.fails, 0)
            self.assertFalse(lt3.can_show_forgot)
            self.assertFalse(lt3.is_locked(now=t0 + 21))


class PlatformAndIconTests(unittest.TestCase):
    def test_parse_hotkey(self):
        from spg.platform.win32 import parse_hotkey
        self.assertEqual(parse_hotkey("alt+s")[2], "Alt+S")
        self.assertEqual(parse_hotkey("shift + ctrl + f1")[2], "Ctrl+Shift+F1")
        with self.assertRaises(ValueError):
            parse_hotkey("S")

    def test_single_instance_and_hotkey_lifecycle(self):
        from spg.platform.win32 import GlobalHotkey, SingleInstance
        name = f"SecurePassGen_UnitTest_{os.getpid()}"
        i1 = SingleInstance(name)
        i2 = SingleInstance(name)
        try:
            self.assertFalse(i1.already_running)
            self.assertTrue(i2.already_running)
        finally:
            i2.close()
            i1.close()

        hk = GlobalHotkey(lambda: None)
        ok, msg = hk.start("Ctrl+Alt+F11")
        try:
            if not ok and "权限受限" in msg:
                self.skipTest(msg)
            self.assertTrue(ok, msg)
            self.assertEqual(hk.active_spec, "Ctrl+Alt+F11")
        finally:
            hk.stop()
        self.assertEqual(hk.active_spec, "")

    def test_icon_multiresolution(self):
        from PIL import Image
        ico = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "icon.ico")
        self.assertTrue(os.path.exists(ico))
        self.assertGreater(os.path.getsize(ico), 10_000)
        with Image.open(ico) as im:
            sizes = im.info.get("sizes", set())
            self.assertIn((16, 16), sizes)
            self.assertIn((256, 256), sizes)

    def test_default_bg_asset(self):
        from PIL import Image
        bg = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "default_bg.jpg")
        self.assertTrue(os.path.exists(bg))
        with Image.open(bg) as im:
            self.assertGreater(im.size[0], 500)
            self.assertGreater(im.size[1], 300)

    def test_dpapi_roundtrip(self):
        from spg.platform.win32 import dpapi_protect, dpapi_unprotect
        tok = dpapi_protect("webdav-secret-密码")
        self.assertTrue(tok.startswith("dpapi:"))
        self.assertEqual(dpapi_unprotect(tok), "webdav-secret-密码")
        self.assertEqual(dpapi_protect(""), "")
        self.assertEqual(dpapi_unprotect("invalid"), "")

    def test_theme_colorkeys_and_ui_smoke(self):
        import tkinter as tk
        from spg.platform.win32 import glass_colorkey
        from spg.ui.animator import ease_out_back, ease_out_cubic, lerp, lerp_color
        from spg.ui.app import App
        from spg.ui.dialogs import DebugModeWarningDialog
        from spg.ui.pages.license import LICENSE_TEXT, LicensePage
        from spg.ui.widgets import AnimatedButton, AnimatedEntry, NoticeIsland, Toast, WindowTrafficLights

        dark_hex, dark_ref = glass_colorkey(dark=True)
        light_hex, light_ref = glass_colorkey(dark=False)
        self.assertEqual((dark_hex, dark_ref), ("#010203", 0x00030201))
        self.assertEqual((light_hex, light_ref), ("#FAFBFD", 0x00FDFBFA))
        self.assertNotEqual(dark_hex, light_hex)

        self.assertAlmostEqual(lerp(10.0, 20.0, 0.25), 12.5)
        self.assertEqual(lerp_color("#000000", "#FFFFFF", 0.0), "#000000")
        self.assertEqual(lerp_color("#000000", "#FFFFFF", 1.0), "#FFFFFF")
        self.assertAlmostEqual(ease_out_cubic(0.0), 0.0)
        self.assertAlmostEqual(ease_out_cubic(1.0), 1.0)
        self.assertAlmostEqual(ease_out_back(1.0), 1.0)

        self.assertIn("没有任何限制", LICENSE_TEXT)
        self.assertIn("差异", LICENSE_TEXT)
        self.assertIn("代码来源", LICENSE_TEXT)
        self.assertTrue(callable(LicensePage))
        self.assertTrue(callable(Toast))
        self.assertTrue(callable(NoticeIsland))
        self.assertTrue(callable(WindowTrafficLights))
        self.assertTrue(callable(AnimatedButton))
        self.assertTrue(callable(AnimatedEntry))
        # Regression guards:
        # 1) App must NOT override tk.Misc._report_exception (caused instant crash on any callback error)
        self.assertNotIn("_report_exception", App.__dict__)
        # 2) AnimatedButton must NOT shadow CTkButton._on_release
        self.assertNotIn("_on_release", AnimatedButton.__dict__)
        # 3) WindowTrafficLights uses a single tk.Canvas to avoid hover flicker loop
        self.assertTrue(issubclass(WindowTrafficLights, tk.Canvas))
        # 4) DebugModeWarningDialog enforces >= 5s security countdown
        self.assertGreaterEqual(DebugModeWarningDialog.WAIT_SECONDS, 5)
        # 5) System nav puts 'license' directly below 'about'
        from spg.ui.shell import NAV, NAV_ORDER
        sys_group = dict(NAV)["系统"]
        sys_keys = [k for k, _, _ in sys_group]
        self.assertEqual(sys_keys, ["settings", "about", "license"])
        self.assertEqual(NAV_ORDER[-2:], ("about", "license"))
        # 6) Smooth theme color morphing interpolates normal tokens but preserves glass colorkey
        from spg.ui.theme import C, blend_hex, pick, set_theme_morph
        self.assertEqual(blend_hex("#000000", "#FFFFFF", 0.5), "#808080")
        try:
            set_theme_morph(0.5, colorkey_dark=True)
            mid_bg = pick(C["bg"])
            self.assertNotEqual(mid_bg, C["bg"][0])
            self.assertNotEqual(mid_bg, C["bg"][1])
            self.assertEqual(pick(("#FAFBFD", "#010203")), "#010203")
        finally:
            set_theme_morph(None)
        # 7) Final optimization regression guards:
        #    - leading icon split & crosshair-aligned icon renderer
        #    - SegmentedControl keeps white text on blue selected button in light mode
        #    - Borderless Dialog & MessageDialog helpers exist
        #    - Shell supports preload_all_pages & on_vault_locked
        from spg.ui.dialogs import Dialog, MessageDialog, ask_yes_no, show_error, show_warning
        from spg.ui.shell import Shell
        from spg.ui.widgets import (
            BTN_STYLES,
            ObfuscatedPasswordEntry,
            SegmentedControl,
            render_aligned_icon,
            split_leading_icon,
        )
        self.assertEqual(split_leading_icon("📋 复制代码许可声明"), ("📋", "复制代码许可声明"))
        self.assertEqual(split_leading_icon("📌 推送加密快照"), ("📌", "推送加密快照"))
        self.assertEqual(split_leading_icon("普通按钮"), (None, "普通按钮"))
        self.assertIsNotNone(render_aligned_icon("📋", "#FFFFFF", size_px=15))
        self.assertIsNotNone(render_aligned_icon("📌", "#FFFFFF", size_px=15))
        self.assertEqual(BTN_STYLES["primary"]["text_color"], ("#FFFFFF", "#FFFFFF"))
        self.assertTrue(callable(SegmentedControl))
        self.assertTrue(hasattr(ObfuscatedPasswordEntry, "_suppress_caret"))
        self.assertTrue(hasattr(ObfuscatedPasswordEntry, "_draw_rule"))
        self.assertTrue(hasattr(Dialog, "minimize_dialog"))
        self.assertTrue(callable(MessageDialog))
        self.assertTrue(callable(ask_yes_no))
        self.assertTrue(callable(show_error))
        self.assertTrue(callable(show_warning))
        self.assertTrue(hasattr(Shell, "preload_all_pages"))
        self.assertTrue(hasattr(Shell, "on_vault_locked"))
        self.assertTrue(hasattr(Shell, "_clear_stale_nav_hovers"))
        self.assertTrue(hasattr(Shell, "_on_sidebar_leave"))
        self.assertTrue(hasattr(App, "_show_boot_screen"))
        self.assertTrue(hasattr(App, "_preload_all_ui"))
        from spg.ui.lock_screen import LockScreen
        from spg.ui.widgets import AnimatedSwitch
        from spg.platform import win32 as _w32
        self.assertTrue(hasattr(LockScreen, "transition_from_loading"))
        self.assertFalse(hasattr(ObfuscatedPasswordEntry, "_tick_rule_anim"))
        self.assertTrue(callable(AnimatedSwitch))
        self.assertTrue(callable(_w32.hide_window))
        self.assertTrue(callable(_w32.show_window))


class WebDavTests(unittest.TestCase):
    def test_ciphertext_sync_and_snapshots(self):
        import base64
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from xml.sax.saxutils import escape
        from spg.core.webdav import WebDavClient, WebDavConfig, WebDavError, assert_ciphertext_payload

        files: dict[str, bytes] = {}
        dirs: set[str] = {"/dav", "/dav/"}
        expected_auth = "Basic " + base64.b64encode(b"alice:s3cr3t").decode()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def _auth(self):
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return False
                return True

            def do_MKCOL(self):
                if not self._auth():
                    return
                p = self.path.rstrip("/")
                dirs.add(p)
                dirs.add(p + "/")
                self.send_response(201)
                self.end_headers()

            def do_PUT(self):
                if not self._auth():
                    return
                ln = int(self.headers.get("Content-Length", "0"))
                files[self.path] = self.rfile.read(ln)
                self.send_response(201)
                self.end_headers()

            def do_GET(self):
                if not self._auth():
                    return
                data = files.get(self.path)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_PROPFIND(self):
                if not self._auth():
                    return
                p = self.path.rstrip("/")
                if p not in dirs and self.path not in files:
                    self.send_response(404)
                    self.end_headers()
                    return
                resps = []
                prefix = p + "/"
                for fp, body in files.items():
                    if fp.startswith(prefix) and "/" not in fp[len(prefix):]:
                        resps.append(
                            f"<D:response><D:href>{escape(fp)}</D:href><D:propstat><D:prop>"
                            f"<D:getcontentlength>{len(body)}</D:getcontentlength>"
                            f"<D:getlastmodified>Sat, 21 Nov 2026 12:00:00 GMT</D:getlastmodified>"
                            f"</D:prop></D:propstat></D:response>"
                        )
                xml = ('<?xml version="1.0" encoding="utf-8"?>'
                       '<D:multistatus xmlns:D="DAV:">' + "".join(resps) + "</D:multistatus>").encode("utf-8")
                self.send_response(207)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Length", str(len(xml)))
                self.end_headers()
                self.wfile.write(xml)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as d:
                v = Vault(d)
                v.create("master-pass")
                v.add(title="CloudNote", username="me", password="Strong!Password#9")
                cipher = v.export_encrypted_bytes()

                with self.assertRaises(WebDavError):
                    assert_ciphertext_payload(b'{"entries": [{"password": "plain"}]}')

                client = WebDavClient(WebDavConfig(f"http://127.0.0.1:{port}/dav", "alice", "s3cr3t", "SPG"))
                self.assertIn("连接成功", client.test_connection())
                self.assertIsNone(client.download_vault())
                client.upload_vault(cipher)
                got = client.download_vault()
                self.assertEqual(got, cipher)
                snap_name = client.upload_snapshot(cipher)
                snaps = client.list_snapshots()
                self.assertEqual(len(snaps), 1)
                self.assertEqual(snaps[0]["name"], snap_name)
                snap_bytes = client.download_snapshot(snap_name)
                entries, _ = Vault.decrypt_bytes(snap_bytes, "master-pass")
                self.assertEqual(entries[0].title, "CloudNote")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
