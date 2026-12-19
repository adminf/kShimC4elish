import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers
sys.path.insert(0, helpers.sys_path)
import bootimg  # noqa: E402
import manifest  # noqa: E402
import fdt  # noqa: E402

MAKE_BOOT = os.path.join(helpers.ROOT, "packer", "make_boot.py")
PACKER = os.path.join(helpers.ROOT, "build", "packer", "MultiBootKernelPatcher")


class PackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.path.exists(PACKER):
            subprocess.run(["make", "packer"], cwd=helpers.ROOT, check=True,
                           capture_output=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.stock_kernel = helpers.make_image()
        self.stock = os.path.join(self.d, "boot_stock.img")
        open(self.stock, "wb").write(helpers.make_v4_boot(self.stock_kernel))
        self.linux = os.path.join(self.d, "Image")
        open(self.linux, "wb").write(helpers.make_image(16384))
        self.dtb = helpers.make_dtb(os.path.join(self.d, "sheng.dtb"))
        self.uefi_bundle = helpers.make_uefi_bootshim()
        self.uefi_boot = os.path.join(self.d, "uefi-boot.img")
        uefi_dtb = open(self.dtb, "rb").read()
        open(self.uefi_boot, "wb").write(
            helpers.make_v0_boot(helpers.gzip_bytes(self.uefi_bundle) + uefi_dtb))
        self.runtime = os.path.join(self.d, "runtime.bin")
        open(self.runtime, "wb").write(b"\0" * (4 * 1024 * 1024))
        self.out = os.path.join(self.d, "boot_a.img")

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, *extra):
        cmd = [sys.executable, MAKE_BOOT,
               "--stock-boot", self.stock,
               "--linux-image", self.linux,
               "--dtb", self.dtb,
               "--runtime", self.runtime,
               "--out", self.out,
               "--work", os.path.join(self.d, "work"), *extra]
        return subprocess.run(cmd, capture_output=True, text=True)

    def load(self):
        image = bootimg.parse(open(self.out, "rb").read())
        m = manifest.parse(image["kernel"])
        return image, m

    def test_build_layout(self):
        p = self.build()
        self.assertEqual(p.returncode, 0, p.stderr)
        image, m = self.load()
        self.assertEqual(image["version"], 4)
        self.assertEqual(image["kernel_size"], len(image["kernel"]))
        self.assertEqual(m["default_entry"], 0)
        self.assertEqual(m["timeout_ms"], 8000)
        self.assertEqual([e["name"] for e in m["entries"]],
                         ["Android", "Linux", "sheng-dtb", "Attached Shim"])
        self.assertEqual(m["entries"][0]["type_name"], "Linux")
        self.assertIn("BASE_IMAGE", m["entries"][0]["flag_names"])
        self.assertEqual(m["entries"][0]["size"], len(self.stock_kernel))
        self.assertIn("HAS_DTB", m["entries"][1]["flag_names"])
        self.assertEqual(m["entries"][1]["dtb_entry"], 2)
        self.assertGreaterEqual(m["entries"][2]["size"], os.path.getsize(self.dtb))
        self.assertEqual(m["entries"][3]["size"], 4 * 1024 * 1024)

    def test_linux_default_and_bootargs(self):
        p = self.build("--default", "linux", "--timeout-ms", "3000",
                       "--bootargs", "root=PARTLABEL=linux rw console=tty0")
        self.assertEqual(p.returncode, 0, p.stderr)
        image, m = self.load()
        self.assertEqual(m["default_entry"], 1)
        self.assertEqual(m["timeout_ms"], 3000)
        entry = m["entries"][2]
        dtb = image["kernel"][entry["offset"]:entry["offset"] + entry["size"]]
        dtb_path = os.path.join(self.d, "out.dtb")
        open(dtb_path, "wb").write(dtb)
        tree = fdt.Fdt.parse(open(dtb_path, "rb").read())
        got = tree.get("/chosen", "bootargs").rstrip(b"\0").decode()
        self.assertEqual(got, "root=PARTLABEL=linux rw console=tty0")

    def test_initrd_entry(self):
        initrd = os.path.join(self.d, "initrd.img")
        open(initrd, "wb").write(b"x" * 4096)
        p = self.build("--initrd", initrd)
        self.assertEqual(p.returncode, 0, p.stderr)
        image, m = self.load()
        self.assertEqual([e["name"] for e in m["entries"]],
                         ["Android", "Linux", "sheng-dtb", "initrd", "Attached Shim"])
        self.assertEqual(m["entries"][3]["type_name"], "Blob")
        entry = m["entries"][2]
        dtb = image["kernel"][entry["offset"]:entry["offset"] + entry["size"]]
        dtb_path = os.path.join(self.d, "out.dtb")
        open(dtb_path, "wb").write(dtb)
        tree = fdt.Fdt.parse(open(dtb_path, "rb").read())
        idx = int.from_bytes(tree.get("/chosen", "kshim,initrd-entry"), "big")
        self.assertEqual(idx, 3)


    def test_uefi_bootshim_is_packed_as_freeexec_without_dtb_mutation(self):
        p = self.build("--uefi-boot", self.uefi_boot, "--default", "uefi")
        self.assertEqual(p.returncode, 0, p.stderr)
        image, m = self.load()
        self.assertEqual(m["default_entry"], 3)
        self.assertEqual([e["name"] for e in m["entries"]],
                         ["Android", "Linux", "sheng-dtb", "UEFI", "uefi-dtb", "Attached Shim"])
        uefi = m["entries"][3]
        self.assertEqual(uefi["type_name"], "FreeExec")
        self.assertEqual(uefi["entry_offset"], 0)
        self.assertIn("EXECUTABLE", uefi["flag_names"])
        self.assertIn("HAS_DTB", uefi["flag_names"])
        self.assertEqual(uefi["dtb_entry"], 4)
        self.assertEqual(image["kernel"][uefi["offset"]:uefi["offset"] + uefi["size"]],
                         self.uefi_bundle)
        uefi_dtb = m["entries"][4]
        original_dtb = open(self.dtb, "rb").read()
        packed_dtb = image["kernel"][uefi_dtb["offset"]:uefi_dtb["offset"] + uefi_dtb["size"]]
        self.assertEqual(packed_dtb, original_dtb)
        linux_dtb = m["entries"][2]
        linux_dtb_data = image["kernel"][linux_dtb["offset"]:linux_dtb["offset"] + linux_dtb["size"]]
        self.assertNotEqual(linux_dtb_data, original_dtb)



    def test_mu_silicium_bootshim_is_packed_as_freeexec(self):
        bundle = helpers.make_mu_silicium_bootshim()
        with open(self.dtb, "rb") as f:
            uefi_dtb = f.read()
        with open(self.uefi_boot, "wb") as f:
            f.write(helpers.make_v0_boot(helpers.gzip_bytes(bundle) + uefi_dtb))
        p = self.build("--uefi-boot", self.uefi_boot, "--default", "uefi")
        self.assertEqual(p.returncode, 0, p.stderr)
        image, m = self.load()
        uefi = next(e for e in m["entries"] if e["name"] == "UEFI")
        self.assertEqual(uefi["type_name"], "FreeExec")
        self.assertEqual(uefi["entry_offset"], 0)
        self.assertEqual(image["kernel"][uefi["offset"]:uefi["offset"] + uefi["size"]],
                         bundle)

    def test_distro_boot_and_uefi_boot_can_be_packed_together(self):
        distro_boot = os.path.join(self.d, "distro-boot.img")
        with open(self.dtb, "rb") as f:
            linux_dtb = f.read()
        with open(distro_boot, "wb") as f:
            f.write(helpers.make_v0_boot(
                helpers.gzip_bytes(helpers.make_image(16384)) + linux_dtb))
        cmd = [sys.executable, MAKE_BOOT,
               "--stock-boot", self.stock,
               "--distro-boot", distro_boot,
               "--uefi-boot", self.uefi_boot,
               "--runtime", self.runtime,
               "--out", self.out,
               "--work", os.path.join(self.d, "distro-work"),
               "--default", "uefi"]
        p = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        _, m = self.load()
        self.assertEqual(m["default_entry"], 3)
        self.assertEqual([e["name"] for e in m["entries"]],
                         ["Android", "Linux", "linux-dtb", "UEFI", "uefi-dtb",
                          "Attached Shim"])

    def test_uefi_dtb_can_be_supplied_separately(self):
        bundle = helpers.make_uefi_bootshim()
        no_dtb_boot = os.path.join(self.d, "uefi-no-dtb.img")
        with open(no_dtb_boot, "wb") as f:
            f.write(helpers.make_v0_boot(helpers.gzip_bytes(bundle)))
        p = self.build("--uefi-boot", no_dtb_boot,
                       "--uefi-dtb", self.dtb, "--default", "uefi")
        self.assertEqual(p.returncode, 0, p.stderr)
        image, m = self.load()
        uefi = next(e for e in m["entries"] if e["name"] == "UEFI")
        self.assertIn("HAS_DTB", uefi["flag_names"])
        dtb_entry = m["entries"][uefi["dtb_entry"]]
        self.assertEqual(dtb_entry["type_name"], "DTB")
        payload = image["kernel"][dtb_entry["offset"]:
                                  dtb_entry["offset"] + dtb_entry["size"]]
        with open(self.dtb, "rb") as f:
            self.assertEqual(payload, f.read())

    def test_default_uefi_requires_uefi_boot(self):
        p = self.build("--default", "uefi")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--default uefi requires --uefi-boot", p.stderr)


    def test_uefi_only_build_omits_linux_kernel_dtb_and_initrd(self):
        p = subprocess.run(
            [sys.executable, MAKE_BOOT,
             "--stock-boot", self.stock,
             "--uefi-boot", self.uefi_boot,
             "--uefi-dtb", self.dtb,
             "--runtime", self.runtime,
             "--out", self.out,
             "--work", os.path.join(self.d, "uefi-only-work"),
             "--default", "uefi"],
            capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        image, m = self.load()
        self.assertEqual([e["name"] for e in m["entries"]],
                         ["Android", "UEFI", "uefi-dtb", "Attached Shim"])
        self.assertEqual(m["default_entry"], 1)
        self.assertEqual(m["entries"][0]["type_name"], "Linux")
        self.assertIn("BASE_IMAGE", m["entries"][0]["flag_names"])
        self.assertEqual(m["entries"][1]["type_name"], "FreeExec")
        self.assertIn("HAS_DTB", m["entries"][1]["flag_names"])
        self.assertEqual(m["entries"][1]["dtb_entry"], 2)
        self.assertNotIn("Linux", [e["name"] for e in m["entries"]])
        self.assertNotIn("initrd", [e["name"] for e in m["entries"]])
        self.assertFalse(json.load(open(self.out + ".json", encoding="utf-8"))["linux_payload_included"])
        with open(self.dtb, "rb") as f:
            original_dtb = f.read()
        dtb_entry = m["entries"][2]
        packed_dtb = image["kernel"][dtb_entry["offset"]:dtb_entry["offset"] + dtb_entry["size"]]
        self.assertEqual(packed_dtb, original_dtb)

    def test_uefi_only_without_any_dtb_has_no_dtb_manifest_entry(self):
        bundle = helpers.make_mu_silicium_bootshim()
        no_dtb_boot = os.path.join(self.d, "uefi-no-dtb.img")
        with open(no_dtb_boot, "wb") as f:
            f.write(helpers.make_v0_boot(helpers.gzip_bytes(bundle)))
        p = subprocess.run(
            [sys.executable, MAKE_BOOT,
             "--stock-boot", self.stock,
             "--uefi-boot", no_dtb_boot,
             "--runtime", self.runtime,
             "--out", self.out,
             "--work", os.path.join(self.d, "uefi-no-dtb-work"),
             "--default", "uefi"],
            capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        _, m = self.load()
        self.assertEqual([e["name"] for e in m["entries"]],
                         ["Android", "UEFI", "Attached Shim"])
        self.assertEqual(m["default_entry"], 1)
        self.assertNotIn("HAS_DTB", m["entries"][1]["flag_names"])

    def test_omitting_linux_requires_uefi_boot(self):
        p = subprocess.run(
            [sys.executable, MAKE_BOOT,
             "--stock-boot", self.stock,
             "--runtime", self.runtime,
             "--out", self.out,
             "--work", os.path.join(self.d, "no-linux-work")],
            capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("omitting the Linux payload requires --uefi-boot", p.stderr)

    def test_linux_default_rejected_when_linux_payload_is_omitted(self):
        p = subprocess.run(
            [sys.executable, MAKE_BOOT,
             "--stock-boot", self.stock,
             "--uefi-boot", self.uefi_boot,
             "--runtime", self.runtime,
             "--out", self.out,
             "--work", os.path.join(self.d, "linux-default-work"),
             "--default", "linux"],
            capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--default linux requires", p.stderr)

    def test_make_boot_shell_accepts_uefi_without_distro_boot(self):
        script = os.path.join(helpers.ROOT, "scripts", "make-boot.sh")
        p = subprocess.run(
            ["bash", script,
             "--stock-boot", self.stock,
             "--uefi-boot", self.uefi_boot,
             "--uefi-dtb", self.dtb,
             "--runtime", self.runtime,
             "--default", "android",
             "--out", self.out],
            cwd=helpers.ROOT, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
        _, m = self.load()
        self.assertEqual([e["name"] for e in m["entries"]],
                         ["Android", "UEFI", "uefi-dtb", "Attached Shim"])
        report = json.load(open(self.out + ".json", encoding="utf-8"))
        self.assertFalse(report["linux_payload_included"])

    def test_windows_python_wrapper_accepts_uefi_only(self):
        script = os.path.join(helpers.ROOT, "windows", "build.py")
        p = subprocess.run(
            [sys.executable, script,
             "--stock-boot", self.stock,
             "--uefi-boot", self.uefi_boot,
             "--uefi-dtb", self.dtb,
             "--runtime", self.runtime,
             "--packer", PACKER,
             "--default", "android",
             "--out", self.out],
            cwd=helpers.ROOT, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + "\n" + p.stderr)
        _, m = self.load()
        self.assertEqual([e["name"] for e in m["entries"]],
                         ["Android", "UEFI", "uefi-dtb", "Attached Shim"])

    def test_rejects_oversized_payload(self):
        p = self.build("--partition-size", "1048576")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("exceeds partition budget", p.stderr)

    def test_accepts_gzip_linux_image(self):
        raw = helpers.make_image()
        open(self.linux, "wb").write(helpers.gzip_bytes(raw))
        p = self.build()
        self.assertEqual(p.returncode, 0, p.stderr)
        _, m = self.load()
        linux = [e for e in m["entries"] if e["name"] == "Linux"][0]
        self.assertEqual(linux["size"], len(raw))


if __name__ == "__main__":
    unittest.main()
