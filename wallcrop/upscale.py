"""Enlarging an illustration with a super-resolution model, for WallCrop.

The models are the community's: IllustrationJaNai V3 (the-database, CC BY-NC-SA 4.0) and
AnimeSharpV4 (Kim2091, CC BY-NC-SA 4.0), loaded through spandrel, which works out each one's
architecture from its file. PyTorch is imported only when an upscale is actually run: it takes
seconds to load and the rest of the tool has no use for it.
"""

import os

MODEL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")

# key, file, scale, name, what it is like
MODELS = [
    ("illust_detail", "4x_IllustrationJaNai_V3detail_DAT2_28k_bf16.safetensors", 4,
     "IllustrationJaNai V3 detail（DAT2・4倍）", "質感と細部をできるだけ残す。迷ったらこれ"),
    ("illust_denoise", "4x_IllustrationJaNai_V3denoise_DAT2_27k_bf16.safetensors", 4,
     "IllustrationJaNai V3 denoise（DAT2・4倍）", "網点や印刷ノイズを消してなめらかにする"),
    ("illust_detail_hat", "4x_IllustrationJaNai_V3detail_HAT_L_28k_bf16.safetensors", 4,
     "IllustrationJaNai V3 detail（HAT L・4倍）", "最高品質。とても重く、時間がかかる"),
    ("animesharp", "2x-AnimeSharpV4_RCAN.safetensors", 2,
     "AnimeSharpV4（RCAN・2倍）", "輪郭をくっきりさせる。速い"),
]


def models():
    """The models whose files are here."""
    return [m for m in MODELS if os.path.isfile(os.path.join(MODEL_DIR, m[1]))]


class Cancelled(Exception):
    pass


def _ramp(length, lead, tail, torch):
    """Weights along one side of a tile: 1 in the middle, falling away over `lead` and `tail`
    pixels at the ends that overlap a neighbour, so the tiles cross-fade instead of meeting at a seam."""
    w = torch.ones(length)
    if lead > 0:
        w[:lead] = torch.linspace(0, 1, lead + 2)[1:-1]
    if tail > 0:
        w[length - tail:] = torch.linspace(1, 0, tail + 2)[1:-1]
    return w


def run(image, key, progress=None, cancelled=None, tile=320, overlap=32):
    """`image` (PIL, RGB or RGBA) through the model, at the model's own scale. `progress(done, total)`
    is called between tiles; `cancelled()` returning true stops it with Cancelled."""
    import numpy as np
    import torch
    from PIL import Image
    from spandrel import ImageModelDescriptor, ModelLoader

    entry = next(m for m in MODELS if m[0] == key)
    path = os.path.join(MODEL_DIR, entry[1])
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    descriptor = ModelLoader().load_from_file(path)
    if not isinstance(descriptor, ImageModelDescriptor):
        raise RuntimeError("画像用のモデルではありません: " + entry[1])
    descriptor.model.float()
    descriptor.to(device).eval()
    scale = descriptor.scale
    # The weights are published in 16-bit; run the same way where the card can, for half the memory
    half = None
    if device.type == "cuda":
        half = torch.bfloat16 if "bf16" in entry[1] else torch.float16 if "fp16" in entry[1] else None

    alpha = image.getchannel("A") if image.mode == "RGBA" else None
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0
    source = torch.from_numpy(rgb).permute(2, 0, 1).contiguous()
    height, width = source.shape[1:]
    out = torch.zeros((3, height * scale, width * scale), dtype=torch.float32)
    weight = torch.zeros((1, height * scale, width * scale), dtype=torch.float32)

    def starts(length, size):
        if length <= size:
            return [0]
        step = size - overlap
        found = list(range(0, length - size, step))
        found.append(length - size)
        return found

    def upscale_tile(patch, precision):
        with torch.inference_mode():
            batch = patch.unsqueeze(0).to(device)
            if precision is not None:
                with torch.autocast("cuda", dtype=precision):
                    result = descriptor(batch)
            else:
                result = descriptor(batch)
            return result.squeeze(0).float().clamp(0, 1).cpu()

    try:
        while True:
            try:
                ys, xs = starts(height, tile), starts(width, tile)
                total, done = len(ys) * len(xs), 0
                out.zero_()
                weight.zero_()
                for y in ys:
                    for x in xs:
                        if cancelled and cancelled():
                            raise Cancelled()
                        y1, x1 = min(y + tile, height), min(x + tile, width)
                        piece = upscale_tile(source[:, y:y1, x:x1], half)
                        if half is not None and not torch.isfinite(piece).all():
                            # Rare, but 16-bit can overflow in a model not made for it
                            half = None
                            piece = upscale_tile(source[:, y:y1, x:x1], None)
                        wy = _ramp((y1 - y) * scale, overlap * scale if y > 0 else 0, overlap * scale if y1 < height else 0, torch)
                        wx = _ramp((x1 - x) * scale, overlap * scale if x > 0 else 0, overlap * scale if x1 < width else 0, torch)
                        mask = (wy[:, None] * wx[None, :]).unsqueeze(0)
                        out[:, y * scale:y1 * scale, x * scale:x1 * scale] += piece * mask
                        weight[:, y * scale:y1 * scale, x * scale:x1 * scale] += mask
                        done += 1
                        if progress:
                            progress(done, total)
                break
            except torch.cuda.OutOfMemoryError:
                # Smaller tiles, and start over
                torch.cuda.empty_cache()
                if tile <= 128:
                    raise RuntimeError("GPU のメモリが足りません。ほかのアプリを閉じるか、軽いモデルを選んでください")
                tile = max(128, tile // 2)
        out /= weight.clamp_(min=1e-6)
        pixels = (out.clamp_(0, 1) * 255.0 + 0.5).to(torch.uint8).permute(1, 2, 0).contiguous().numpy()
        result = Image.fromarray(pixels, "RGB")
    finally:
        del descriptor
        if device.type == "cuda":
            torch.cuda.empty_cache()
    if alpha is not None:
        result.putalpha(alpha.resize(result.size, Image.LANCZOS))
    return result


if __name__ == "__main__":
    # upscale.py <model key> <in> <out>
    import sys
    import time

    from PIL import Image

    started = time.time()
    picture = run(Image.open(sys.argv[2]).convert("RGB"), sys.argv[1], progress=lambda d, t: print("\r%d/%d" % (d, t), end=""))
    picture.save(sys.argv[3])
    print("\n%s %.1fs" % (picture.size, time.time() - started))
