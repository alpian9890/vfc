"""Captcha rendering (grid sheet, red dot) and solver helpers."""

from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path

GRID_STEP = 50
SCALE = 4

def pillow():
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    return Image, ImageDraw, ImageFont

def available() -> bool:
    return pillow() is not None

def grid_sheet(raw: bytes, width: int, height: int) -> bytes | None:
    """Upscaled copy with labelled gridlines so a human can name a coordinate."""
    lib = pillow()
    if lib is None:
        return None
    Image, ImageDraw, ImageFont = lib

    image = Image.open(BytesIO(raw)).convert("RGB")
    if image.size != (width, height):
        image = image.resize((width, height), Image.LANCZOS)
    canvas = image.resize((width * SCALE, height * SCALE), Image.LANCZOS)
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 18)
    except OSError:
        font = ImageFont.load_default()
    for x in range(0, width + 1, GRID_STEP):
        px = x * SCALE
        draw.line([px, 0, px, height * SCALE], fill=(0, 255, 0), width=1)
        draw.text((px + 2, 2), str(x), fill=(0, 255, 0), font=font, stroke_width=2, stroke_fill=(0, 0, 0))
    for y in range(0, height + 1, GRID_STEP):
        py = y * SCALE
        draw.line([0, py, width * SCALE, py], fill=(0, 255, 0), width=1)
        draw.text((2, py + 1), str(y), fill=(0, 255, 0), font=font, stroke_width=2, stroke_fill=(0, 0, 0))
    buffer = BytesIO()
    canvas.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()

def marked(raw: bytes, width: int, height: int, x: int, y: int) -> bytes | None:
    """Original image with a red dot at the chosen coordinate."""
    lib = pillow()
    if lib is None:
        return None
    Image, ImageDraw, _ = lib

    image = Image.open(BytesIO(raw)).convert("RGB")
    if image.size != (width, height):
        image = image.resize((width, height), Image.LANCZOS)
    draw = ImageDraw.Draw(image)
    radius = 6
    draw.ellipse([x - radius, y - radius, x + radius, y + radius],
                 fill=(255, 0, 0), outline=(255, 255, 255), width=1)
    buffer = BytesIO()
    image.resize((width * 3, height * 3), Image.LANCZOS).save(buffer, format="JPEG", quality=92)
    return buffer.getvalue()

def percent(value: int, total: int) -> int:
    if total <= 0:
        return 0
    return max(0, min(100, int(value / total * 100)))

def captcha_token(challenge_id: str, x: int, y: int, width: int, height: int) -> str:
    payload = {
        "percentX": percent(x, width),
        "percentY": percent(y, height),
        "id": challenge_id,
        "x": x,
        "y": y,
    }
    serialized = json.dumps(payload, separators=(",", ":")).encode()
    return b64encode(serialized).decode("ascii")

def captcha_object(challenge_id: str, x: int, y: int, width: int, height: int) -> dict:
    return {"type": "rocket-captcha", "token": captcha_token(challenge_id, x, y, width, height),
            "id": challenge_id}

def parse_coords(text: str, width: int, height: int) -> tuple[int, int] | None:
    cleaned = text.strip().lower()
    if cleaned in {"none", "no", "n", "tidak", "0,0"}:
        return (0, 0)
    parts = cleaned.replace("x=", "").replace("y=", "").replace(";", ",").split(",")
    if len(parts) != 2:
        return None
    try:
        x, y = int(float(parts[0])), int(float(parts[1]))
    except ValueError:
        return None
    if not (0 <= x < width and 0 <= y < height):
        return None
    return (x, y)

def write_artifact(path: Path, value: bytes) -> None:
    """Write a diagnostic file with restrictive permissions (caller owns locking)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = path.open("wb")
    try:
        descriptor.write(value)
        descriptor.flush()
    finally:
        descriptor.close()
    path.chmod(0o600)
