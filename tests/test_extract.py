import json
import os
import subprocess
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers
sys.path.insert(0, helpers.sys_path)
import bootimg  # noqa: E402


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def run_extract(self, *args):
        cmd = [sys.executable, os.path.join(helpers.ROOT, "packer", "extract.py"), *args]
        return subprocess.run(cmd, capture_output=True, text=True)

    def test_v4_stock_kernel(self):
        kernel = helpers.make_image()
        boot = os.path.join(self.d, "stock.img")
        open(boot, "wb").write(helpers.make_v4_boot(kernel))
        out = os.path.join(self.d, "out")
        p = self.run_extract("--stock", "--boot", boot, "--out", out, "--prefix", "stock")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(open(os.path.join(out, "stock-kernel.img"), "rb").read(), kernel)
        stock_boot = open(os.path.join(out, "stock-boot.img"), "rb").read()
        self.assertEqual(stock_boot[:8], b"ANDROID!")
        self.assertEqual(len(stock_boot), 4096 + len(kernel))

    def test_v0_gzip_plus_dtb_and_initrd(self):
        kernel = helpers.make_image()
        dtb = helpers.make_dtb(os.path.join(self.d, "sheng.dtb"))
        dtb_data = open(dtb, "rb").read()
        ramdisk = b"initrd-data" * 100
        boot = os.path.join(self.d, "linux.img")
        open(boot, "wb").write(helpers.make_v0_boot(
            helpers.gzip_bytes(kernel) + dtb_data, ramdisk))
        out = os.path.join(self.d, "out")
        p = self.run_extract("--boot", boot, "--out", out, "--prefix", "linux")
        self.assertEqual(p.returncode, 0, p.stderr)
        info = json.loads(p.stdout)
        self.assertEqual(open(os.path.join(out, "linux-Image"), "rb").read(), kernel)
        self.assertEqual(open(os.path.join(out, "linux.dtb"), "rb").read(), dtb_data)
        self.assertEqual(open(os.path.join(out, "linux-initrd.img"), "rb").read(), ramdisk)
        self.assertEqual(info["dtb"]["size"], len(dtb_data))


    def test_uefi_bootshim_gzip_and_appended_dtb(self):
        bundle = helpers.make_uefi_bootshim()
        dtb_path = helpers.make_dtb(os.path.join(self.d, "uefi.dtb"), compatible="xiaomi,elish")
        dtb = open(dtb_path, "rb").read()
        boot = os.path.join(self.d, "uefi.img")
        open(boot, "wb").write(helpers.make_v0_boot(helpers.gzip_bytes(bundle) + dtb))
        out = os.path.join(self.d, "out-uefi")
        p = self.run_extract("--uefi", "--boot", boot, "--out", out, "--prefix", "uefi")
        self.assertEqual(p.returncode, 0, p.stderr)
        info = json.loads(p.stdout)
        self.assertEqual(open(info["payload"]["path"], "rb").read(), bundle)
        self.assertEqual(open(info["dtb"]["path"], "rb").read(), dtb)
        self.assertEqual(info["uefi_base"], 0x9fc00000)
        self.assertEqual(info["uefi_size"], 0x1000)
        self.assertEqual(info["bootshim_payload_offset"], 0x90)

    def test_mu_silicium_bootshim_gzip_and_appended_dtb(self):
        bundle = helpers.make_mu_silicium_bootshim()
        dtb_path = helpers.make_dtb(os.path.join(self.d, "mu-elish.dtb"),
                                    compatible="xiaomi,elish")
        dtb = open(dtb_path, "rb").read()
        boot = os.path.join(self.d, "mu-elish.img")
        open(boot, "wb").write(helpers.make_v0_boot(helpers.gzip_bytes(bundle) + dtb))
        out = os.path.join(self.d, "out-mu-elish")
        p = self.run_extract("--uefi", "--boot", boot, "--out", out, "--prefix", "uefi")
        self.assertEqual(p.returncode, 0, p.stderr)
        info = json.loads(p.stdout)
        self.assertEqual(info["bootshim_variant"], "Mu-Silicium")
        self.assertEqual(open(info["payload"]["path"], "rb").read(), bundle)
        self.assertEqual(open(info["dtb"]["path"], "rb").read(), dtb)
        self.assertEqual(info["uefi_base"], 0x9fc00000)
        self.assertEqual(info["uefi_size"], 0x1000)
        self.assertEqual(info["bootshim_payload_offset"], 0x70)

    def test_uefi_bootshim_reads_v2_header_dtb(self):
        bundle = helpers.make_uefi_bootshim()
        dtb_path = helpers.make_dtb(os.path.join(self.d, "v2-uefi.dtb"), compatible="xiaomi,elish")
        dtb = open(dtb_path, "rb").read()
        boot = os.path.join(self.d, "uefi-v2.img")
        open(boot, "wb").write(helpers.make_v2_boot(helpers.gzip_bytes(bundle), dtb))
        out = os.path.join(self.d, "out-v2")
        p = self.run_extract("--uefi", "--boot", boot, "--out", out, "--prefix", "uefi")
        self.assertEqual(p.returncode, 0, p.stderr)
        info = json.loads(p.stdout)
        self.assertEqual(open(info["payload"]["path"], "rb").read(), bundle)
        self.assertEqual(open(info["dtb"]["path"], "rb").read(), dtb)

    def test_v2_parse_and_rebuild_preserves_all_components(self):
        kernel = helpers.make_image()
        ramdisk = b"ramdisk" * 20
        second = b"second-stage" * 30
        recovery = b"recovery-dtbo" * 40
        dtb_path = helpers.make_dtb(os.path.join(self.d, "v2.dtb"))
        dtb = open(dtb_path, "rb").read()
        original = helpers.make_v2_boot(kernel, dtb, ramdisk, second, recovery)
        parsed = bootimg.parse(original)
        self.assertEqual(parsed["kernel"], kernel)
        self.assertEqual(parsed["ramdisk"], ramdisk)
        self.assertEqual(parsed["second"], second)
        self.assertEqual(parsed["recovery_dtbo"], recovery)
        self.assertEqual(parsed["dtb"], dtb)
        rebuilt = bootimg.build(parsed, kernel + b"new")
        reparsed = bootimg.parse(rebuilt)
        self.assertEqual(reparsed["kernel"], kernel + b"new")
        self.assertEqual(reparsed["ramdisk"], ramdisk)
        self.assertEqual(reparsed["second"], second)
        self.assertEqual(reparsed["recovery_dtbo"], recovery)
        self.assertEqual(reparsed["dtb"], dtb)

    def test_rejects_uefi_bootshim_with_bad_fd_size(self):
        bundle = bytearray(helpers.make_uefi_bootshim())
        struct.pack_into("<Q", bundle, 0x50, 0x2000)
        boot = os.path.join(self.d, "bad-uefi.img")
        open(boot, "wb").write(helpers.make_v0_boot(helpers.gzip_bytes(bundle)))
        out = os.path.join(self.d, "bad-uefi-out")
        p = self.run_extract("--uefi", "--boot", boot, "--out", out)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("UEFI FD exceeds", p.stderr)


    def test_rejects_uefi_bootshim_with_wrong_marker(self):
        bundle = bytearray(helpers.make_uefi_bootshim())
        bundle[0x40:0x48] = b"NOT-UEFI"
        boot = os.path.join(self.d, "wrong-marker.img")
        with open(boot, "wb") as f:
            f.write(helpers.make_v0_boot(helpers.gzip_bytes(bundle)))
        p = self.run_extract("--uefi", "--boot", boot, "--out", self.d)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("neither an EDK2-MSM BootShim nor a supported Mu-Silicium BootShim", p.stderr)

    def test_rejects_conflicting_header_and_appended_dtbs(self):
        bundle = helpers.make_uefi_bootshim()
        header_dtb_path = helpers.make_dtb(os.path.join(self.d, "header.dtb"),
                                           compatible="xiaomi,elish")
        appended_dtb_path = helpers.make_dtb(os.path.join(self.d, "appended.dtb"),
                                             compatible="xiaomi,pipa")
        with open(header_dtb_path, "rb") as f:
            header_dtb = f.read()
        with open(appended_dtb_path, "rb") as f:
            appended_dtb = f.read()
        boot = os.path.join(self.d, "conflicting-v2.img")
        with open(boot, "wb") as f:
            f.write(helpers.make_v2_boot(
                helpers.gzip_bytes(bundle) + appended_dtb, header_dtb))
        p = self.run_extract("--uefi", "--boot", boot, "--out", self.d)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("different DTBs", p.stderr)

    def test_rejects_gzip_as_stock(self):
        boot = os.path.join(self.d, "bad.img")
        open(boot, "wb").write(helpers.make_v4_boot(helpers.gzip_bytes(helpers.make_image())))
        p = self.run_extract("--stock", "--boot", boot, "--out", self.d, "--prefix", "bad")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("gzip", p.stderr)


if __name__ == "__main__":
    unittest.main()
