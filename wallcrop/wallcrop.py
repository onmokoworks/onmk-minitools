"""WallCrop: one image as the wallpaper of every monitor, placed by hand.

The window shows the monitors as Windows has them arranged, with the image in them. Two ways of
laying it out: 全体で1枚, one picture running across all the monitors, and モニターごと, the same
picture in each monitor with a place and a size of its own. Drag to move, wheel to size, and 適用
makes exactly what is seen the wallpaper.
"""

import ctypes
import glob
import json
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes

import wx
from PIL import Image, ImageOps

APP_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "wallcrop")
STATE = os.path.join(APP_DIR, "state.json")
IMAGES = "画像ファイル (*.jpg;*.jpeg;*.png;*.bmp;*.gif;*.tif;*.tiff;*.webp)|*.jpg;*.jpeg;*.png;*.bmp;*.gif;*.tif;*.tiff;*.webp|すべてのファイル (*.*)|*.*"
PREVIEW_MAX = 2400
Image.MAX_IMAGE_PIXELS = None

BACK = wx.Colour(18, 18, 20)


def reveal(path):
    """Explorer, open on the folder with this file picked out."""
    subprocess.Popen('explorer /select,"%s"' % os.path.normpath(path))


def monitors():
    """Every monitor's rectangle in physical pixels: (left, top, right, bottom, primary)."""
    found = []

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def each(handle, _dc, _rect, _data):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if ctypes.windll.user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            r = info.rcMonitor
            found.append((r.left, r.top, r.right, r.bottom, bool(info.dwFlags & 1)))
        return True

    ctypes.windll.user32.EnumDisplayMonitors(None, None, proc_type(each), 0)
    found.sort(key=lambda m: (m[0], m[1]))
    return found


def bounds(mons):
    return (min(m[0] for m in mons), min(m[1] for m in mons), max(m[2] for m in mons), max(m[3] for m in mons))


def paste(out, image, place, clip):
    """The image at `place` (its scale, and its top-left corner from the desktop's top-left), as
    much of it as falls inside `clip`. What it does not reach stays as it was."""
    scale, ox, oy = place
    x0, y0 = max(float(clip[0]), ox), max(float(clip[1]), oy)
    x1, y1 = min(float(clip[2]), ox + image.width * scale), min(float(clip[3]), oy + image.height * scale)
    if x1 - x0 < 1 or y1 - y0 < 1:
        return
    dest = (int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1)))
    box = ((dest[0] - ox) / scale, (dest[1] - oy) / scale, (dest[2] - ox) / scale, (dest[3] - oy) / scale)
    # Rounding to whole pixels can put an edge a hair outside the image, which the resize refuses
    box = (max(box[0], 0.0), max(box[1], 0.0), min(box[2], float(image.width)), min(box[3], float(image.height)))
    if box[2] - box[0] <= 0 or box[3] - box[1] <= 0 or dest[2] <= dest[0] or dest[3] <= dest[1]:
        return
    size = (dest[2] - dest[0], dest[3] - dest[1])
    if image.mode == "RGBA":
        # A picture with transparency lets the background through. Sized with its colours weighted
        # by their opacity, or the invisible pixels' colour bleeds into the edges.
        piece = image.convert("RGBa").resize(size, Image.LANCZOS, box=box).convert("RGBA")
        out.paste(piece, (dest[0], dest[1]), piece)
    else:
        out.paste(image.resize(size, Image.LANCZOS, box=box), (dest[0], dest[1]))


def render(image, mons, places, back=(0, 0, 0)):
    """The wallpaper, the size of the whole desktop and `back` where no image reaches. `places` is
    one placement for a picture running across everything, or a list of one for each monitor."""
    left, top, right, bottom = bounds(mons)
    out = Image.new("RGB", (right - left, bottom - top), tuple(back))
    if isinstance(places, tuple):
        paste(out, image, places, (0, 0, right - left, bottom - top))
    else:
        for m, place in zip(mons, places):
            paste(out, image, place, (m[0] - left, m[1] - top, m[2] - left, m[3] - top))
    return out


def save_wallpaper(picture):
    """Under a new name every time: handed the same path twice, Windows keeps showing the picture
    it already read from it. The ones before are cleared away."""
    os.makedirs(APP_DIR, exist_ok=True)
    path = os.path.join(APP_DIR, "wallpaper_%s.png" % time.strftime("%Y%m%d_%H%M%S"))
    picture.save(path, "PNG", compress_level=3)
    set_wallpaper(path)
    for old in glob.glob(os.path.join(APP_DIR, "wallpaper*.png")):
        if os.path.normcase(old) != os.path.normcase(path):
            try:
                os.remove(old)
            except OSError:
                pass
    return path


def set_wallpaper(path):
    """Spanned over all monitors, so the picture maps onto the desktop pixel for pixel."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "WallpaperStyle", 0, winreg.REG_SZ, "22")
        winreg.SetValueEx(key, "TileWallpaper", 0, winreg.REG_SZ, "0")
    if not ctypes.windll.user32.SystemParametersInfoW(20, 0, path, 3):
        raise OSError("壁紙を設定できませんでした")


class Canvas(wx.Window):
    def __init__(self, parent, frame):
        super().__init__(parent, style=wx.FULL_REPAINT_ON_RESIZE)
        self.frame = frame
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.mons = monitors()
        self.image = None
        self.preview = None
        self.path = ""
        # A placement is (scale, x, y): the image's size and its top-left corner on the desktop.
        # `span` is the one picture across everything; `each` holds one for every monitor.
        self.mode = "span"
        # What shows where the image does not reach
        self.back = (0, 0, 0)
        self.span = (1.0, 0.0, 0.0)
        self.each = [(1.0, 0.0, 0.0) for _ in self.mons]
        self.active = next((i for i, m in enumerate(self.mons) if m[4]), 0)
        self.grab = None
        self.Bind(wx.EVT_PAINT, self.on_paint)
        self.Bind(wx.EVT_LEFT_DOWN, self.on_down)
        self.Bind(wx.EVT_LEFT_UP, self.on_up)
        self.Bind(wx.EVT_MOTION, self.on_move)
        self.Bind(wx.EVT_MOUSEWHEEL, self.on_wheel)
        self.Bind(wx.EVT_MOUSE_CAPTURE_LOST, self.on_lost)
        self.Bind(wx.EVT_LEFT_DCLICK, self.on_double)

    # ---- desktop <-> window
    def desk(self):
        left, top, right, bottom = bounds(self.mons)
        return (left, top, right - left, bottom - top)

    def rect(self, index):
        """A monitor's rectangle from the desktop's top-left: x0, y0, x1, y1."""
        left, top, _, _ = self.desk()
        m = self.mons[index]
        return (m[0] - left, m[1] - top, m[2] - left, m[3] - top)

    def view(self):
        _, _, dw, dh = self.desk()
        w, h = self.GetClientSize()
        margin = 0.16
        v = max(min(w / (dw * (1 + margin)), h / (dh * (1 + margin))), 1e-6)
        return v, (w - dw * v) / 2, (h - dh * v) / 2

    def monitor_at(self, x, y):
        v, vx, vy = self.view()
        px, py = (x - vx) / v, (y - vy) / v
        for i in range(len(self.mons)):
            r = self.rect(i)
            if r[0] <= px < r[2] and r[1] <= py < r[3]:
                return i
        return None

    # ---- the image and where it is put
    def load(self, path, keep=None):
        image = Image.open(path)
        image = ImageOps.exif_transpose(image)
        # Transparency is kept, so the background colour shows through it
        clear = image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
        image = image.convert("RGBA" if clear else "RGB")
        self.image, self.path = image, path
        if clear:
            small = image.convert("RGBa")
            small.thumbnail((PREVIEW_MAX, PREVIEW_MAX), Image.LANCZOS)
            small = small.convert("RGBA")
            self.preview = wx.Bitmap.FromBufferRGBA(small.width, small.height, small.tobytes())
        else:
            small = image.copy()
            small.thumbnail((PREVIEW_MAX, PREVIEW_MAX), Image.LANCZOS)
            self.preview = wx.Bitmap.FromBuffer(small.width, small.height, small.tobytes())
        self.span = self.cover((0, 0) + self.desk()[2:])
        self.each = [self.cover(self.rect(i)) for i in range(len(self.mons))]
        if keep:
            if keep.get("mode") in ("span", "each"):
                self.mode = keep["mode"]
            if len(keep.get("span", [])) == 3:
                self.span = tuple(keep["span"])
            if len(keep.get("each", [])) == len(self.mons):
                self.each = [tuple(p) for p in keep["each"]]
            if len(keep.get("back", [])) == 3:
                self.back = tuple(int(c) for c in keep["back"])
        self.Refresh()

    def cover(self, r):
        """The placement that just covers a rectangle, centred on it."""
        w, h = r[2] - r[0], r[3] - r[1]
        scale = max(w / self.image.width, h / self.image.height)
        return (scale, r[0] + (w - self.image.width * scale) / 2, r[1] + (h - self.image.height * scale) / 2)

    def place(self, index=None):
        return self.span if self.mode == "span" else self.each[self.active if index is None else index]

    def set_place(self, place):
        if self.mode == "span":
            self.span = place
        else:
            self.each[self.active] = place
        self.Refresh()

    def places(self):
        return self.span if self.mode == "span" else list(self.each)

    def fit(self):
        """Span: just large enough to cover every monitor. Each: every monitor covered by its own."""
        if self.image is None:
            return
        if self.mode == "span":
            self.span = self.cover((0, 0) + self.desk()[2:])
        else:
            self.each = [self.cover(self.rect(i)) for i in range(len(self.mons))]
        self.Refresh()

    def fit_to(self, index):
        """Cover one monitor exactly. In span the others get whatever of the image reaches them."""
        if self.image is None:
            return
        if self.mode == "span":
            self.span = self.cover(self.rect(index))
        else:
            self.active = index
            self.each[index] = self.cover(self.rect(index))
        self.Refresh()

    def centre(self, horizontal=True, vertical=True):
        """Put the image in the middle of what it belongs to: the desktop, or the monitor in hand."""
        if self.image is None:
            return
        r = (0, 0) + self.desk()[2:] if self.mode == "span" else self.rect(self.active)
        scale, ox, oy = self.place()
        if horizontal:
            ox = r[0] + (r[2] - r[0] - self.image.width * scale) / 2
        if vertical:
            oy = r[1] + (r[3] - r[1] - self.image.height * scale) / 2
        self.set_place((scale, ox, oy))

    def covered(self):
        if self.image is None:
            return False
        for i in range(len(self.mons)):
            scale, ox, oy = self.place(i)
            r = self.rect(i)
            if ox > r[0] + 0.5 or oy > r[1] + 0.5 or ox + self.image.width * scale < r[2] - 0.5 or oy + self.image.height * scale < r[3] - 0.5:
                return False
        return True

    # ---- mouse
    def on_double(self, _event):
        if self.image is None:
            self.frame.on_open(None)

    def on_lost(self, _event):
        self.grab = None
        self.frame.status()

    def on_down(self, event):
        if self.image is None:
            return
        if self.mode == "each":
            # The monitor pressed in is the one being placed
            hit = self.monitor_at(event.GetX(), event.GetY())
            if hit is not None:
                self.active = hit
        self.grab = (event.GetX(), event.GetY()) + self.place()
        self.CaptureMouse()
        self.SetCursor(wx.Cursor(wx.CURSOR_SIZING))
        self.Refresh()
        self.frame.status()

    def on_up(self, _event):
        if self.HasCapture():
            self.ReleaseMouse()
        self.grab = None
        self.SetCursor(wx.NullCursor)
        # The whole drag is one step to undo
        self.frame.status()

    def on_move(self, event):
        if not self.grab or not event.LeftIsDown():
            return
        v, _, _ = self.view()
        dx, dy = event.GetX() - self.grab[0], event.GetY() - self.grab[1]
        if event.ShiftDown():
            # Straight along or straight up and down, whichever the drag has gone further in
            if abs(dx) >= abs(dy):
                dy = 0
            else:
                dx = 0
        self.set_place((self.grab[2], self.grab[3] + dx / v, self.grab[4] + dy / v))
        self.frame.status()

    def on_wheel(self, event):
        if self.image is None:
            return
        if self.mode == "each" and not self.grab:
            hit = self.monitor_at(event.GetX(), event.GetY())
            if hit is not None:
                self.active = hit
        v, vx, vy = self.view()
        scale, ox, oy = self.place()
        step = 1.02 if event.ShiftDown() else 1.1
        new = min(max(scale * (step if event.GetWheelRotation() > 0 else 1 / step), 0.02), 40.0)
        factor = new / scale
        # The point of the image under the pointer stays under it
        px, py = (event.GetX() - vx) / v, (event.GetY() - vy) / v
        place = (new, px - (px - ox) * factor, py - (py - oy) * factor)
        if self.grab:
            # Sized in mid-drag: the drag goes on from where the image is now
            self.grab = (event.GetX(), event.GetY()) + place
        self.set_place(place)
        self.frame.status(flow=True)

    # ---- drawing
    def on_paint(self, _event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(BACK))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return
        gc.SetInterpolationQuality(wx.INTERPOLATION_GOOD)
        v, vx, vy = self.view()
        rects = []
        for i in range(len(self.mons)):
            r = self.rect(i)
            rects.append((vx + r[0] * v, vy + r[1] * v, (r[2] - r[0]) * v, (r[3] - r[1]) * v))

        def draw_image(index=None):
            scale, ox, oy = self.place(index)
            gc.DrawBitmap(self.preview, vx + ox * v, vy + oy * v, self.image.width * scale * v, self.image.height * scale * v)

        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.SetBrush(wx.Brush(wx.Colour(*self.back)))
        for r in rects:
            gc.DrawRectangle(*r)
        if self.image is not None:
            # Outside the monitors the image is shown faintly, so what is cut off can be seen
            draw_image()
            w, h = self.GetClientSize()
            gc.SetBrush(wx.Brush(wx.Colour(18, 18, 20, 205)))
            gc.DrawRectangle(0, 0, w, h)
            gc.SetBrush(wx.Brush(wx.Colour(*self.back)))
            for i, r in enumerate(rects):
                gc.PushState()
                gc.Clip(*r)
                gc.DrawRectangle(*r)
                draw_image(i)
                gc.PopState()
        gc.SetFont(wx.Font(wx.FontInfo(10).FaceName("Yu Gothic UI")), wx.Colour(235, 235, 235))
        for i, (r, m) in enumerate(zip(rects, self.mons)):
            chosen = self.mode == "each" and i == self.active
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.SetPen(wx.Pen(wx.Colour(0, 255, 136) if chosen else wx.Colour(150, 150, 155), 3 if chosen else 2))
            gc.DrawRectangle(*r)
            label = " %d   %d×%d%s " % (i + 1, m[2] - m[0], m[3] - m[1], "  メイン" if m[4] else "")
            tw, th = gc.GetTextExtent(label)[:2]
            gc.SetPen(wx.TRANSPARENT_PEN)
            gc.SetBrush(wx.Brush(wx.Colour(0, 0, 0, 170)))
            gc.DrawRectangle(r[0] + 6, r[1] + 6, tw, th + 2)
            gc.DrawText(label, r[0] + 6, r[1] + 7)
        if self.image is None:
            text = "画像をここにドロップ、または「画像を開く」"
            gc.SetFont(wx.Font(wx.FontInfo(12).FaceName("Yu Gothic UI")), wx.Colour(170, 170, 175))
            tw, th = gc.GetTextExtent(text)[:2]
            w, h = self.GetClientSize()
            gc.DrawText(text, (w - tw) / 2, h - th - 14)


class Drop(wx.FileDropTarget):
    def __init__(self, frame):
        super().__init__()
        self.frame = frame

    def OnDropFiles(self, _x, _y, names):
        if names:
            wx.CallAfter(self.frame.open, names[0])
        return True


class Frame(wx.Frame):
    def __init__(self):
        super().__init__(None, title="WallCrop")
        self.SetBackgroundColour(BACK)
        panel = wx.Panel(self)
        panel.SetBackgroundColour(BACK)
        bar = wx.BoxSizer(wx.HORIZONTAL)

        def button(label, handler, tip):
            b = wx.Button(panel, label=label)
            b.SetToolTip(tip)
            b.Bind(wx.EVT_BUTTON, handler)
            bar.Add(b, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 6)
            return b

        button("画像を開く...", self.on_open, "壁紙にする画像を選びます（ウィンドウへのドロップでも開けます）")
        self.where = button("場所を開く", self.on_where, "いま開いている画像のあるフォルダーをエクスプローラーで開きます")
        self.mode = wx.Choice(panel, choices=["全体で1枚", "モニターごと"])
        self.mode.SetToolTip("全体で1枚: 1枚の画像がすべてのモニターにまたがります\nモニターごと: 同じ画像を、モニターそれぞれに別の位置と大きさで置きます")
        self.mode.SetSelection(0)
        self.mode.Bind(wx.EVT_CHOICE, self.on_mode)
        bar.Add(self.mode, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 6)
        button("ぴったり合わせる", self.on_fit, "全体で1枚: すべてのモニターを覆う最小の大きさにします\nモニターごと: 各モニターをそれぞれちょうど覆う大きさにします")
        self.fit_one = button("モニターに合わせる...", self.on_fit_one, "選んだモニター1台をちょうど覆う大きさにします")
        self.centre = button("中央に置く...", self.on_centre, "画像を中央に置きます（全体で1枚: デスクトップ全体の中央、モニターごと: 選択中のモニターの中央）")
        self.up = button("高画質化...", self.on_upscale, "AI のモデルで画像を拡大して精細にします。元の画像は残り、結果は隣に別ファイルで保存されます")
        self.last_model = 0
        back_label = wx.StaticText(panel, label="背景")
        back_label.SetForegroundColour(wx.Colour(190, 190, 195))
        bar.Add(back_label, 0, wx.LEFT | wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 6)
        self.back = wx.Choice(panel, choices=["黒", "白", "色を選ぶ..."])
        self.back.SetToolTip("画像が届いていない所の色です。画像を小さくして、白や黒の上に載せられます")
        self.back.SetSelection(0)
        self.back.Bind(wx.EVT_CHOICE, self.on_back)
        bar.Add(self.back, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 6)
        self.swatch = wx.Panel(panel, size=self.FromDIP(wx.Size(18, 18)), style=wx.BORDER_SIMPLE)
        self.swatch.SetBackgroundColour(wx.Colour(0, 0, 0))
        bar.Add(self.swatch, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 6)
        bar.AddStretchSpacer()
        self.apply = button("壁紙に適用", self.on_apply, "いま見えている位置と大きさで壁紙にします")

        self.canvas = Canvas(panel, self)
        self.info = wx.StaticText(panel, label="")
        self.info.SetForegroundColour(wx.Colour(190, 190, 195))
        hint = wx.StaticText(panel, label="ドラッグ: 移動（Shift で水平・垂直のみ）　　ホイール: 拡大・縮小（Shift で細かく）　　矢印キー: 1px（Shift で 10px）　　Ctrl+Z: 元に戻す")
        hint.SetForegroundColour(wx.Colour(130, 130, 135))
        foot = wx.BoxSizer(wx.HORIZONTAL)
        foot.Add(hint, 1, wx.ALIGN_CENTER_VERTICAL)
        foot.Add(self.info, 0, wx.ALIGN_CENTER_VERTICAL)

        column = wx.BoxSizer(wx.VERTICAL)
        column.Add(bar, 0, wx.EXPAND | wx.ALL, 8)
        column.Add(self.canvas, 1, wx.EXPAND)
        column.Add(foot, 0, wx.EXPAND | wx.ALL, 8)
        panel.SetSizer(column)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.SetMinSize(self.FromDIP(wx.Size(820, 520)))
        self.SetSize(self.FromDIP(wx.Size(1180, 820)))
        self.Layout()

        self.SetDropTarget(Drop(self))
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        # Undo: what things were before each change, and what was undone
        self.past, self.future = [], []
        self.flowing, self.flow_time = False, 0.0
        self.restore()
        self.seen = self.snapshot()
        self.status()

    # ---- remembering the last picture and where it was put
    def restore(self):
        try:
            with open(STATE, encoding="utf-8") as f:
                s = json.load(f)
            if os.path.isfile(s.get("path", "")):
                same = s.get("monitors") == [list(m[:4]) for m in self.canvas.mons]
                self.canvas.load(s["path"], s if same else None)
                self.mode.SetSelection(1 if self.canvas.mode == "each" else 0)
                self.show_back()
        except Exception:
            pass

    def remember(self):
        c = self.canvas
        if c.image is None:
            return
        os.makedirs(APP_DIR, exist_ok=True)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump({"path": c.path, "mode": c.mode, "back": c.back, "span": c.span, "each": c.each, "monitors": [list(m[:4]) for m in c.mons]}, f, ensure_ascii=False)

    def snapshot(self):
        c = self.canvas
        return (c.path, c.mode, tuple(c.back), tuple(c.span), tuple(tuple(p) for p in c.each))

    def record(self, flow):
        """Notice a change and keep what was there before it, for Ctrl+Z."""
        now = self.snapshot()
        if now == self.seen or self.canvas.grab:
            return
        moment = time.time()
        # A run of wheel clicks or arrow presses is one step, not dozens
        joined = flow and self.flowing and moment - self.flow_time < 0.7
        if not joined and self.seen[0]:
            self.past.append(self.seen)
            del self.past[:-200]
        self.future.clear()
        self.seen, self.flowing, self.flow_time = now, flow, moment

    def step(self, back):
        source, target = (self.past, self.future) if back else (self.future, self.past)
        if not source:
            return
        c = self.canvas
        if c.grab:
            return
        self.record(False)
        if not source:
            return
        to = source[-1]
        path, mode, colour, span, each = to
        if path != c.path:
            busy = wx.BusyCursor()
            try:
                c.load(path)
            except Exception as error:
                del busy
                wx.MessageBox("画像を開き直せませんでした。\n%s\n%s" % (path, error), "WallCrop", wx.OK | wx.ICON_ERROR, self)
                return
            del busy
        source.pop()
        target.append(self.seen)
        c.mode, c.back, c.span, c.each = mode, colour, span, [tuple(p) for p in each]
        self.seen, self.flowing = to, False
        self.mode.SetSelection(1 if mode == "each" else 0)
        self.show_back()
        c.Refresh()
        self.status()

    def status(self, note="", flow=False):
        self.record(flow)
        c = self.canvas
        if c.image is None:
            self.info.SetLabel("")
        elif note:
            self.info.SetLabel(note)
        else:
            which = "モニター %d　" % (c.active + 1) if c.mode == "each" else ""
            gaps = "" if c.covered() else "　画像が届いていない所は背景色になります"
            self.info.SetLabel("%s　%d×%d　%s倍率 %.0f%%%s" % (os.path.basename(c.path), c.image.width, c.image.height, which, c.place()[0] * 100, gaps))
        self.apply.Enable(c.image is not None)
        self.up.Enable(c.image is not None)
        self.where.Enable(c.image is not None)
        self.where.SetToolTip("いま開いている画像のあるフォルダーをエクスプローラーで開きます\n%s" % c.path)
        self.SetTitle("WallCrop  —  %s" % c.path if c.image is not None else "WallCrop")
        self.info.GetParent().Layout()

    def open(self, path):
        try:
            self.canvas.load(path)
        except Exception as error:
            wx.MessageBox("画像を開けませんでした。\n%s" % error, "WallCrop", wx.OK | wx.ICON_ERROR, self)
        self.status()

    def on_open(self, _event):
        start = os.path.dirname(self.canvas.path) if self.canvas.path else ""
        with wx.FileDialog(self, "壁紙にする画像を選択", defaultDir=start, wildcard=IMAGES, style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.open(dialog.GetPath())

    def on_where(self, _event):
        if self.canvas.path:
            reveal(self.canvas.path)

    def on_mode(self, _event):
        self.canvas.mode = "each" if self.mode.GetSelection() == 1 else "span"
        self.canvas.Refresh()
        self.status()

    def show_back(self):
        back = tuple(self.canvas.back)
        self.back.SetSelection(0 if back == (0, 0, 0) else 1 if back == (255, 255, 255) else 2)
        self.swatch.SetBackgroundColour(wx.Colour(*back))
        self.swatch.Refresh()

    def on_back(self, _event):
        choice = self.back.GetSelection()
        if choice == 0:
            self.canvas.back = (0, 0, 0)
        elif choice == 1:
            self.canvas.back = (255, 255, 255)
        else:
            data = wx.ColourData()
            data.SetChooseFull(True)
            data.SetColour(wx.Colour(*self.canvas.back))
            with wx.ColourDialog(self, data) as dialog:
                if dialog.ShowModal() == wx.ID_OK:
                    c = dialog.GetColourData().GetColour()
                    self.canvas.back = (c.Red(), c.Green(), c.Blue())
        self.show_back()
        self.canvas.Refresh()
        self.status()

    def on_centre(self, _event):
        menu = wx.Menu()
        for label, h, v in (("上下左右とも中央", True, True), ("左右だけ中央", True, False), ("上下だけ中央", False, True)):
            item = menu.Append(wx.ID_ANY, label)
            self.Bind(wx.EVT_MENU, lambda e, h=h, v=v: (self.canvas.centre(h, v), self.status()), item)
        self.centre.PopupMenu(menu, wx.Point(0, self.centre.GetSize().height))
        menu.Destroy()

    def on_upscale(self, _event):
        c = self.canvas
        if c.image is None:
            return
        import upscale

        found = upscale.models()
        if not found:
            wx.MessageBox("モデルのファイルが見つかりません。\n%s" % upscale.MODEL_DIR, "高画質化", wx.OK | wx.ICON_ERROR, self)
            return
        labels = ["%s　―　%s" % (m[3], m[4]) for m in found]
        text = "モデルを選んでください。\n元の画像はそのまま残り、結果は同じフォルダーに別のファイルで保存されます。\n\n保存先: %s" % os.path.dirname(c.path)
        with wx.SingleChoiceDialog(self, text, "高画質化", labels) as dialog:
            dialog.SetSelection(min(self.last_model, len(found) - 1))
            if dialog.ShowModal() != wx.ID_OK:
                return
            self.last_model = dialog.GetSelection()
        entry = found[self.last_model]
        # How much bigger it has to be: the largest the image is shown anywhere, and no more than that
        shown = max(p[0] for p in ([c.span] if c.mode == "span" else c.each))
        factor = min(float(entry[2]), shown)
        if shown <= 1.0:
            ask = "いまの配置では、元の画像の解像度で足りています（最大 %.0f%% で表示）。\nそれでも高画質化しますか？（%d 倍で保存します）" % (shown * 100, min(entry[2], 2))
            if wx.MessageBox(ask, "高画質化", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
                return
            factor = float(min(entry[2], 2))
        image, source = c.image, c.path
        state = {"done": 0, "total": 0, "path": None, "error": None, "saving": False}
        stop = threading.Event()

        def work():
            try:
                big = upscale.run(image, entry[0], progress=lambda d, t: state.update(done=d, total=t), cancelled=stop.is_set)
                state["saving"] = True
                size = (max(1, round(image.width * factor)), max(1, round(image.height * factor)))
                if size != big.size:
                    # The model's own scale is more than is shown: brought down to what is used
                    big = big.convert("RGBa").resize(size, Image.LANCZOS).convert("RGBA") if big.mode == "RGBA" else big.resize(size, Image.LANCZOS)
                stem = os.path.splitext(os.path.basename(source))[0]
                name = "%s_%s_%sx.png" % (stem, entry[0], ("%.2f" % factor).rstrip("0").rstrip("."))
                target = os.path.join(os.path.dirname(source), name)
                try:
                    big.save(target, "PNG", compress_level=3)
                except OSError:
                    os.makedirs(APP_DIR, exist_ok=True)
                    target = os.path.join(APP_DIR, name)
                    big.save(target, "PNG", compress_level=3)
                state["path"] = target
            except upscale.Cancelled:
                state["error"] = ""
            except Exception as error:
                state["error"] = "%s: %s" % (type(error).__name__, error)

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        style = wx.PD_APP_MODAL | wx.PD_CAN_ABORT | wx.PD_ELAPSED_TIME | wx.PD_REMAINING_TIME
        dialog = wx.ProgressDialog("高画質化", "モデルを読み込んでいます...", maximum=1000, parent=self, style=style)
        while worker.is_alive():
            wx.MilliSleep(120)
            if stop.is_set():
                dialog.Update(0, "中止しています...")
                continue
            if state["saving"]:
                keep, _ = dialog.Update(995, "保存しています...")
            elif state["total"]:
                keep, _ = dialog.Update(min(990, int(990 * state["done"] / state["total"])), "%s\n処理中　%d / %d" % (entry[3], state["done"], state["total"]))
            else:
                keep, _ = dialog.Pulse("モデルを読み込んでいます...")
            if not keep:
                stop.set()
        dialog.Destroy()
        if state["error"] is not None:
            if state["error"]:
                wx.MessageBox("高画質化できませんでした。\n%s" % state["error"], "高画質化", wx.OK | wx.ICON_ERROR, self)
            return
        # The bigger picture takes the old one's place exactly: same spot, same size on screen
        keep = {"mode": c.mode, "back": c.back, "span": (c.span[0] / factor, c.span[1], c.span[2]), "each": [(p[0] / factor, p[1], p[2]) for p in c.each]}
        try:
            c.load(state["path"], keep)
        except Exception as error:
            wx.MessageBox("できた画像を開けませんでした。\n%s" % error, "高画質化", wx.OK | wx.ICON_ERROR, self)
            return
        self.status("高画質化しました: %s" % os.path.basename(state["path"]))
        done = "高画質化した画像を保存して、いまの配置のまま差し替えました。\n\n%s\n\n%d×%d　（元の画像: %s）" % (state["path"], c.image.width, c.image.height, os.path.basename(source))
        with wx.MessageDialog(self, done, "高画質化", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_INFORMATION) as told:
            told.SetYesNoLabels("フォルダーを開く", "閉じる")
            if told.ShowModal() == wx.ID_YES:
                reveal(state["path"])

    def on_fit(self, _event):
        self.canvas.fit()
        self.status()

    def on_fit_one(self, _event):
        menu = wx.Menu()
        for i, m in enumerate(self.canvas.mons):
            item = menu.Append(wx.ID_ANY, "モニター %d（%d×%d%s）" % (i + 1, m[2] - m[0], m[3] - m[1], "、メイン" if m[4] else ""))
            self.Bind(wx.EVT_MENU, lambda e, i=i: (self.canvas.fit_to(i), self.status()), item)
        self.fit_one.PopupMenu(menu, wx.Point(0, self.fit_one.GetSize().height))
        menu.Destroy()

    def on_key(self, event):
        moves = {wx.WXK_LEFT: (-1, 0), wx.WXK_RIGHT: (1, 0), wx.WXK_UP: (0, -1), wx.WXK_DOWN: (0, 1)}
        code = event.GetKeyCode()
        if code in moves and self.canvas.image is not None:
            n = 10 if event.ShiftDown() else 1
            scale, ox, oy = self.canvas.place()
            self.canvas.set_place((scale, ox + moves[code][0] * n, oy + moves[code][1] * n))
            self.status(flow=True)
        elif code == ord("Z") and event.ControlDown() and not event.ShiftDown():
            self.step(True)
        elif (code == ord("Y") and event.ControlDown()) or (code == ord("Z") and event.ControlDown() and event.ShiftDown()):
            self.step(False)
        elif code == ord("O") and event.ControlDown():
            self.on_open(None)
        else:
            event.Skip()

    def on_apply(self, _event):
        c = self.canvas
        if c.image is None:
            return
        busy = wx.BusyCursor()
        try:
            save_wallpaper(render(c.image, c.mons, c.places(), c.back))
            self.remember()
        except Exception as error:
            del busy
            wx.MessageBox("壁紙を設定できませんでした。\n%s" % error, "WallCrop", wx.OK | wx.ICON_ERROR, self)
            return
        del busy
        self.status("壁紙に適用しました")

    def on_close(self, event):
        try:
            self.remember()
        except Exception:
            pass
        event.Skip()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    app = wx.App(False)
    frame = Frame()
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        frame.open(sys.argv[1])
    frame.Show()
    app.MainLoop()


if __name__ == "__main__":
    main()
