"""Offline UI catalog checks. No platform accounts or network access."""
import ast
import gettext
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from viewer_i18n import localize, messages

LOCAL = ROOT / "locales/zh_Hans/consolelive.po"
TEMPLATE = ROOT / "po/templates/consolelive.pot"
SCREEN = (ROOT / "htdocs/livepanel/screen.js").read_text()
VIEW = (ROOT / "htdocs/luci-static/resources/view/livepanel.js").read_text()
KEY = re.compile(r"_\('([^'\\]+)'\)")


def android_strings(folder):
    xml = ROOT / "companion/tv/src/main/res" / folder / "strings.xml"
    return {element.attrib["name"]: element.text for element in ET.parse(xml).getroot()}


class Translations(unittest.TestCase):
    def test_luci_theme_follows_the_host_page(self):
        # Bootstrap can stay light when the OS is dark. Both pages share its canvas.
        for name in ("consolelive/consolelive.css", "livepanel/panel.css"):
            css = (ROOT / "htdocs/luci-static/resources" / name).read_text()
            self.assertIn(':root[data-darkmode="true"]', css)
            self.assertNotIn("prefers-color-scheme", css)

    def test_luci_labels_and_menu_match_template(self):
        keys = set()
        for path in (ROOT / "htdocs").rglob("*.js"):
            text = path.read_text()
            self.assertNotRegex(text, r"[\u4e00-\u9fff]", str(path))
            keys.update(KEY.findall(text))
        self.assertNotRegex((ROOT / "htdocs/livepanel/index.html").read_text(), r"[\u4e00-\u9fff]")
        for subdir, label in (("luci/menu.d", "title"), ("rpcd/acl.d", "description")):
            path = ROOT / "root/usr/share" / subdir / "luci-app-consolelive.json"
            keys.update(item[label] for item in json.loads(path.read_text()).values())
        self.assertEqual(keys, set(dict(messages(TEMPLATE))))
        self.assertEqual(keys, set(dict(messages(LOCAL))))
        self.assertEqual(dict(messages(ROOT / "po/zh_Hans/consolelive.po")), dict.fromkeys(keys, ""))

    def test_gettext_and_browser_share_the_same_catalog(self):
        mo = subprocess.check_output(["msgfmt", "--check", "-o", "-", LOCAL])
        compiled = gettext.GNUTranslations(io.BytesIO(mo))
        values = dict(messages(LOCAL))
        for key, value in values.items():
            self.assertEqual(compiled.gettext(key), value)
            self.assertEqual(re.findall(r"%[sd]", key), re.findall(r"%[sd]", value))
        localized = localize(SCREEN, ROOT / "locales")
        labels = json.loads(re.search(r"const catalogs = (.+);", localized)[1])["zh-hans"]
        self.assertEqual(labels, {key: values[key] for key in KEY.findall(SCREEN)})
        self.assertNotIn("Platform streaming details", labels)
        self.assertEqual(localize(SCREEN, ROOT / "po"), SCREEN)

    def test_viewer_skips_unconfirmed_and_contextual_messages(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "fr/consolelive.po"
            path.parent.mkdir()
            path.write_text('msgid "Discon"\n"nect"\nmsgstr "Décon"\n"nexion"\n\n'
                            '#, fuzzy\nmsgid "Black"\nmsgstr "X"\n\n'
                            'msgctxt "other"\nmsgid "Pop out"\nmsgstr "Y"\n\n'
                            'msgid "Unrelated"\nmsgstr "Z"\n')
            localized = localize(SCREEN, Path(temp))
            labels = json.loads(re.search(r"const catalogs = (.+);", localized)[1])
            self.assertEqual(labels, {"fr": {"Disconnect": "Déconnexion"}})

    def test_sample_order_and_backwards_compatibility(self):
        script = ROOT / "root/usr/libexec/livepanel/panel.py"
        samples = next(ast.literal_eval(node.value) for node in ast.parse(script.read_text()).body
                       if isinstance(node, ast.Assign) and node.targets[0].id == "SAMPLES")
        catalog = dict(messages(LOCAL))
        tv_en, tv_zh = android_strings("values"), android_strings("values-zh")
        for source in (SCREEN, VIEW):
            keys = KEY.findall(source.split("const samples = [", 1)[1].split("];", 1)[0])
            self.assertEqual([catalog[key] for key in keys], list(samples))
            self.assertEqual([tv_en[f"sample_{i}"] for i in range(len(samples))], keys)
            self.assertEqual([tv_zh[f"sample_{i}"] for i in range(len(samples))], list(samples))

    def test_tv_resources_cover_both_languages(self):
        english, chinese = android_strings("values"), android_strings("values-zh")
        self.assertEqual(english.keys(), chinese.keys())
        for key in english:
            self.assertEqual(re.findall(r"%\d+\$[ds]", english[key]), re.findall(r"%\d+\$[ds]", chinese[key]))
        for path in (ROOT / "companion/tv/src/main/java").rglob("*.java"):
            self.assertNotRegex(path.read_text(), r"[\u4e00-\u9fff]")

    def test_ios_consent_uses_complete_localized_sentences(self):
        folder = ROOT / "companion/ios"
        controller = (folder / "CLDouyinController.m").read_text()
        keys = {json.loads(key) for key in re.findall(r'CLText\(@(".*?")\)', controller)}
        self.assertNotRegex(controller, r"[\u4e00-\u9fff]")
        for language in ("en", "zh-Hans"):
            table = {}
            for line in (folder / (language + ".lproj/ConsoleLive.strings")).read_text().splitlines():
                key, value = map(json.loads, line.removesuffix(";").split(" = "))
                self.assertEqual(key.count("%@"), value.count("%@"))
                self.assertTrue(value)
                table[key] = value
            self.assertEqual(keys, table.keys())


if __name__ == "__main__":
    unittest.main()
