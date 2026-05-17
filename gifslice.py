# gifslice
#
# A standalone Windows desktop app that loads an animated GIF, lets you place
# and shape a crop rectangle over a looping preview, and exports a cropped
# (and optionally scaled) GIF. It can target a Discord profile banner in one
# click, hit an arbitrary file-size budget automatically, or perform a
# genuinely lossless crop.
#
# The app is a GUI front end over a bundled ffmpeg + gifsicle pipeline. It
# makes zero network requests -- all processing is local.
#
# Local setup:
#   pip install -r requirements.txt
#   python fetch_binaries.py        (downloads ffmpeg.exe + gifsicle.exe into bin/)
#
# Run:
#   python gifslice.py
#
# License: MIT.

import os
import sys
import shutil
import tempfile
import subprocess

from PIL import Image, ImageSequence

from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal, QRectF, QPointF
from PyQt6.QtGui import (
    QImage, QPixmap, QPainter, QPen, QColor, QPainterPath, QIcon, QCursor,
)
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QGraphicsView, QGraphicsScene,
    QGraphicsItem, QGraphicsPixmapItem, QPushButton, QLabel, QLineEdit,
    QCheckBox, QComboBox, QSpinBox, QDoubleSpinBox, QHBoxLayout, QVBoxLayout,
    QGridLayout, QFormLayout, QFileDialog, QMessageBox, QProgressBar, QDialog,
    QFrame, QSizePolicy,
)

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------
APP_NAME = "gifslice"
MIN_CROP = 16                       # minimum crop dimension, source pixels
HANDLE_PX = 9                       # on-screen handle size
GRAB_PX = 13                        # on-screen handle grab tolerance

DISCORD_RATIO = 17.0 / 6.0
DISCORD_EXPORT = (680, 240)
DISCORD_BUDGET_MB = 10.0
DEFAULT_RATIO = 16.0 / 9.0
DEFAULT_BUDGET_MB = 10.0

PRESETS = [
    ("Discord (17:6)", DISCORD_RATIO),
    ("16:9", 16.0 / 9.0),
    ("1:1", 1.0),
    ("Custom", None),
]
PRESET_TOL = 0.005


# --------------------------------------------------------------------------
# Bundled binary location -- never the system PATH
# --------------------------------------------------------------------------
def _app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


FFMPEG = os.path.join(_app_dir(), "bin", "ffmpeg.exe")
GIFSICLE = os.path.join(_app_dir(), "bin", "gifsicle.exe")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


class ToolError(Exception):
    def __init__(self, tool, tail):
        super().__init__(tool)
        self.tool = tool
        self.tail = tail


def run_proc(args):
    """Run a bundled tool; raise ToolError on non-zero exit."""
    p = subprocess.run(args, capture_output=True, creationflags=_NO_WINDOW)
    if p.returncode != 0:
        tail = p.stderr.decode("utf-8", "replace").strip()
        if len(tail) > 2000:
            tail = "..." + tail[-2000:]
        raise ToolError(os.path.basename(args[0]), tail or "(no error output)")
    return p


def human_size(n):
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.2f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


# --------------------------------------------------------------------------
# Geometry helpers -- crop rectangle is always integer source pixels
# --------------------------------------------------------------------------
def clamp_rect(x, y, w, h, sw, sh):
    """Clamp a free rectangle within [0,sw]x[0,sh] with a minimum size."""
    w = max(MIN_CROP, min(w, sw))
    h = max(MIN_CROP, min(h, sh))
    x = max(0, min(x, sw - w))
    y = max(0, min(y, sh - h))
    return [int(round(x)), int(round(y)), int(round(w)), int(round(h))]


def clamp_ratio_rect(x, y, w, h, R, sw, sh):
    """Clamp a rectangle within bounds while keeping width/height == R."""
    if w > sw:
        w, h = sw, sw / R
    if h > sh:
        h, w = sh, sh * R
    if w > sw:
        w, h = sw, sw / R
    if w < MIN_CROP or h < MIN_CROP:
        s = max(MIN_CROP / w, MIN_CROP / h)
        w, h = w * s, h * s
        if w > sw:
            w, h = sw, sw / R
        if h > sh:
            h, w = sh, sh * R
    w = min(int(round(w)), sw)
    h = min(int(round(h)), sh)
    x = int(round(max(0, min(x, sw - w))))
    y = int(round(max(0, min(y, sh - h))))
    return [x, y, w, h]


def reshape_to_ratio(crop, R, sw, sh):
    """Reshape a crop to ratio R, keeping width where possible, same center."""
    x, y, w, h = crop
    cx, cy = x + w / 2.0, y + h / 2.0
    nw, nh = float(w), w / R
    if nh > sh:
        nh, nw = float(sh), sh * R
    if nw > sw:
        nw, nh = float(sw), sw / R
    return clamp_ratio_rect(cx - nw / 2.0, cy - nh / 2.0, nw, nh, R, sw, sh)


def resize_crop(handle, crop, dx, dy, locked, R, sw, sh):
    """Compute a new crop from a handle drag.

    Unlocked: free reshape. Locked: pure scaling, ratio R preserved.
    """
    x, y, w, h = crop
    if handle == "body":
        return clamp_rect(x + dx, y + dy, w, h, sw, sh)

    if not locked:
        nx, ny, nw, nh = float(x), float(y), float(w), float(h)
        if "l" in handle:
            nx, nw = x + dx, w - dx
        if "r" in handle:
            nw = w + dx
        if "t" in handle:
            ny, nh = y + dy, h - dy
        if "b" in handle:
            nh = h + dy
        if nw < 0:
            nx, nw = nx + nw, -nw
        if nh < 0:
            ny, nh = ny + nh, -nh
        return clamp_rect(nx, ny, nw, nh, sw, sh)

    # Locked -- preserve the aspect ratio R.
    if handle in ("tl", "tr", "bl", "br"):
        ax = x + w if "l" in handle else x          # anchored opposite corner
        ay = y + h if "t" in handle else y
        cx = (x if "l" in handle else x + w) + dx   # dragged corner
        cy = (y if "t" in handle else y + h) + dy
        tw, th = abs(cx - ax), abs(cy - ay)
        if th == 0 or tw / R >= th:
            nw, nh = tw, tw / R
        else:
            nh, nw = th, th * R
        nx = ax - nw if cx < ax else ax
        ny = ay - nh if cy < ay else ay
    elif handle in ("l", "r"):
        tw = (w - dx) if handle == "l" else (w + dx)
        nw = abs(tw)
        nh = nw / R
        nx = x if handle == "r" else (x + w) - nw
        ny = (y + h / 2.0) - nh / 2.0
    else:  # 't' or 'b'
        th = (h - dy) if handle == "t" else (h + dy)
        nh = abs(th)
        nw = nh * R
        ny = y if handle == "b" else (y + h) - nh
        nx = (x + w / 2.0) - nw / 2.0
    return clamp_ratio_rect(nx, ny, nw, nh, R, sw, sh)


def pil_to_qpixmap(im):
    """Convert an RGBA PIL image to a QPixmap."""
    data = im.tobytes("raw", "RGBA")
    qim = QImage(data, im.width, im.height, im.width * 4,
                 QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(qim)


# --------------------------------------------------------------------------
# Crop overlay -- mask, hatch, rectangle and handles
# --------------------------------------------------------------------------
_CURSORS = {
    "tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
    "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
    "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
    "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
    "body": Qt.CursorShape.SizeAllCursor,
}


class CropItem(QGraphicsItem):
    """Movable / resizable crop rectangle drawn over the GIF preview."""

    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.sw = 1
        self.sh = 1
        self.crop = [0, 0, 1, 1]
        self._drag = None
        self._start_crop = None
        self._start_pos = None
        self.setAcceptHoverEvents(True)
        self.setZValue(10)

    def configure(self, sw, sh, crop):
        self.prepareGeometryChange()
        self.sw, self.sh = sw, sh
        self.crop = list(crop)
        self.update()

    def set_crop(self, crop):
        self.crop = list(crop)
        self.update()

    def boundingRect(self):
        return QRectF(0, 0, self.sw, self.sh)

    def _scale(self):
        views = self.scene().views() if self.scene() else []
        if views:
            m = views[0].transform().m11()
            if m > 0:
                return m
        return 1.0

    def _crop_rectf(self):
        x, y, w, h = self.crop
        return QRectF(x, y, w, h)

    def _handle_points(self):
        x, y, w, h = self.crop
        return {
            "tl": QPointF(x, y), "tr": QPointF(x + w, y),
            "bl": QPointF(x, y + h), "br": QPointF(x + w, y + h),
            "t": QPointF(x + w / 2, y), "b": QPointF(x + w / 2, y + h),
            "l": QPointF(x, y + h / 2), "r": QPointF(x + w, y + h / 2),
        }

    def _handle_at(self, pos):
        tol = GRAB_PX / self._scale()
        for name, pt in self._handle_points().items():
            if abs(pos.x() - pt.x()) <= tol and abs(pos.y() - pt.y()) <= tol:
                return name
        if self._crop_rectf().contains(pos):
            return "body"
        return None

    # ---- painting --------------------------------------------------------
    def paint(self, painter, option, widget=None):
        full = self.boundingRect()
        crop = self._crop_rectf()
        sc = self._scale()

        outside = QPainterPath()
        outside.addRect(full)
        inner = QPainterPath()
        inner.addRect(crop)
        outside = outside.subtracted(inner)

        painter.save()
        painter.setClipPath(outside)
        # Semi-transparent dark mask (~47% opacity).
        painter.fillRect(full, QColor(0, 0, 0, 120))
        # Diagonal dotted hatch, lines running bottom-left -> top-right.
        pen = QPen(QColor(255, 255, 255, 90))
        pen.setStyle(Qt.PenStyle.DotLine)
        pen.setCosmetic(True)
        painter.setPen(pen)
        spacing = 13
        k = 0.0
        limit = full.width() + full.height()
        while k <= limit:
            painter.drawLine(QPointF(k - full.height(), full.height()),
                             QPointF(k, 0.0))
            k += spacing
        painter.restore()

        # Crop border.
        border = QPen(QColor(255, 255, 255, 235))
        border.setCosmetic(True)
        border.setWidth(2)
        painter.setPen(border)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(crop)

        # Handles.
        hs = HANDLE_PX / sc
        painter.setPen(QPen(QColor(20, 20, 20), 0))
        painter.setBrush(QColor(255, 255, 255))
        for pt in self._handle_points().values():
            painter.drawRect(QRectF(pt.x() - hs / 2, pt.y() - hs / 2, hs, hs))

    # ---- interaction -----------------------------------------------------
    def hoverMoveEvent(self, event):
        name = self._handle_at(event.pos())
        if name:
            self.setCursor(QCursor(_CURSORS[name]))
        else:
            self.unsetCursor()
        super().hoverMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        name = self._handle_at(event.pos())
        if name is None:
            event.ignore()
            return
        self._drag = name
        self._start_crop = list(self.crop)
        self._start_pos = event.pos()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is None:
            return
        dx = event.pos().x() - self._start_pos.x()
        dy = event.pos().y() - self._start_pos.y()
        locked = self.controller.effective_locked()
        R = self.controller.effective_ratio()
        new = resize_crop(self._drag, self._start_crop, dx, dy,
                          locked, R, self.sw, self.sh)
        self.controller.on_crop_dragged(new)
        event.accept()

    def mouseReleaseEvent(self, event):
        self._drag = None
        event.accept()


class PreviewView(QGraphicsView):
    """Graphics view that keeps the scene fitted as the window resizes."""

    def __init__(self):
        super().__init__()
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        self.setBackgroundBrush(QColor(28, 28, 30))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def fit(self):
        if self.scene() and self.scene().sceneRect().width() > 0:
            self.fitInView(self.scene().sceneRect(),
                           Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


# --------------------------------------------------------------------------
# Export pipeline -- runs on a background thread
# --------------------------------------------------------------------------
class ExportWorker(QThread):
    progress = pyqtSignal(str)
    done = pyqtSignal(dict)
    failed = pyqtSignal(str)
    impossible = pyqtSignal(dict)

    def __init__(self, inp, dest, crop, export, limit, budget_bytes, K):
        super().__init__()
        self.inp = inp
        self.dest = dest
        self.x, self.y, self.w, self.h = crop
        self.ow, self.oh = export
        self.limit = limit
        self.budget = budget_bytes
        self.K = K

    def run(self):
        tmp = tempfile.mkdtemp(prefix="gifslice_")
        try:
            stage = os.path.join(tmp, "stage.gif")
            scaling = (self.ow, self.oh) != (self.w, self.h)
            K = self.K

            # ---- Stage A: produce stage.gif --------------------------------
            if not scaling and K == 1:
                # Path 1 -- lossless crop, gifsicle only.
                self.progress.emit("Cropping (lossless)...")
                run_proc([GIFSICLE, "--crop",
                          f"{self.x},{self.y}+{self.w}x{self.h}",
                          "-O3", self.inp, "-o", stage])
            else:
                # Path 2 -- two-pass palette via ffmpeg.
                if K == 1:
                    P = (f"crop={self.w}:{self.h}:{self.x}:{self.y},"
                         f"scale={self.ow}:{self.oh}:flags=lanczos")
                else:
                    P = (f"select='not(mod(n\\,{K}))',setpts={K}*PTS,"
                         f"crop={self.w}:{self.h}:{self.x}:{self.y},"
                         f"scale={self.ow}:{self.oh}:flags=lanczos")
                palette = os.path.join(tmp, "palette.png")
                self.progress.emit("Generating palette...")
                run_proc([FFMPEG, "-y", "-i", self.inp, "-vf",
                          f"{P},palettegen=stats_mode=diff", palette])
                self.progress.emit("Encoding frames...")
                run_proc([FFMPEG, "-y", "-i", self.inp, "-i", palette,
                          "-lavfi",
                          f"{P}[v];[v][1:v]paletteuse=dither=bayer:"
                          f"bayer_scale=3:diff_mode=rectangle", stage])
                if K > 1:
                    # ffmpeg's select+setpts leaves each kept frame's delay
                    # off from the source. Rewrite the delays so total
                    # playback duration is unchanged (never faster).
                    self.progress.emit("Preserving playback timing...")
                    self._preserve_timing(stage, K)

            # ---- Stage B: meet the size budget -----------------------------
            if not self.limit:
                self._finish(stage, None)
                return

            B = self.budget
            if os.path.getsize(stage) <= B:
                self._finish(stage, None)
                return

            self.progress.emit("Compressing to size budget...")
            trial = os.path.join(tmp, "trial.gif")

            def encode(L):
                run_proc([GIFSICLE, "-O3", f"--lossy={L}", stage, "-o", trial])
                return os.path.getsize(trial)

            if encode(250) > B:
                size250 = os.path.getsize(trial)
                self.impossible.emit({
                    "budget": B, "achievable": size250,
                    "gap": size250 - B, "K": K,
                })
                return

            # Binary search the smallest lossy L in (0, 250) within budget.
            lo, hi, best = 1, 250, 250
            while lo <= hi:
                mid = (lo + hi) // 2
                self.progress.emit(f"Compressing... (lossy {mid})")
                if encode(mid) <= B:
                    best, hi = mid, mid - 1
                else:
                    lo = mid + 1
            encode(best)
            self._finish(trial, best)

        except ToolError as e:
            self.failed.emit(f"{e.tool} reported an error:\n\n{e.tail}")
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _preserve_timing(self, stage, K):
        """Set each kept frame's delay so the dropped frames' time is
        absorbed and total duration matches the source exactly."""
        with Image.open(self.inp) as im:
            src_durs = [f.info.get("duration", 100) or 100
                        for f in ImageSequence.Iterator(im)]
        # Each kept frame inherits the summed duration of its K-frame group
        # (centiseconds, the GIF delay unit).
        targets = []
        for start in range(0, len(src_durs), K):
            group = src_durs[start:start + K]
            targets.append(max(2, round(sum(group) / 10.0)))
        with Image.open(stage) as im:
            targets = targets[:getattr(im, "n_frames", 1)]
        fixed = stage + ".timed.gif"
        if len(set(targets)) == 1:
            run_proc([GIFSICLE, "-O3", f"--delay={targets[0]}",
                      stage, "-o", fixed])
        else:
            args = [GIFSICLE, "-O3", "-U", stage]
            for idx, d in enumerate(targets):
                args += [f"--delay={d}", f"#{idx}"]
            args += ["-o", fixed]
            run_proc(args)
        os.replace(fixed, stage)

    def _finish(self, src, lossy):
        shutil.copyfile(src, self.dest)
        with Image.open(self.dest) as im:
            frames = getattr(im, "n_frames", 1)
            w, h = im.size
        self.done.emit({
            "path": self.dest, "ow": w, "oh": h, "frames": frames,
            "size": os.path.getsize(self.dest), "lossy": lossy,
        })


# --------------------------------------------------------------------------
# Impossible-case dialog -- frame dropping
# --------------------------------------------------------------------------
class ImpossibleDialog(QDialog):
    def __init__(self, parent, budget, achievable, current_K, total_frames):
        super().__init__(parent)
        self.setWindowTitle("Size budget cannot be met")
        self.setModal(True)
        self.chosen_K = None

        v = QVBoxLayout(self)
        gap = achievable - budget
        info = QLabel(
            f"The target budget is {human_size(budget)}.\n"
            f"The smallest size achievable at maximum lossy compression with "
            f"the current crop and dimensions is {human_size(achievable)}.\n"
            f"That is {human_size(gap)} over budget.\n\n"
            f"Reducing the frame count will shrink the file. Each kept frame's "
            f"duration is lengthened so playback speed is unchanged."
        )
        info.setWordWrap(True)
        v.addWidget(info)

        base_K = max(current_K, 1)
        offered = 0
        for n in (base_K + 1, base_K + 2, base_K + 3):
            if n > total_frames:
                break
            projected = achievable / n
            btn = QPushButton(
                f"Keep 1/{n} of frames   (~{human_size(projected)}, estimate)")
            btn.clicked.connect(lambda _=False, k=n: self._pick(k))
            v.addWidget(btn)
            offered += 1
        if offered == 0:
            v.addWidget(QLabel("No further frame reduction is possible."))

        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        v.addWidget(cancel)

    def _pick(self, k):
        self.chosen_K = k
        self.accept()


# --------------------------------------------------------------------------
# Two-click armed button (Reset / New)
# --------------------------------------------------------------------------
class ArmedButton(QPushButton):
    fired = pyqtSignal()

    def __init__(self, label, armed_label, needs_confirm):
        super().__init__(label)
        self._label = label
        self._armed_label = armed_label
        self._needs_confirm = needs_confirm
        self._armed = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self.disarm)
        self.clicked.connect(self._on_click)

    def _on_click(self):
        if self._armed:
            self.disarm()
            self.fired.emit()
        elif self._needs_confirm():
            self._arm()
        else:
            self.fired.emit()

    def _arm(self):
        self._armed = True
        self.setText(self._armed_label)
        self.setStyleSheet("background-color: #c0392b; color: white;")
        self._timer.start()

    def disarm(self):
        if not self._armed:
            return
        self._armed = False
        self._timer.stop()
        self.setText(self._label)
        self.setStyleSheet("")


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1180, 720)
        self.setMinimumSize(900, 560)

        # ---- state -------------------------------------------------------
        self.gif_path = None
        self.frames = []
        self.durations = []
        self.src_w = 0
        self.src_h = 0
        self.crop = [0, 0, 1, 1]
        self.ratio = DEFAULT_RATIO
        self.locked = False
        self.export = [1, 1]
        self.export_pinned = False
        self.discord = False
        self.limit_enabled = True
        self.budget_mb = DEFAULT_BUDGET_MB
        self.dirty = False

        self._sync = False              # guards programmatic widget updates
        self._frame_idx = 0
        self._worker = None
        self._export_dest = None

        self._build_ui()
        self._set_loaded(False)
        self._push_ui()

    # ---- UI construction -------------------------------------------------
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        # Top bar.
        top = QHBoxLayout()
        self.open_btn = QPushButton("Open GIF...")
        self.open_btn.clicked.connect(self.open_gif)
        self.new_btn = ArmedButton("New", "Click again to confirm",
                                   lambda: self.dirty)
        self.new_btn.fired.connect(self.do_new)
        self.info_label = QLabel("No GIF loaded.")
        self.info_label.setSizePolicy(QSizePolicy.Policy.Expanding,
                                      QSizePolicy.Policy.Preferred)
        top.addWidget(self.open_btn)
        top.addWidget(self.new_btn)
        top.addSpacing(12)
        top.addWidget(self.info_label, 1)
        root.addLayout(top)

        # Center: preview + side panel.
        mid = QHBoxLayout()
        self.scene = QGraphicsScene()
        self.view = PreviewView()
        self.view.setScene(self.scene)
        self.pixmap_item = QGraphicsPixmapItem()
        self.scene.addItem(self.pixmap_item)
        self.crop_item = CropItem(self)
        self.scene.addItem(self.crop_item)
        self.crop_item.hide()
        mid.addWidget(self.view, 1)
        mid.addWidget(self._build_side_panel())
        root.addLayout(mid, 1)

        # Bottom bar.
        bottom = QHBoxLayout()
        self.reset_btn = ArmedButton("Reset", "Click again to confirm",
                                     lambda: True)
        self.reset_btn.fired.connect(self.do_reset)
        self.status_label = QLabel("Open a GIF to begin.")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedWidth(140)
        self.progress.hide()
        self.export_btn = QPushButton("Export...")
        self.export_btn.clicked.connect(self.do_export)
        bottom.addWidget(self.reset_btn)
        bottom.addWidget(self.status_label, 1)
        bottom.addWidget(self.progress)
        bottom.addWidget(self.export_btn)
        root.addLayout(bottom)

        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._next_frame)

    def _build_side_panel(self):
        panel = QFrame()
        panel.setFrameShape(QFrame.Shape.StyledPanel)
        panel.setFixedWidth(290)
        v = QVBoxLayout(panel)

        v.addWidget(QLabel("<b>Aspect ratio</b>"))
        self.preset_combo = QComboBox()
        for name, _ in PRESETS:
            self.preset_combo.addItem(name)
        self.preset_combo.activated.connect(self._on_preset)
        v.addWidget(self.preset_combo)

        ratio_row = QHBoxLayout()
        ratio_row.addWidget(QLabel("Ratio"))
        self.ratio_edit = QLineEdit()
        self.ratio_edit.editingFinished.connect(self._on_ratio_edit)
        ratio_row.addWidget(self.ratio_edit)
        ratio_row.addWidget(QLabel(": 1"))
        v.addLayout(ratio_row)

        self.lock_check = QCheckBox("Lock aspect ratio")
        self.lock_check.toggled.connect(self._on_lock)
        v.addWidget(self.lock_check)

        v.addWidget(self._hline())
        v.addWidget(QLabel("<b>Crop (source pixels)</b>"))
        crop_form = QFormLayout()
        self.crop_x = self._spin()
        self.crop_y = self._spin()
        self.crop_w = self._spin()
        self.crop_h = self._spin()
        self.crop_x.valueChanged.connect(lambda: self._on_crop_field("x"))
        self.crop_y.valueChanged.connect(lambda: self._on_crop_field("y"))
        self.crop_w.valueChanged.connect(lambda: self._on_crop_field("w"))
        self.crop_h.valueChanged.connect(lambda: self._on_crop_field("h"))
        crop_form.addRow("X", self.crop_x)
        crop_form.addRow("Y", self.crop_y)
        crop_form.addRow("W", self.crop_w)
        crop_form.addRow("H", self.crop_h)
        v.addLayout(crop_form)

        v.addWidget(self._hline())
        self.discord_check = QCheckBox("Discord banner")
        self.discord_check.toggled.connect(self._on_discord)
        v.addWidget(self.discord_check)

        v.addWidget(self._hline())
        v.addWidget(QLabel("<b>Export resolution</b>"))
        exp_form = QFormLayout()
        self.exp_w = self._spin()
        self.exp_h = self._spin()
        self.exp_w.valueChanged.connect(lambda: self._on_export_field("w"))
        self.exp_h.valueChanged.connect(lambda: self._on_export_field("h"))
        exp_form.addRow("W", self.exp_w)
        exp_form.addRow("H", self.exp_h)
        v.addLayout(exp_form)
        self.match_btn = QPushButton("Match crop")
        self.match_btn.clicked.connect(self._on_match_crop)
        v.addWidget(self.match_btn)

        v.addWidget(self._hline())
        self.limit_check = QCheckBox("Limit file size")
        self.limit_check.toggled.connect(self._on_limit)
        v.addWidget(self.limit_check)
        budget_row = QHBoxLayout()
        budget_row.addWidget(QLabel("Budget"))
        self.budget_spin = QDoubleSpinBox()
        self.budget_spin.setRange(0.05, 500.0)
        self.budget_spin.setDecimals(2)
        self.budget_spin.setSingleStep(0.5)
        self.budget_spin.valueChanged.connect(self._on_budget)
        budget_row.addWidget(self.budget_spin)
        budget_row.addWidget(QLabel("MB"))
        v.addLayout(budget_row)

        v.addStretch(1)
        return panel

    @staticmethod
    def _spin():
        s = QSpinBox()
        s.setRange(1, 100000)
        s.setKeyboardTracking(False)
        return s

    @staticmethod
    def _hline():
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        return line

    # ---- effective lock / ratio -----------------------------------------
    def effective_locked(self):
        return self.locked or self.discord

    def effective_ratio(self):
        return DISCORD_RATIO if self.discord else self.ratio

    # ---- loading ---------------------------------------------------------
    def open_gif(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open GIF", "", "GIF images (*.gif);;All files (*)")
        if not path:
            return
        try:
            frames, durations, size = self._decode_gif(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Could not open GIF",
                                 f"This file could not be read as a GIF.\n\n{e}")
            return
        self.gif_path = path
        self.frames = frames
        self.durations = durations
        self.src_w, self.src_h = size
        self._defaults()
        self._set_loaded(True)
        self._update_info_label()
        self._start_preview()
        self._push_ui()
        self.dirty = True
        self.new_btn.disarm()
        self.reset_btn.disarm()

    @staticmethod
    def _decode_gif(path):
        im = Image.open(path)
        if (im.format or "").upper() != "GIF":
            raise ValueError("Not a GIF file.")
        frames, durations = [], []
        for frame in ImageSequence.Iterator(im):
            rgba = frame.convert("RGBA")
            frames.append(pil_to_qpixmap(rgba))
            d = frame.info.get("duration", 100)
            durations.append(d if d and d > 0 else 100)
        if not frames:
            raise ValueError("The GIF contains no frames.")
        return frames, durations, im.size

    def _defaults(self):
        """Reset every control to defaults, keeping the loaded GIF."""
        self.ratio = DEFAULT_RATIO
        self.locked = False
        self.discord = False
        self.limit_enabled = True
        self.budget_mb = DEFAULT_BUDGET_MB
        self.export_pinned = False
        self.crop = reshape_to_ratio(
            [0, 0, self.src_w, self.src_h], DEFAULT_RATIO,
            self.src_w, self.src_h)
        self.export = [self.crop[2], self.crop[3]]

    def _update_info_label(self):
        dur = sum(self.durations) / 1000.0
        fsize = human_size(os.path.getsize(self.gif_path))
        self.info_label.setText(
            f"{os.path.basename(self.gif_path)}  -  "
            f"{self.src_w}x{self.src_h} px  -  "
            f"{len(self.frames)} frames  -  {dur:.2f} s  -  {fsize}")

    def _start_preview(self):
        self.anim_timer.stop()
        self._frame_idx = 0
        self.scene.setSceneRect(0, 0, self.src_w, self.src_h)
        self.pixmap_item.setPixmap(self.frames[0])
        self._sync = True               # setRange can clamp + emit signals
        try:
            self.crop_x.setRange(0, self.src_w)
            self.crop_y.setRange(0, self.src_h)
            self.crop_w.setRange(MIN_CROP, self.src_w)
            self.crop_h.setRange(MIN_CROP, self.src_h)
        finally:
            self._sync = False
        self.crop_item.configure(self.src_w, self.src_h, self.crop)
        self.crop_item.show()
        self.view.fit()
        if len(self.frames) > 1:
            self.anim_timer.start(self.durations[0])

    def _next_frame(self):
        if not self.frames:
            return
        self._frame_idx = (self._frame_idx + 1) % len(self.frames)
        self.pixmap_item.setPixmap(self.frames[self._frame_idx])
        self.anim_timer.start(self.durations[self._frame_idx])

    def do_new(self):
        self.anim_timer.stop()
        self.gif_path = None
        self.frames = []
        self.durations = []
        self.src_w = self.src_h = 0
        self.pixmap_item.setPixmap(QPixmap())
        self.crop_item.hide()
        self.scene.setSceneRect(0, 0, 0, 0)
        self.dirty = False
        self._set_loaded(False)
        self.info_label.setText("No GIF loaded.")
        self.status_label.setText("Open a GIF to begin.")
        self._push_ui()

    # ---- enabling --------------------------------------------------------
    def _set_loaded(self, loaded):
        for w in (self.preset_combo, self.ratio_edit, self.lock_check,
                  self.crop_x, self.crop_y, self.crop_w, self.crop_h,
                  self.discord_check, self.exp_w, self.exp_h, self.match_btn,
                  self.limit_check, self.budget_spin):
            w.setEnabled(loaded)
        self.export_btn.setEnabled(loaded)
        self.reset_btn.setEnabled(loaded)

    def _apply_discord_enabled(self):
        """Discord mode greys the aspect / export / size-limit controls."""
        if not self.frames:
            return
        on = not self.discord
        for w in (self.preset_combo, self.ratio_edit, self.lock_check,
                  self.exp_w, self.exp_h, self.match_btn, self.limit_check):
            w.setEnabled(on)
        self.budget_spin.setEnabled(on and self.limit_enabled)

    # ---- the linked model ------------------------------------------------
    def _user_changed(self):
        """Mark dirty and disarm armed buttons on any user control change."""
        self.dirty = True
        self.reset_btn.disarm()
        self.new_btn.disarm()

    def _normalize_export(self):
        if self.discord:
            self.export = list(DISCORD_EXPORT)
        elif not self.export_pinned:
            self.export = [self.crop[2], self.crop[3]]

    def _push_ui(self):
        """Push the full state into every widget."""
        self._sync = True
        try:
            if self.frames:
                cx, cy, cw, ch = self.crop
                self.crop_x.setValue(cx)
                self.crop_y.setValue(cy)
                self.crop_w.setValue(cw)
                self.crop_h.setValue(ch)
                self.crop_item.set_crop(self.crop)
            R = self.effective_ratio()
            self.ratio_edit.setText(f"{R:.2f}")
            self.exp_w.setValue(self.export[0])
            self.exp_h.setValue(self.export[1])
            self.lock_check.setChecked(self.locked)
            self.discord_check.setChecked(self.discord)
            self.limit_check.setChecked(self.limit_enabled)
            self.budget_spin.setValue(self.budget_mb)
            # Preset combo reflects the current ratio.
            idx = len(PRESETS) - 1
            for i, (_, val) in enumerate(PRESETS):
                if val is not None and abs(R - val) < PRESET_TOL:
                    idx = i
                    break
            self.preset_combo.setCurrentIndex(idx)
        finally:
            self._sync = False
        self._apply_discord_enabled()
        self._update_status()

    def _update_status(self):
        if not self.frames:
            return
        scaling = tuple(self.export) != (self.crop[2], self.crop[3])
        if scaling:
            txt = f"Scaling to {self.export[0]}x{self.export[1]}"
        else:
            txt = "Crop only - no scaling"
        if self.limit_enabled:
            txt += f"  -  size limit {self.budget_mb:g} MB"
        self.status_label.setText(txt)

    # ---- crop from drag --------------------------------------------------
    def on_crop_dragged(self, new_crop):
        self.crop = list(new_crop)
        if not self.effective_locked():
            self.ratio = self.crop[2] / self.crop[3]
        self._normalize_export()
        self._user_changed()
        self._push_ui()

    # ---- side-panel handlers --------------------------------------------
    def _on_preset(self, index):
        if self._sync or not self.frames:
            return
        val = PRESETS[index][1]
        if val is None:                 # "Custom" -- no change
            self._push_ui()
            return
        self.ratio = val
        self.crop = reshape_to_ratio(self.crop, val, self.src_w, self.src_h)
        self._normalize_export()
        self._user_changed()
        self._push_ui()

    def _on_ratio_edit(self):
        if self._sync or not self.frames:
            return
        try:
            val = float(self.ratio_edit.text().replace(":", "").strip())
        except ValueError:
            self._push_ui()
            return
        if val <= 0:
            self._push_ui()
            return
        self.ratio = val
        self.crop = reshape_to_ratio(self.crop, val, self.src_w, self.src_h)
        if self.export_pinned:
            self.export[1] = max(1, round(self.export[0] / val))
        self._normalize_export()
        self._user_changed()
        self._push_ui()

    def _on_lock(self, checked):
        if self._sync:
            return
        self.locked = checked
        if checked:                     # freeze the ratio as it is now
            self.ratio = self.crop[2] / self.crop[3]
        self._user_changed()
        self._push_ui()

    def _on_crop_field(self, which):
        if self._sync or not self.frames:
            return
        x, y, w, h = self.crop
        sw, sh = self.src_w, self.src_h
        if which in ("x", "y"):
            x = self.crop_x.value()
            y = self.crop_y.value()
            self.crop = clamp_rect(x, y, w, h, sw, sh)
        else:
            locked = self.effective_locked()
            R = self.effective_ratio()
            if which == "w":
                w = self.crop_w.value()
                h = round(w / R) if locked else h
            else:
                h = self.crop_h.value()
                w = round(h * R) if locked else w
            if locked:
                self.crop = clamp_ratio_rect(x, y, w, h, R, sw, sh)
            else:
                self.crop = clamp_rect(x, y, w, h, sw, sh)
                self.ratio = self.crop[2] / self.crop[3]
        self._normalize_export()
        self._user_changed()
        self._push_ui()

    def _on_export_field(self, which):
        if self._sync or not self.frames:
            return
        R = self.effective_ratio()
        self.export_pinned = True
        if which == "w":
            ow = self.exp_w.value()
            self.export = [ow, max(1, round(ow / R))]
        else:
            oh = self.exp_h.value()
            self.export = [max(1, round(oh * R)), oh]
        self._user_changed()
        self._push_ui()

    def _on_match_crop(self):
        if not self.frames:
            return
        self.export_pinned = False
        self.export = [self.crop[2], self.crop[3]]
        self._user_changed()
        self._push_ui()

    def _on_discord(self, checked):
        if self._sync:
            return
        self.discord = checked
        if checked:
            self.ratio = DISCORD_RATIO
            self.crop = reshape_to_ratio(self.crop, DISCORD_RATIO,
                                         self.src_w, self.src_h)
            self.export = list(DISCORD_EXPORT)
            self.export_pinned = True
            self.limit_enabled = True
            self.budget_mb = DISCORD_BUDGET_MB
        else:
            self.export_pinned = False
            self.export = [self.crop[2], self.crop[3]]
        self._user_changed()
        self._push_ui()

    def _on_limit(self, checked):
        if self._sync:
            return
        self.limit_enabled = checked
        self._user_changed()
        self._push_ui()

    def _on_budget(self, value):
        if self._sync:
            return
        self.budget_mb = value
        self._user_changed()
        self._update_status()

    # ---- reset -----------------------------------------------------------
    def do_reset(self):
        if not self.frames:
            return
        self._defaults()
        self.dirty = True
        self._push_ui()

    # ---- export ----------------------------------------------------------
    def do_export(self):
        if not self.frames:
            return
        for tool, path in (("ffmpeg.exe", FFMPEG), ("gifsicle.exe", GIFSICLE)):
            if not os.path.exists(path):
                QMessageBox.critical(
                    self, "Missing bundled tool",
                    f"'{tool}' was not found.\n\nExpected location:\n"
                    f"{os.path.join(_app_dir(), 'bin')}\n\n"
                    f"Run 'python fetch_binaries.py' for local development.")
                return
        base = os.path.splitext(os.path.basename(self.gif_path))[0]
        dest, _ = QFileDialog.getSaveFileName(
            self, "Export GIF", f"{base}_banner.gif",
            "GIF images (*.gif)")
        if not dest:
            return
        self._export_dest = dest
        self._run_pipeline(K=1)

    def _run_pipeline(self, K):
        budget_bytes = int(self.budget_mb * 1024 * 1024)
        self.export_btn.setEnabled(False)
        self.progress.show()
        self._worker = ExportWorker(
            self.gif_path, self._export_dest, list(self.crop),
            list(self.export), self.limit_enabled, budget_bytes, K)
        self._worker.progress.connect(self.status_label.setText)
        self._worker.done.connect(self._on_export_done)
        self._worker.failed.connect(self._on_export_failed)
        self._worker.impossible.connect(self._on_export_impossible)
        self._worker.start()

    def _export_finished_ui(self):
        self.progress.hide()
        self.export_btn.setEnabled(bool(self.frames))
        self._worker = None

    def _on_export_done(self, result):
        self._export_finished_ui()
        self.dirty = False
        if result["lossy"] is None:
            fidelity = "lossless"
        else:
            fidelity = f"--lossy={result['lossy']}"
        msg = (f"Exported successfully.\n\n"
               f"File: {result['path']}\n"
               f"Dimensions: {result['ow']}x{result['oh']}\n"
               f"Frames: {result['frames']}\n"
               f"File size: {human_size(result['size'])}\n"
               f"Fidelity: {fidelity}")
        self.status_label.setText(
            f"Exported {result['ow']}x{result['oh']}  -  "
            f"{result['frames']} frames  -  "
            f"{human_size(result['size'])}  -  {fidelity}")
        QMessageBox.information(self, "Export complete", msg)

    def _on_export_failed(self, message):
        self._export_finished_ui()
        self.status_label.setText("Export failed.")
        QMessageBox.critical(self, "Export failed", message)

    def _on_export_impossible(self, data):
        self._export_finished_ui()
        self.status_label.setText("Budget unreachable - choose a reduction.")
        dlg = ImpossibleDialog(self, data["budget"], data["achievable"],
                               data["K"], len(self.frames))
        dlg.exec()
        if dlg.chosen_K is not None:
            self._run_pipeline(K=dlg.chosen_K)
        else:
            self.status_label.setText("Export cancelled.")


def main():
    app = QApplication(sys.argv)
    icon_path = os.path.join(_app_dir(), "gifslice.ico")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
