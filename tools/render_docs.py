"""Рисует картинки для README из examples/demo-run.json (результат tools/demo.py).

    FONTS_DIR=/path/to/fonts python tools/render_docs.py

Нужны шрифты Fira Sans (OFL, Google Fonts) и Noto Color Emoji.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = Path(os.environ.get("FONTS_DIR", "/tmp/fonts"))
EMOJI_FONT = os.environ.get("EMOJI_FONT", "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf")
DOCS = ROOT / "docs"

_EMOJI = re.compile("(?:[\U0001f000-\U0001faff☀-➿⬀-⯿⌀-⏿]️?(?:‍[\U0001f000-\U0001faff☀-➿]️?)*)")


@lru_cache
def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), size)


@lru_cache
def emoji_img(ch: str, size: int) -> Image.Image:
    f = ImageFont.truetype(EMOJI_FONT, 109)
    im = Image.new("RGBA", (136, 128), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((0, 0), ch, font=f, embedded_color=True)
    im = im.crop(im.getbbox() or (0, 0, 1, 1))
    ratio = size / max(im.size)
    return im.resize((max(1, int(im.width * ratio)), max(1, int(im.height * ratio))), Image.LANCZOS)


def runs(text: str):
    pos = 0
    for m in _EMOJI.finditer(text):
        if m.start() > pos:
            yield False, text[pos : m.start()]
        yield True, m.group()
        pos = m.end()
    if pos < len(text):
        yield False, text[pos:]


def width(text: str, f: ImageFont.FreeTypeFont) -> float:
    return sum(f.size * 1.2 if is_e else f.getlength(t) for is_e, t in runs(text))


def draw_rich(img: Image.Image, xy, text: str, f, fill) -> None:
    d = ImageDraw.Draw(img)
    x, y = xy
    for is_e, t in runs(text):
        if is_e:
            em = emoji_img(t.replace("️", "") if len(t) > 1 and t.endswith("️") else t, int(f.size * 1.0))
            asc = f.getmetrics()[0]
            img.paste(em, (int(x + f.size * 0.05), int(y + asc - em.height + f.size * 0.12)), em)
            x += f.size * 1.2
        else:
            d.text((x, y), t, font=f, fill=fill)
            x += f.getlength(t)


def wrap(text: str, f, max_w: float) -> list[str]:
    text = re.sub(r"(\d) (\d{3})", "\\1\u00a0\\2", text)  # «1 290 грн» не разрываем
    lines: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split(" "):
            cand = f"{cur} {word}" if cur else word
            if width(cand, f) <= max_w:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


def rounded(d: ImageDraw.ImageDraw, box, r, fill=None, outline=None, w=1):
    d.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=w)


# ---------------------------------------------------------------- Instagram Direct

IG_W = 620


def direct_screen(username: str, events: list[dict], title_note: str) -> Image.Image:
    body = font("FiraSans-Regular.ttf", 23)
    small = font("FiraSans-Regular.ttf", 17)
    bold = font("FiraSans-SemiBold.ttf", 24)
    pad, bubble_max = 22, 400
    items = []  # (kind, payload, height)
    last_time = None
    for ev in events:
        t = ev["time"]
        if t != last_time:
            items.append(("time", t, 40))
            last_time = t
        lines = wrap(ev["text"].replace("  [кнопка]", ""), body, bubble_max - 36)
        h = len(lines) * 31 + 24
        if ev["who"] == "manager":
            h += 24
        items.append(("msg", (ev, lines), h + 8))
        if ev["buttons"]:
            items.append(("qr", ev["buttons"], 0))
    # быстрые ответы: раскладываем по строкам
    qr_layouts = {}
    for i, (kind, payload, _) in enumerate(items):
        if kind == "qr":
            rows, row, x = [], [], 0
            for b in payload:
                bw = width(b, small) + 36
                if x + bw > IG_W - 2 * pad and row:
                    rows.append(row)
                    row, x = [], 0
                row.append((b, bw))
                x += bw + 10
            rows.append(row)
            qr_layouts[i] = rows
            items[i] = (kind, payload, len(rows) * 50 + 6)
    header_h = 104
    H = header_h + sum(h for *_, h in items) + 30
    img = Image.new("RGB", (IG_W, H), "white")
    d = ImageDraw.Draw(img)
    # шапка
    d.rectangle((0, 0, IG_W, header_h), fill="white")
    d.line((0, header_h, IG_W, header_h), fill="#e6e6e6", width=2)
    d.ellipse((pad, 24, pad + 56, 80), fill="#e9dccb")
    initial = username[0].upper()
    d.text((pad + 28, 52), initial, font=bold, fill="#8a6a45", anchor="mm")
    d.text((pad + 74, 28), username, font=bold, fill="#111")
    d.text((pad + 74, 60), title_note, font=small, fill="#8e8e8e")
    y = header_h + 10
    for i, (kind, payload, h) in enumerate(items):
        if kind == "time":
            d.text((IG_W / 2, y + 20), payload, font=small, fill="#8e8e8e", anchor="mm")
        elif kind == "msg":
            ev, lines = payload
            bw = max(width(line, body) for line in lines) + 36
            mine = ev["who"] != "client"
            bh = len(lines) * 31 + 24
            top = y
            if ev["who"] == "manager":
                label = "менеджер" + (" · тег HUMAN_AGENT" if ev.get("tag") else "")
                d.text((IG_W - pad, y + 2), label, font=small, fill="#8e8e8e", anchor="ra")
                top += 24
            x0 = IG_W - pad - bw if mine else pad
            if mine:
                fill = "#3797f0" if ev["who"] == "bot" else "#7b4fd6"
                color = "white"
            else:
                fill, color = "#efefef", "#111"
            rounded(d, (x0, top, x0 + bw, top + bh), 22, fill=fill)
            for k, line in enumerate(lines):
                draw_rich(img, (x0 + 18, top + 10 + k * 31), line, body, color)
        elif kind == "qr":
            yy = y
            for row in qr_layouts[i]:
                total = sum(bw for _, bw in row) + 10 * (len(row) - 1)
                x = IG_W - pad - total
                for b, bw in row:
                    rounded(d, (x, yy, x + bw, yy + 40), 20, outline="#3797f0", w=2, fill="white")
                    tx = x + (bw - width(b, small)) / 2
                    draw_rich(img, (tx, yy + 9), b, small, "#3797f0")
                    x += bw + 10
                yy += 50
        y += h
    return img


def render_direct(run: dict) -> None:
    olena, andrii = "1180000000000001", "1180000000000002"
    a = direct_screen(run["usernames"][olena], run["dialogs"][olena], "ціна → заявка за 4 повідомлення")
    b = direct_screen(run["usernames"][andrii], run["dialogs"][andrii], "фото → менеджер → бот повертається")
    gap, margin = 36, 40
    W = a.width + b.width + gap + 2 * margin
    H = max(a.height, b.height) + 2 * margin + 50
    canvas = Image.new("RGB", (W, H), "#f3efe8")
    d = ImageDraw.Draw(canvas)
    cap = font("FiraSans-Medium.ttf", 22)
    for k, (im, text) in enumerate([(a, "Олена: заявка"), (b, "Андрій: передача менеджеру")]):
        x = margin + k * (a.width + gap)
        d.text((x + 4, margin - 4), text, font=cap, fill="#5b5148")
        rounded(d, (x - 2, margin + 34, x + im.width + 2, margin + 36 + im.height + 2), 26, fill="#d8d0c4")
        mask = Image.new("L", im.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, im.width - 1, im.height - 1), radius=24, fill=255)
        canvas.paste(im, (x, margin + 36), mask)
    canvas.save(DOCS / "direct-chat.png", optimize=True)


# ---------------------------------------------------------------- Telegram


def render_telegram(run: dict) -> None:
    W = 760
    body = font("FiraSans-Regular.ttf", 21)
    bold = font("FiraSans-SemiBold.ttf", 21)
    small = font("FiraSans-Regular.ttf", 16)
    msgs = [m for m in run["telegram"] if m["kind"] == "message"]
    pressed = [m for m in run["telegram"] if m["kind"] == "pressed"]
    # уведомление о заявке Олены и передача Андрія
    chosen = [next(m for m in msgs if "#1" in m["text"]), next(m for m in msgs if "andrii" in m["text"])]
    blocks = []
    for m in chosen:
        lines = []
        for raw in m["text"].split("\n"):
            lines += wrap(raw, body, W - 170) if raw else [""]
        blocks.append((m, lines))
    H = 90 + sum(len(lines) * 29 + 40 + 60 + 40 for _, lines in blocks) + (60 if pressed else 0) + 20
    img = Image.new("RGB", (W, H), "#9fc39b")
    d = ImageDraw.Draw(img)
    # лёгкий узор фона
    for yy in range(0, H, 46):
        for xx in range((yy // 46) % 2 * 23, W, 46):
            d.ellipse((xx, yy, xx + 4, yy + 4), fill="#94b98f")
    d.rectangle((0, 0, W, 70), fill="#ffffff")
    d.ellipse((20, 12, 66, 58), fill="#5b8def")
    draw_rich(img, (31, 22), "🤖", font("FiraSans-Regular.ttf", 24), "white")
    d.text((80, 14), "Тепло Home · заявки", font=font("FiraSans-SemiBold.ttf", 22), fill="#111")
    d.text((80, 42), "бот і 3 менеджери", font=small, fill="#7d8b99")
    y = 90
    for m, lines in blocks:
        bh = len(lines) * 29 + 40
        rounded(d, (20, y, W - 60, y + bh), 16, fill="white")
        for k, line in enumerate(lines):
            f = bold if k == 0 else body
            draw_rich(img, (38, y + 16 + k * 29), line, f, "#111")
        d.text((W - 76, y + bh - 26), m["time"].split(" ")[1], font=small, fill="#9aa5b1", anchor="ra")
        y += bh + 6
        for b in m["buttons"]:
            rounded(d, (20, y, W - 60, y + 46), 12, fill="#5d8f5a")
            tw = width(b, bold)
            draw_rich(img, ((W - 40 - tw) / 2, y + 11), b, bold, "white")
            y += 54
        y += 34
    if pressed:
        note = pressed[0]["text"] + " (Андрій)"
        tw = width(note, small) + 40
        rounded(d, ((W - tw) / 2, y - 10, (W + tw) / 2, y + 26), 18, fill="#6f9a6b")
        draw_rich(img, ((W - tw) / 2 + 20, y - 2), note, small, "white")
    img = img.crop((0, 0, W, min(H, y + 40)))
    img.save(DOCS / "telegram.png", optimize=True)


# ---------------------------------------------------------------- Google Таблица


def render_sheet(run: dict) -> None:
    head = ["", "A", "B", "C", "D", "E", "F", "G", "H"]
    cols = ["№", "Дата", "Ім'я", "Телефон", "Що хоче", "Instagram", "Питав про", "Статус"]
    widths = [46, 50, 170, 110, 190, 440, 210, 120, 90]
    f = font("FiraSans-Regular.ttf", 18)
    fb = font("FiraSans-SemiBold.ttf", 18)
    rows = []
    for lead in run["leads"]:
        p = lead["phone"].lstrip("+")
        phone = f"+{p[:2]} {p[2:5]} {p[5:8]} {p[8:10]} {p[10:]}"
        names = {
            "price": "ціни",
            "delivery": "доставка",
            "stock": "наявність",
            "hours": "графік",
            "payment": "оплата",
            "returns": "повернення",
        }
        rows.append(
            [
                str(lead["id"]),
                lead["created"],
                lead["name"],
                phone,
                lead["want"],
                "@" + lead["username"],
                ", ".join(names.get(i, i) for i in lead["interests"]),
                "нова",
            ]
        )
    W = sum(widths)
    rh = 38
    top = 92
    H = top + rh * (len(rows) + 2) + 60
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 54), fill="#f8fafd")
    d.rectangle((14, 12, 44, 42), fill="#1e8e3e")
    d.rectangle((20, 18, 38, 36), outline="white", width=2)
    d.line((20, 27, 38, 27), fill="white", width=2)
    d.line((29, 18, 29, 36), fill="white", width=2)
    d.text((58, 14), "Заявки з Instagram Direct", font=font("FiraSans-Regular.ttf", 21), fill="#1f1f1f")
    d.rectangle((0, 54, W, top - 2), fill="#ffffff")
    d.text((14, 62), "fx", font=fb, fill="#8a8a8a")
    d.line((0, top - 1, W, top - 1), fill="#c7c7c7")
    x = 0
    for i, w in enumerate(widths):
        d.rectangle((x, top, x + w, top + rh), fill="#f8f9fa", outline="#c7c7c7")
        d.text((x + w / 2, top + rh / 2), head[i], font=f, fill="#5f6368", anchor="mm")
        x += w
    for r in range(len(rows) + 1):
        y = top + rh * (r + 1)
        x = 0
        d.rectangle((0, y, widths[0], y + rh), fill="#f8f9fa", outline="#c7c7c7")
        d.text((widths[0] / 2, y + rh / 2), str(r + 1), font=f, fill="#5f6368", anchor="mm")
        x = widths[0]
        values = cols if r == 0 else rows[r - 1]
        for c, w in enumerate(widths[1:]):
            fill = "#e6f4ea" if r == 0 else "white"
            d.rectangle((x, y, x + w, y + rh), fill=fill, outline="#e2e2e2")
            text = values[c] if c < len(values) else ""
            ff = fb if r == 0 else f
            while ff.getlength(text) > w - 16 and len(text) > 3:
                text = text[:-2] + "…" if not text.endswith("…") else text[:-2] + "…"
            d.text((x + 8, y + rh / 2), text, font=ff, fill="#1f1f1f", anchor="lm")
            x += w
    d.rectangle((widths[0], top + rh, widths[0] + widths[1], top + 2 * rh), outline="#1a73e8", width=2)
    d.rectangle((0, H - 44, W, H), fill="#f8f9fa")
    d.text((14, H - 33), "Заявки", font=fb, fill="#188038")
    img.save(DOCS / "sheet.png", optimize=True)


def main() -> None:
    run = json.loads((ROOT / "examples" / "demo-run.json").read_text(encoding="utf-8"))
    DOCS.mkdir(exist_ok=True)
    render_direct(run)
    render_telegram(run)
    render_sheet(run)
    print("docs/direct-chat.png, docs/telegram.png, docs/sheet.png")


if __name__ == "__main__":
    main()
