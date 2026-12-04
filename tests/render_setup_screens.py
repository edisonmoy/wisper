"""Render the setup-flow snapshots from test_setup_e2e.py as PNG wireframes.

    WISPER_SNAPSHOT_DIR=/tmp/snaps pytest tests/test_setup_e2e.py
    python tests/render_setup_screens.py /tmp/snaps

Draws every visible view at its real frame, size and font on a simulated
desktop (menu bar, System Settings window, the mic permission prompt). Text
is set in DejaVu Sans, which runs wider than Apple's SF font — so if a label
fits here it fits on a Mac. Labels whose text overflows their frame are
outlined in red and listed on stdout: that's the automated part of the check.
"""

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
SCALE = 1.0

COLORS = {
    "controlAccentColor": (10, 132, 255),
    "systemGreenColor": (52, 199, 89),
    "systemOrangeColor": (255, 149, 0),
    "secondaryLabelColor": (128, 128, 133),
    "tertiaryLabelColor": (174, 174, 178),
}
SYMBOLS = {
    "checkmark.circle.fill": "✓",
    "exclamationmark.circle.fill": "!",
    "hourglass": "…",
    "waveform": "~",
    "mic.fill": "●",
    "lock.fill": "▣",
    "bolt.fill": "ϟ",
}

_fonts = {}


def font(size, bold=False):
    key = (round(size * SCALE), bold)
    if key not in _fonts:
        _fonts[key] = ImageFont.truetype(FONT_BOLD if bold else FONT, key[0])
    return _fonts[key]


def wrap(draw, text, fnt, width):
    lines = []
    for para in (text or "").split("\n"):
        words, line = para.split(" "), ""
        for word in words:
            trial = f"{line} {word}".strip()
            if draw.textlength(trial, font=fnt) <= width or not line:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


class Canvas:
    def __init__(self, state):
        self.state = state
        _, _, self.sw, self.sh = state["screen"]
        self.img = Image.new("RGB", (int(self.sw * SCALE), int(self.sh * SCALE)), (62, 76, 112))
        self.d = ImageDraw.Draw(self.img)
        self.problems = []

    def box(self, x, y, w, h):
        """AppKit (bottom-left origin) rect → PIL box."""
        return [x * SCALE, (self.sh - y - h) * SCALE, (x + w) * SCALE, (self.sh - y) * SCALE]

    def text(self, x, y, w, h, text, size=13, bold=False, color=(29, 29, 31), center=False):
        fnt = font(size, bold)
        lines = wrap(self.d, text, fnt, w * SCALE)
        line_h = size * 1.25 * SCALE
        x0, top, x1, bottom = self.box(x, y, w, h)
        for i, line in enumerate(lines):
            lw = self.d.textlength(line, font=fnt)
            tx = x0 + (w * SCALE - lw) / 2 if center else x0
            self.d.text((tx, top + i * line_h), line, font=fnt, fill=color)
        overflow = len(lines) * line_h > (bottom - top) + 2 * SCALE
        return lines, overflow

    def desktop(self):
        d, s = self.d, self.state
        d.rectangle([0, 0, self.sw * SCALE, s["menu_bar"] * SCALE], fill=(236, 236, 240))
        d.text(
            (16 * SCALE, 10 * SCALE),
            "  Finder   File   Edit   View",
            font=font(13, True),
            fill=(0, 0, 0),
        )
        d.text(
            ((self.sw - 190) * SCALE, 10 * SCALE),
            "▁▃▅▃▁    Wed 9:41",
            font=font(13),
            fill=(0, 0, 0),
        )
        if s["settings"]:
            self.settings(*s["settings"])
        if s["mic_prompt"]:
            self.mic_prompt()

    def settings(self, qx, qy, w, h):
        y = self.sh - qy - h  # Quartz top-left → AppKit bottom-left
        b = self.box(qx, y, w, h)
        self.d.rounded_rectangle(b, 12 * SCALE, fill=(246, 246, 246), outline=(190, 190, 195))
        self.d.rectangle([b[0], b[1] + 12, b[0] + 215 * SCALE, b[3] - 12], fill=(232, 232, 236))
        pane = self.state["settings_pane"] or ""
        title = next((n for n in ("Accessibility", "Microphone", "Keyboard") if n in pane), "Sound")
        sidebar = [
            "Wi-Fi",
            "Bluetooth",
            "Network",
            "",
            "General",
            "Appearance",
            "Keyboard",
            "Sound",
            "Privacy & Security",
        ]
        for i, item in enumerate(sidebar):
            self.d.text(
                (b[0] + 22 * SCALE, b[1] + (52 + i * 26) * SCALE),
                item,
                font=font(13),
                fill=(40, 40, 40),
            )
        cx = b[0] + 235 * SCALE
        self.d.text(
            (cx, b[1] + 16 * SCALE),
            f"System Settings — {title}",
            font=font(15, True),
            fill=(30, 30, 30),
        )
        if title == "Accessibility":
            rows = [("Raycast", True)]
            if self.state.get("ax_listed"):
                rows.append(("Wisper", self.state.get("ax_switch")))
            self.list_rows(cx, b, rows, "+  −")
        elif title == "Microphone":
            self.list_rows(cx, b, [("zoom.us", True), ("Wisper", False)], "")
        elif title == "Keyboard":
            self.d.text(
                (cx, b[1] + 70 * SCALE),
                "Press 🌐 key to:   [ Show Emoji & Symbols ▾ ]",
                font=font(13),
                fill=(30, 30, 30),
            )

    def list_rows(self, cx, b, rows, footer):
        top = b[1] + 64 * SCALE
        right = b[2] - 24 * SCALE
        for i, (name, on) in enumerate(rows):
            y = top + i * 40 * SCALE
            self.d.rounded_rectangle(
                [cx, y, right, y + 36 * SCALE], 6, fill=(255, 255, 255), outline=(220, 220, 224)
            )
            self.d.text((cx + 14 * SCALE, y + 10 * SCALE), name, font=font(13), fill=(30, 30, 30))
            tx = right - 54 * SCALE
            self.d.rounded_rectangle(
                [tx, y + 9 * SCALE, tx + 38 * SCALE, y + 27 * SCALE],
                9 * SCALE,
                fill=(52, 199, 89) if on else (200, 200, 204),
            )
            knob = tx + (21 if on else 2) * SCALE
            self.d.ellipse([knob, y + 11 * SCALE, knob + 15 * SCALE, y + 25 * SCALE], fill="white")
        if footer:
            self.d.text(
                (cx, top + len(rows) * 40 * SCALE + 6), footer, font=font(15), fill=(90, 90, 90)
            )

    def mic_prompt(self):
        w, h = 260, 220
        x, y = (self.sw - w) / 2, (self.sh - h) / 2 + 80
        b = self.box(x, y, w, h)
        self.d.rounded_rectangle(b, 12 * SCALE, fill=(240, 240, 242), outline=(170, 170, 175))
        self.text(
            x + 20,
            y + 80,
            w - 40,
            110,
            "“Wisper” would like to access the microphone.",
            13,
            True,
            center=True,
        )
        self.text(
            x + 20,
            y + 50,
            w - 40,
            40,
            "Wisper records audio for speech-to-text transcription.",
            11,
            center=True,
        )
        for i, (label, fill) in enumerate(
            (("Don't Allow", (225, 225, 228)), ("Allow", (10, 132, 255)))
        ):
            bx = x + 20 + i * 115
            self.d.rounded_rectangle(self.box(bx, y + 14, 105, 26), 6 * SCALE, fill=fill)
            self.text(
                bx,
                y + 14 - 4,
                105,
                26,
                label,
                12,
                color=(255, 255, 255) if i else (0, 0, 0),
                center=True,
            )

    def window(self, win):
        ox, oy = win["origin"]
        ww, wh = win["size"]
        panel = win["kind"] == "panel"
        # A titled panel's content sits below its ~22 pt title bar; full-size-content
        # windows (the setup guide) draw under theirs.
        b = self.box(ox, oy, ww, wh + (22 if panel else 0))
        shadow = [b[0] + 4, b[1] + 8, b[2] + 4, b[3] + 8]
        self.d.rounded_rectangle(shadow, 12 * SCALE, fill=(40, 40, 50))
        self.d.rounded_rectangle(b, 12 * SCALE, fill=(255, 255, 255), outline=(180, 180, 186))
        # Title bar: traffic lights (a utility panel's are smaller and it shows its title).
        for i, c in enumerate([(255, 95, 87), (254, 188, 46), (40, 200, 64)][: 1 if panel else 3]):
            cx, cy = b[0] + (14 + i * 20) * SCALE, b[1] + 14 * SCALE
            r = (5 if panel else 6) * SCALE
            self.d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=c)
        if panel:
            self.d.text(
                (b[0] + 30 * SCALE, b[1] + 6 * SCALE),
                win["title"] or "",
                font=font(11),
                fill=(120, 120, 120),
            )
        for v in win["views"]:
            self.view(v, ox, oy)

    def view(self, v, ox, oy):
        x, y, w, h = v["frame"]
        x, y = x + ox, y + oy
        kind = v["kind"]
        tint = COLORS.get(v.get("tint") or "", (60, 60, 67))
        if kind in ("icon",):
            b = self.box(x, y, w, h)
            self.d.rounded_rectangle(b, w * 0.22 * SCALE, fill=(40, 40, 60))
            cx = (b[0] + b[2]) / 2
            for i, bh in enumerate([0.25, 0.45, 0.65, 0.45, 0.25]):
                bx = cx + (i - 2) * w * 0.12 * SCALE
                self.d.rounded_rectangle(
                    [
                        bx - w * 0.04 * SCALE,
                        (b[1] + b[3]) / 2 - bh * h * SCALE / 2,
                        bx + w * 0.04 * SCALE,
                        (b[1] + b[3]) / 2 + bh * h * SCALE / 2,
                    ],
                    2,
                    fill=(255, 255, 255),
                )
        elif kind == "image" and v.get("image"):
            img = v["image"]
            name = img[1] if isinstance(img, list) else str(img)
            if name.endswith(".circle") and name[0].isdigit():
                b = self.box(x, y, w, h)
                self.d.ellipse(b, outline=tint, width=max(1, int(2 * SCALE)))
                self.text(x, y + 2, w, h, name.split(".")[0], h * 0.55, True, tint, center=True)
            else:
                b = self.box(x, y, w, h)
                self.d.ellipse(b, fill=tint)
                self.text(
                    x,
                    y + 2,
                    w,
                    h,
                    SYMBOLS.get(name, "•"),
                    h * 0.6,
                    True,
                    (255, 255, 255),
                    center=True,
                )
        elif kind == "dragtile":
            self.d.rounded_rectangle(self.box(x, y, w, h), 8, outline=(10, 132, 255), width=1)
        elif kind == "view":  # layer-backed container (the keycap)
            self.d.rounded_rectangle(
                self.box(x, y, w, h),
                14 * SCALE,
                fill=(248, 248, 250),
                outline=(174, 174, 178),
                width=2,
            )
        elif kind == "meter":
            b = self.box(x, y, w, h)
            self.d.rounded_rectangle(b, 4, fill=(225, 225, 230))
            level = v.get("value") or 0
            if level:
                self.d.rounded_rectangle(
                    [b[0], b[1], b[0] + (b[2] - b[0]) * level, b[3]], 4, fill=(52, 199, 89)
                )
        elif kind == "button":
            accent = v.get("bezel") == "controlAccentColor"
            fill = (10, 132, 255) if accent else (232, 232, 236)
            if not v.get("enabled", True):
                fill = (200, 220, 245) if accent else (242, 242, 244)
            self.d.rounded_rectangle(
                self.box(x, y + 2, w, h - 4), 6 * SCALE, fill=fill, outline=(200, 200, 205)
            )
            color = (255, 255, 255) if accent else (29, 29, 31)
            if not v.get("enabled", True):
                color = (160, 160, 165)
            fnt = font(13)
            if self.d.textlength(v["text"] or "", font=fnt) > w * SCALE - 12:
                self.flag(x, y, w, h, f"button text too wide: {v['text']!r}")
            self.text(x, y - 5, w, h, v["text"], 13, color=color, center=True)
        elif kind == "textfield":
            self.d.rounded_rectangle(
                self.box(x, y, w, h), 6, fill=(250, 250, 252), outline=(200, 200, 205)
            )
            text = v["text"] or v.get("placeholder") or ""
            size = (v.get("font") or [0, 13])[1]
            self.text(
                x + 8,
                y - 6,
                w - 16,
                h - 6,
                text,
                size,
                color=(29, 29, 31) if v["text"] else (170, 170, 175),
            )
        elif kind == "label" and v["text"]:
            _, size, bold = v.get("font") or ("font", 13, False)
            color = COLORS.get(v.get("color") or "", (29, 29, 31))
            _, overflow = self.text(
                x, y, w, h, v["text"], size, bold, color, center=v.get("align") == 2
            )
            if overflow:
                self.flag(x, y, w, h, f"text overflows its frame: {v['text'][:60]!r}")

    def flag(self, x, y, w, h, msg):
        self.d.rectangle(self.box(x, y, w, h), outline=(255, 0, 0), width=2)
        self.problems.append(msg)

    def check_window_overlap(self):
        wins = self.state["windows"]
        rects = [(w["kind"], (*w["origin"], *w["size"])) for w in wins]
        if self.state["settings"]:
            qx, qy, w, h = self.state["settings"]
            rects.append(("System Settings", (qx, self.sh - qy - h, w, h)))
        for i, (ka, a) in enumerate(rects):
            if a[0] < 0 or a[1] < 0 or a[0] + a[2] > self.sw or a[1] + a[3] > self.sh - 37:
                self.problems.append(f"{ka} runs off screen: {a}")
            for kb, b in rects[i + 1 :]:
                if "panel" in (ka, kb) and (
                    a[0] < b[0] + b[2]
                    and b[0] < a[0] + a[2]
                    and a[1] < b[1] + b[3]
                    and b[1] < a[1] + a[3]
                ):
                    self.problems.append(f"Settings card overlaps {kb if ka == 'panel' else ka}")


def render(path, out_dir):
    state = json.loads(Path(path).read_text())
    c = Canvas(state)
    c.desktop()
    for win in state["windows"]:
        c.window(win)
    c.check_window_overlap()
    out = out_dir / (Path(path).stem + ".png")
    c.img.save(out)
    return out, c.problems


def main(snap_dir, out_dir=None):
    snap_dir = Path(snap_dir)
    out_dir = Path(out_dir or snap_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    total = 0
    for path in sorted(snap_dir.glob("*.json")):
        out, problems = render(path, out_dir)
        total += len(problems)
        print(f"{'✗' if problems else '✓'} {out.name}")
        for p in problems:
            print(f"    {p}")
    print(f"\n{total} layout problem(s)")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
