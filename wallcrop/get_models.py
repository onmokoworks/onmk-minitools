"""Fetch the upscaling models WallCrop can use into models/.

    python get_models.py                 every model
    python get_models.py illust_detail   only the named ones (the keys in upscale.py)

The models are other people's work and are not part of this repository:
IllustrationJaNai V3 by the-database and AnimeSharpV4 by Kim2091, both CC BY-NC-SA 4.0.
"""

import io
import os
import sys
import urllib.request
import zipfile

import upscale

JANAI = "https://github.com/the-database/MangaJaNai/releases/download/3.0.0/"
# model file -> where it comes from; a .zip holds several, and the one wanted is picked out by name
SOURCES = {
    "4x_IllustrationJaNai_V3detail_DAT2_28k_bf16.safetensors": JANAI + "IllustrationJaNai_V3detail.zip",
    "4x_IllustrationJaNai_V3detail_HAT_L_28k_bf16.safetensors": JANAI + "IllustrationJaNai_V3detail.zip",
    "4x_IllustrationJaNai_V3denoise_DAT2_27k_bf16.safetensors": JANAI + "IllustrationJaNai_V3denoise.zip",
    "2x-AnimeSharpV4_RCAN.safetensors": "https://huggingface.co/Kim2091/2x-AnimeSharpV4/resolve/main/2x-AnimeSharpV4_RCAN.safetensors",
}


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "wallcrop-get-models"})
    with urllib.request.urlopen(request) as response:
        total = int(response.headers.get("Content-Length") or 0)
        data = io.BytesIO()
        while True:
            block = response.read(1 << 20)
            if not block:
                break
            data.write(block)
            if total:
                print("\r  %3d%%  %d / %d MB" % (data.tell() * 100 // total, data.tell() >> 20, total >> 20), end="", flush=True)
        print()
        return data.getvalue()


def main():
    wanted = sys.argv[1:]
    unknown = [k for k in wanted if k not in [m[0] for m in upscale.MODELS]]
    if unknown:
        sys.exit("unknown model: %s  (known: %s)" % (", ".join(unknown), ", ".join(m[0] for m in upscale.MODELS)))
    files = [m[1] for m in upscale.MODELS if not wanted or m[0] in wanted]
    os.makedirs(upscale.MODEL_DIR, exist_ok=True)
    missing = [f for f in files if not os.path.isfile(os.path.join(upscale.MODEL_DIR, f))]
    for f in files:
        if f not in missing:
            print("have    ", f)
    failed = []
    for url in dict.fromkeys(SOURCES[f] for f in missing):
        names = [f for f in missing if SOURCES[f] == url]
        print("fetching", url)
        try:
            data = download(url)
            if url.endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    inside = {os.path.basename(n): n for n in archive.namelist()}
                    for name in names:
                        if name not in inside:
                            failed.append(name)
                            print("  not in the archive:", name)
                            continue
                        with open(os.path.join(upscale.MODEL_DIR, name), "wb") as out:
                            out.write(archive.read(inside[name]))
                        print("  saved ", name)
            else:
                with open(os.path.join(upscale.MODEL_DIR, names[0]), "wb") as out:
                    out.write(data)
                print("  saved ", names[0])
        except Exception as error:
            failed.extend(names)
            print("  failed: %s: %s" % (type(error).__name__, error))
    if failed:
        sys.exit("could not get: " + ", ".join(dict.fromkeys(failed)))
    print("done:", upscale.MODEL_DIR)


if __name__ == "__main__":
    main()
