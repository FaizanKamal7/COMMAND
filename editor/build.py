"""Builds the browser editor (FreeCut, MIT licence) that the app serves under /editor/. Needs Node.js 22 or newer:

    .venv/Scripts/python editor/build.py

It downloads FreeCut at a fixed commit, adds overlay/ and the few changes below, builds it, and puts the result into
app/static/freecut. That folder goes to the server with deploy.ps1; the server itself needs no Node.js."""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

COMMIT = "5ceeeb388eef5423640b7db157706274bf1b8165"
SHA256 = "25e6840341ef752cae4140d8d2ecd3af8efc51d8b07e50984cc76b66642908a8"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WORK = HERE / ".build"
OUT = ROOT / "app" / "static" / "freecut"
BASE = "/editor/_app/"
FONTS = {"Montserrat ExtraBold": "Montserrat-ExtraBold.ttf", "Montserrat Medium Italic": "Montserrat-MediumItalic.ttf",
         "Lora SemiBold": "Lora-SemiBold.ttf"}
# phonemizer (used by kokoro-js) contains eSpeak NG, which is GPL. These AI tools are not needed here, so all are left out.
STUBBED = ("kokoro-js", "phonemizer", "@huggingface/transformers", "onnxruntime-web")
FORBIDDEN = re.compile(r"\bA?GPL", re.I)

BRIDGE = "@/botcontrol/bridge"
PATCHES = [  # file, old text (must be there exactly once), new text
    ("src/features/workspace-gate/workspace-gate.tsx", "      // Promote any legacy `workspace:current` into",
     f"      const {{ openFromApp }} = await import('{BRIDGE}')\n      const appRoot = await openFromApp()\n"
     "      if (!cancelled) await activate(appRoot)\n      if (appRoot) return\n"
     "      // Promote any legacy `workspace:current` into"),
    ("src/features/editor/components/editor.tsx", "      await saveTimeline(projectId)\n",
     "      await saveTimeline(projectId)\n      await saveToApp(projectId)\n"),
    ("src/features/editor/components/editor.tsx", "      toast.error(i18n.t('editor.editor.projectSaveFailed'))\n",
     "      toast.error(error instanceof Error ? error.message : i18n.t('editor.editor.projectSaveFailed'))\n"),
    ("src/features/editor/components/editor.tsx", "  const handleExport = useCallback(() => {",
     "  const handleAutoSave = useCallback(async () => {\n    if (isSavingRef.current) return\n    isSavingRef.current = true\n"
     "    try {\n      await saveTimeline(projectId)\n      await saveToApp(projectId, true)\n    } finally {\n"
     "      isSavingRef.current = false\n    }\n  }, [projectId])\n\n  const handleExport = useCallback(() => {"),
    ("src/features/editor/components/editor.tsx", "<AutoSaveController onSave={handleSave} />",
     "<AutoSaveController onSave={handleAutoSave} />"),
    ("src/features/editor/components/toolbar.tsx", "      navigate({ to: '/projects' })", "      leave()"),
    ("src/features/editor/components/toolbar.tsx", ("        {/* Socials */}", "        <Button\n          variant=\"outline\"\n"
                                                    "          size=\"icon\"\n          className=\"h-7 w-7\"\n"
                                                    "          onClick={() => setShowSettingsDialog(true)}"), ""),
    ("src/features/editor/components/toolbar.tsx", ("        {onOpenRenderQueue && (", "      </div>\n    </div>\n  )\n})"),
     "        <Button\n          size=\"sm\"\n          className=\"gap-1.5 glow-primary-sm\"\n"
     "          onClick={() => void handleSave().then(() => finish(projectId), () => undefined)}\n        >\n"
     "          <Video className=\"h-4 w-4\" />\n          Make final video\n        </Button>\n"),
    ("src/features/editor/components/media-sidebar.tsx",
     ("    { id: 'lottie' as const, icon: Sticker", "  ]\n\n  const shouldSuppressGeneratedItemClick"), ""),
    ("src/shared/typography/font-loader.ts", ("  const family = config.family.replace(/ /g, '+')", "}\n\n/**\n * Load a font from"),
     f"  return '{BASE}fonts/fonts.css?' + encodeURIComponent(config.family)\n"),
    ("src/main.tsx", "if (import.meta.env.PROD && 'serviceWorker' in navigator) {", "if (false as boolean) {"),
    ("src/headless/main.ts", "function triggerDownload(blob: Blob, fileName: string): void {\n",
     "function triggerDownload(blob: Blob, fileName: string): void {\n  const output = (globalThis as unknown as "
     "{ __botcontrolOutput?: (blob: Blob) => void }).__botcontrolOutput\n  if (output) {\n    output(blob)\n    return\n  }\n"),
    ("src/headless/main.ts", "log.info('Headless harness ready')",
     "log.info('Headless harness ready')\nif (location.pathname.startsWith('/editor/finish/')) {\n"
     "  void import('@/botcontrol/finish').then(({ finishPage }) => finishPage())\n}"),
    ("index.html", ('    <link rel="preconnect" href="https://fonts.googleapis.com" />', "    <title>"), ""),
    ("index.html", '    <link rel="manifest" href="/manifest.webmanifest" />\n', ""),
    ("vite.config.ts", "    alias: {\n", "    alias: {\n" + "".join(
        f"      '{n}': fileURLToPath(new URL('./src/botcontrol/stub.ts', import.meta.url)),\n" for n in STUBBED)),
]
IMPORTS = {"src/features/editor/components/editor.tsx": f"import {{ saveToApp }} from '{BRIDGE}'\n",
           "src/features/editor/components/toolbar.tsx": f"import {{ finish, leave }} from '{BRIDGE}'\n",
           "src/features/editor/components/unsaved-changes-dialog.tsx": f"import {{ leave }} from '{BRIDGE}'\n"}


def patch(src: Path) -> None:
    for name, old, new in PATCHES:
        path = src / name
        text = path.read_text(encoding="utf-8")
        first, last = old if isinstance(old, tuple) else (old, None)
        if text.count(first) != 1:
            sys.exit(f"{name}: this place was found {text.count(first)} times instead of once:\n{first}")
        a = text.index(first)
        b = text.index(last, a) if last else a + len(first)
        path.write_text(text[:a] + new + text[b:], encoding="utf-8", newline="\n")
    dialog = src / "src/features/editor/components/unsaved-changes-dialog.tsx"
    dialog.write_text(dialog.read_text(encoding="utf-8").replace("navigate({ to: '/projects' })", "leave()"), encoding="utf-8", newline="\n")
    for name, line in IMPORTS.items():
        path = src / name
        path.write_text(line + path.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    entries = "".join(f"  {{ value: '{f}', label: '{f}', family: '{f}', weights: [400] }},\n" for f in FONTS)
    path = src / "src/shared/typography/font-catalog.ts"
    text = re.sub(r"DEFAULT_TEXT_FONT_FAMILY = '[^']*'", "DEFAULT_TEXT_FONT_FAMILY = 'Montserrat ExtraBold'", path.read_text(encoding="utf-8"))
    path.write_text(text[:text.index("export const FONT_CATALOG")] + "export const FONT_CATALOG: readonly FontCatalogEntry[] = [\n"
                    + entries + "]\n", encoding="utf-8", newline="\n")


def fetch() -> Path:
    WORK.mkdir(exist_ok=True)
    archive, src = WORK / f"{COMMIT}.tgz", WORK / "freecut"
    if not archive.exists():
        with urllib.request.urlopen(f"https://codeload.github.com/walterlow/freecut/tar.gz/{COMMIT}", timeout=120) as r:
            archive.write_bytes(r.read())
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        archive.unlink()
        sys.exit("The downloaded FreeCut source is not the expected one. Nothing was built.")
    keep = WORK / "node_modules"
    if (src / "node_modules").exists():
        shutil.rmtree(keep, ignore_errors=True)
        (src / "node_modules").rename(keep)
    shutil.rmtree(src, ignore_errors=True)
    with tarfile.open(archive) as tar:
        for m in tar.getmembers():
            m.name = m.name.partition("/")[2]
            if m.name:
                tar.extract(m, src, filter="data")
    if keep.exists():
        keep.rename(src / "node_modules")
    return src


def npm(src: Path, *args: str) -> None:
    subprocess.run([shutil.which("npm") or sys.exit("Node.js is not installed."), *args], cwd=src, check=True)


def typecheck(src: Path) -> None:
    """The build itself does not check types, so mistakes in overlay/ are looked for here."""
    config = src / "tsconfig.botcontrol.json"
    config.write_text(json.dumps({"extends": "./tsconfig.json", "include": ["src/botcontrol", "src/*.d.ts", "src/types"],
                                  "compilerOptions": {"noEmit": True, "incremental": False, "composite": False}}), encoding="utf-8")
    run = subprocess.run([shutil.which("node"), "node_modules/typescript/bin/tsc", "-p", config.name], cwd=src, capture_output=True, text=True, encoding="utf-8")
    if bad := [line for line in run.stdout.splitlines() if line.startswith("src/botcontrol")]:
        sys.exit("\n".join(bad))


def bundled(src: Path) -> dict[str, dict]:
    """The packages whose code really is in the build, read from the source maps."""
    names = set()
    for m in (src / "dist").rglob("*.map"):
        for s in json.loads(m.read_text(encoding="utf-8")).get("sources", []):
            names |= set(re.findall(r"node_modules/((?:@[^/]+/)?[^/]+)", s or ""))
    names |= {"tailwindcss"}
    return {n: json.loads((src / "node_modules" / n / "package.json").read_text(encoding="utf-8")) for n in sorted(names)}


INSIDE = {"@mediabunny/mp3-encoder": "contains the LAME MP3 encoder, LGPL", "@mediabunny/ac3": "contains parts of FFmpeg, LGPL-2.1-or-later",
          "@mediabunny/aac-encoder": "contains parts of FFmpeg, LGPL-2.1-or-later"}


def licences(src: Path, packages: dict[str, dict]) -> None:
    rows, texts = [], []
    for n, p in packages.items():
        kind = p.get("license") or "not stated"
        kind = kind if isinstance(kind, str) else kind.get("type", str(kind))
        if n in STUBBED or (FORBIDDEN.search(kind) and "LGPL" not in kind):
            sys.exit(f"{n} ({kind}) must not be in the build. Nothing was copied into the app.")
        home = p.get("homepage") or (p["repository"].get("url", "") if isinstance(p.get("repository"), dict) else p.get("repository", ""))
        rows.append(f"| {n} | {p['version']} | {kind} | {INSIDE.get(n, '')} | {home.replace('git+', '').removesuffix('.git')} |")
        found = sorted(f for f in (src / "node_modules" / n).iterdir() if re.match(r"(licen[sc]e|copying|notice)", f.name, re.I) and f.is_file())
        texts += [f"===== {n} {p['version']} ({kind}): {f.name} =====\n\n{f.read_text(encoding='utf-8', errors='replace').strip()}\n" for f in found]
    (OUT / "LICENSES.txt").write_text(f"===== FreeCut =====\n\n{(src / 'LICENSE').read_text(encoding='utf-8')}\n" + "\n".join(texts), encoding="utf-8")
    (ROOT / "THIRD_PARTY_LICENSES.md").write_text(f"""# Third-party software

Written by `editor/build.py`; do not edit by hand. The full licence texts are in `app/static/freecut/LICENSES.txt`.

## Browser editor (`app/static/freecut`)

| Library | Version | Licence | Note | Source |
|---|---|---|---|---|
| FreeCut | commit {COMMIT[:12]} | MIT | changed by `editor/build.py` and `editor/overlay` | https://github.com/walterlow/freecut |
| SoundTouch JS | 0.2.3 | LGPL-2.1 | copied into FreeCut's source by its author (`src/infrastructure/audio/time-stretch.ts`); not changed here | https://github.com/cutterbl/SoundTouchJS |
{chr(10).join(rows)}

This list is read from the source maps of the build, so it holds what is really inside. The LGPL and MPL parts are used unchanged.

**Left out on purpose:** {', '.join(f'`{n}`' for n in STUBBED)}. FreeCut uses them for AI tools. `phonemizer` contains eSpeak NG,
which is under the GPL-3.0. The build stops if one of them, or any other GPL or AGPL package, gets in.

## Fonts

| Font | Licence | File |
|---|---|---|
| Montserrat ExtraBold, Medium Italic | SIL Open Font License 1.1 | `app/static/fonts/LICENSE_MONTSERRAT.txt` |
| Lora SemiBold | SIL Open Font License 1.1 | `app/static/fonts/LICENSE_FONT` |

## Python packages

Installed from `requirements.txt`, not copied into this project. `imageio-ffmpeg` downloads a separate FFmpeg program that the
app starts as its own process; that FFmpeg build is under the GPL.
""", encoding="utf-8")


def install(src: Path) -> None:
    """Copy the build into the app, without source maps and without files only the left-out AI tools need."""
    dist = src / "dist"
    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(dist, OUT, ignore=lambda d, names: [n for n in names if n.endswith(".map") or n in ("moss-tts", "landing", "sw.js", "manifest.webmanifest")
                                                        or n.startswith("ort-wasm")])
    (OUT / "fonts").mkdir()
    css = ""
    for name, file in FONTS.items():
        shutil.copy(ROOT / "app/static/fonts" / file, OUT / "fonts" / file)
        css += f"@font-face{{font-family:'{name}';src:url('{file}');font-weight:100 900;font-display:block}}\n"
    (OUT / "fonts" / "fonts.css").write_text(css, encoding="utf-8")


def main() -> None:
    src = fetch()
    patch(src)
    shutil.copytree(HERE / "overlay", src, dirs_exist_ok=True)
    if not (src / "node_modules").exists():
        npm(src, "ci", "--ignore-scripts", "--no-audit", "--no-fund")
    typecheck(src)
    npm(src, "run", "build", "--", "--base", BASE)
    packages = bundled(src)
    if bad := [n for n in STUBBED if n in packages]:
        sys.exit(f"{', '.join(bad)} must not be in the build. Nothing was copied into the app.")
    install(src)
    licences(src, packages)
    size = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    print(f"Ready: {OUT} ({size / 1e6:.0f} MB, {len(packages)} libraries)")


if __name__ == "__main__":
    main()
