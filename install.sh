#!/usr/bin/env bash
# Ubuntu user installation. Only the dependency installation can request sudo.
set -euo pipefail
src=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
root="$HOME/meeting-translator"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
id=io.softiva.MeetingTranslator
app=softiva-meeting-translator
with_copilot=no
check_only=no
for arg in "$@"; do
  case "$arg" in
    --with-copilot) with_copilot=yes ;;
    --check) check_only=yes ;;
    --help|-h) printf '%s\n' 'Usage: ./install.sh [--with-copilot] [--check]' \
                'Run as your desktop user. Installs to ~/meeting-translator and adds menu and desktop launchers.' \
                'Optional --with-copilot installs the pinned GitHub Copilot CLI on Linux x86-64.' \
                'Use --check for read-only dependency checks.'; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

runtime_ok() {
  /usr/bin/python3 -B - <<'PY'
import gi, requests, sys
gi.require_version("Gtk","4.0")
gi.require_version("Gst","1.0")
gi.require_version("GstApp","1.0")
gi.require_version("Graphene","1.0")
from gi.repository import Gtk, Gst, GstApp, Graphene
Gst.init(None)
for name in ("pulsesrc","audiomixer","appsink","audioresample","audioconvert","audiotestsrc"):
    if not Gst.ElementFactory.find(name):
        sys.exit("Missing GStreamer plugin: " + name)
PY
}
model=engine/ggml-base-q5_1.bin
(cd "$src"; echo "422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898  $model" | sha256sum -c -)
(cd "$src/engine/burmese"
 echo "07f445eb6fd7b558e3d59accd8bdbd579f4af13ef15cd2efb8d271eca0209a3c  freococo.onnx" | sha256sum -c -
 echo "5154e188dec1e665f0d6411f003ba91bbdf62757f45c5188f39d018e058a4e8e  vocab.json" | sha256sum -c -)
if [[ $check_only == yes ]]; then
  "$src/engine/burmese/recognize" --check
  runtime_ok
  "$src/engine/whisper-cli" --help >/dev/null 2>&1
  echo "Python, GTK, GStreamer and the bundled engine are available."
  exit 0
fi
if (( EUID == 0 )); then
  echo "Run ./install.sh as your regular desktop user without sudo." >&2; exit 1
fi
if ! runtime_ok || ! command -v desktop-file-validate >/dev/null || ! command -v xdg-user-dir >/dev/null; then
  packages=(python3 python3-gi python3-requests gir1.2-gtk-4.0 gir1.2-gstreamer-1.0
            gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-good
            librsvg2-common desktop-file-utils xdg-user-dirs libglib2.0-bin)
  if apt-cache show gstreamer1.0-pulseaudio >/dev/null 2>&1; then
    packages+=(gstreamer1.0-pulseaudio)
  fi
  sudo apt-get install "${packages[@]}"
  runtime_ok
fi
if ! "$src/engine/burmese/recognize" --check 2>/dev/null; then
  package=$(apt-cache pkgnames | grep -E '^libonnxruntime1\.(2[0-9]|3[0-2])$' | sort -V | tail -1 || true)
  if [[ -n $package ]]; then
    sudo apt-get install "$package"
    "$src/engine/burmese/recognize" --check
  else
    echo "Burmese ASR needs ONNX Runtime 1.20 or later. See engine/burmese/README.md." >&2
    exit 1
  fi
fi
files=(account_status.py test_account_status.py burmese.py test_burmese.py
       engine/burmese/{freococo.onnx,vocab.json,LICENSE.model,LICENSE.ort,README.md,onnxruntime_c_api.h,recognize.c}
       app.py cli_translation.py controls.py providers.py recorder.py style.css logo.svg ready.svg
       README.md test_softiva.py test_cli_translation.py engine/LICENSE.whisper engine/LICENSE.whisper.cpp "$model")
programs=("$app" engine/burmese/recognize install.sh engine/rebuild.sh engine/whisper-cli)
mkdir -p "$root/engine/burmese" "$data/applications" "$data/icons/hicolor/scalable/apps"
if [[ ! "$root" -ef "$src" ]]; then
  for file in "${files[@]}"; do install -m 644 "$src/$file" "$root/$file"; done
  for file in "${programs[@]}"; do install -m 755 "$src/$file" "$root/$file"; done
else
  for file in "${programs[@]}"; do chmod u+x "$root/$file"; done
fi
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
if [[ $with_copilot == yes && ! -x "$root/.tools/copilot" ]]; then
  [[ $(uname -m) == x86_64 ]] || { echo "Install the native Copilot CLI for this architecture." >&2; exit 1; }
  /usr/bin/python3 - "$tmp" <<'PY'
import base64, hashlib, sys, tarfile, urllib.request, shutil
from pathlib import Path
tmp=Path(sys.argv[1])
url="https://registry.npmjs.org/@github/copilot-linux-x64/-/copilot-linux-x64-1.0.129.tgz"
digest="1LcDFLzfkcIRhGK4nyaPLaASjb28THwld+Q1ZLLihVL1ok1AjRk0y7BRzvVvaefQnd1nDTAybAuq/6/XGqw8Rw=="
print("Downloading GitHub Copilot CLI 1.0.129…",flush=True)
h=hashlib.sha512()
with urllib.request.urlopen(url, timeout=60) as r, (tmp/"cli.tgz").open("wb") as f:
    while block:=r.read(1024*1024):
        f.write(block)
        h.update(block)
if h.digest()!=base64.b64decode(digest):
    sys.exit("Copilot package checksum mismatch")
with tarfile.open(tmp/"cli.tgz") as package:
    for file in ("copilot","LICENSE.md","Unicode.LICENSE.txt","README.md","package.json"):
        with package.extractfile("package/"+file) as source, (tmp/file).open("wb") as dest:
            shutil.copyfileobj(source,dest)
PY
  mkdir -p "$root/.tools"
  install -m 644 "$tmp"/{LICENSE.md,Unicode.LICENSE.txt,README.md,package.json} "$root/.tools/"
  install -m 755 "$tmp/copilot" "$root/.tools/copilot"
fi

install -m 644 "$root/logo.svg" "$data/icons/hicolor/scalable/apps/$id.svg"
entry="$tmp/$id.desktop"
# Quote paths for the Desktop Entry Exec field, which is not a shell command.
exec_path=$(/usr/bin/python3 - "$root/$app" <<'PY'
import sys
s=sys.argv[1]
if "\n" in s or "\r" in s: raise SystemExit("Unsupported newline in application path")
s="".join(("\\"+c if c in '\\"$`' else c) for c in s)
print(s.replace("\\","\\\\").replace("%","%%"))
PY
)
cat >"$entry" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=softiva-meeting-translator
GenericName=Softiva Meeting Translator
Comment=Record meetings and translate live captions
Exec="$exec_path"
Icon=$id
Terminal=false
StartupNotify=true
StartupWMClass=$id
Categories=AudioVideo;Audio;
Keywords=Softiva;Meetings;Zoom;Teams;Google Meet;Whisper;Translation;Captions;
EOF
desktop-file-validate "$entry"
install -m 644 "$entry" "$data/applications/$id.desktop"
desktop=$(xdg-user-dir DESKTOP 2>/dev/null || true)
desktop=${desktop:-$HOME/Desktop}
if [[ "$desktop" != "$HOME" ]]; then
  mkdir -p "$desktop"
  shortcut="$desktop/$app.desktop"
  install -m 755 "$entry" "$shortcut"
  if ! gio set "$shortcut" metadata::trusted true >/dev/null 2>&1; then
    echo "Desktop trust is unavailable in this session. Choose Allow Launching on the shortcut if prompted."
  fi
  echo "Desktop shortcut: $shortcut"
else
  echo "The XDG desktop directory is disabled. Use the Applications menu."
fi
update-desktop-database "$data/applications" 2>/dev/null || true
if command -v gtk-update-icon-cache >/dev/null; then
  gtk-update-icon-cache -q -f -t "$data/icons/hicolor" 2>/dev/null || true
fi
printf 'Installed %s\nLaunch using %s/%s\n' "$app" "$root" "$app"
