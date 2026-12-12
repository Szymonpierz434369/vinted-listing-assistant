"""Bezpieczne poprawki zdjec do ogloszen Vinted.

Poprawki nie zmieniaja samego przedmiotu: tylko jasnosc, kontrast, balans bieli i ostrosc.
Biale tlo wycina przedmiot (lokalny model rembg) i kladzie go na bialym tle, bez retuszu przedmiotu.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps, ImageStat

EDIT_SEPARATOR = "__"
WORK_MAX_SIDE = 2400
_REMBG_SESSION = None
REMBG_MODEL = "isnet-general-use"


class BackgroundRemovalUnavailable(RuntimeError):
    pass


def original_name(filename: str) -> str:
    """'001-zdj.jpg__ew.jpg' -> '001-zdj.jpg'"""
    return filename.split(EDIT_SEPARATOR, 1)[0]


def edit_flags(filename: str) -> dict:
    if EDIT_SEPARATOR not in filename:
        return {"enhance": False, "white_bg": False}
    suffix = filename.split(EDIT_SEPARATOR, 1)[1].split(".", 1)[0]
    return {"enhance": "e" in suffix, "white_bg": "w" in suffix}


def edited_name(original: str, enhance: bool, white_bg: bool) -> str:
    if not enhance and not white_bg:
        return original
    suffix = ("e" if enhance else "") + ("w" if white_bg else "")
    return f"{original}{EDIT_SEPARATOR}{suffix}.jpg"


def load_rgb(path: Path) -> Image.Image:
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image)
        image = image.convert("RGB")
        image.thumbnail((WORK_MAX_SIDE, WORK_MAX_SIDE), Image.Resampling.LANCZOS)
        return image.copy()


def neutral_mask(image: Image.Image) -> Image.Image:
    """Piksele prawie szare i nie przepalone - tylko po nich oceniamy balans bieli."""
    _hue, saturation, value = image.convert("HSV").split()
    low_saturation = saturation.point(lambda s: 255 if s < 38 else 0)
    usable_value = value.point(lambda v: 255 if 70 < v < 245 else 0)
    return ImageChops.multiply(low_saturation, usable_value)


def auto_white_balance(image: Image.Image) -> Image.Image:
    """Koryguje zafarb tylko na podstawie neutralnych (szarych/bialych) fragmentow zdjecia,
    zeby nie zmieniac koloru samego przedmiotu."""
    small = image.copy()
    small.thumbnail((400, 400))
    mask = neutral_mask(small)
    share = ImageStat.Stat(mask).mean[0] / 255
    if share < 0.04:
        return image
    means = ImageStat.Stat(small, mask).mean
    gray = sum(means) / 3
    factors = [max(0.92, min(1.08, gray / max(mean, 1))) for mean in means]
    if all(abs(factor - 1) < 0.015 for factor in factors):
        return image
    channels = [
        channel.point(lambda value, factor=factor: max(0, min(255, int(value * factor + 0.5))))
        for channel, factor in zip(image.split(), factors)
    ]
    return Image.merge("RGB", channels)


def enhance_image(image: Image.Image) -> Image.Image:
    original = image
    image = auto_white_balance(image)
    try:
        image = ImageOps.autocontrast(image, cutoff=(0.3, 0.3), preserve_tone=True)
    except TypeError:  # starszy Pillow
        image = ImageOps.autocontrast(image, cutoff=0.3)
    luminance = ImageStat.Stat(image.convert("L")).mean[0]
    if luminance < 115:
        image = ImageEnhance.Brightness(image).enhance(min(1.25, 125 / max(luminance, 1)))
    # Delikatnie: polowa zmian, zeby kolor przedmiotu zostal wierny rzeczywistosci.
    image = Image.blend(original, image, 0.5)
    return image.filter(ImageFilter.UnsharpMask(radius=1.4, percent=45, threshold=3))


def remove_background(image: Image.Image) -> Image.Image:
    global _REMBG_SESSION
    try:
        from rembg import new_session, remove
    except ImportError as exc:
        raise BackgroundRemovalUnavailable(
            "Białe tło wymaga biblioteki rembg. W folderze aplikacji uruchom: .\\.venv\\Scripts\\pip install -r requirements.txt"
        ) from exc
    if _REMBG_SESSION is None:
        _REMBG_SESSION = new_session(REMBG_MODEL)
    return remove(image, session=_REMBG_SESSION, post_process_mask=True)


def place_on_white(cutout: Image.Image, reference_size: tuple[int, int]) -> Image.Image:
    alpha = cutout.getchannel("A")
    box = alpha.point(lambda value: 255 if value > 24 else 0).getbbox()
    if not box:
        raise ValueError("Nie udało się znaleźć przedmiotu na zdjęciu.")
    item = cutout.crop(box)
    width, height = reference_size
    margin = 0.08
    scale = min(width * (1 - 2 * margin) / item.width, height * (1 - 2 * margin) / item.height)
    item = item.resize((max(1, int(item.width * scale)), max(1, int(item.height * scale))), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    canvas.paste(item, ((width - item.width) // 2, (height - item.height) // 2), item)
    return canvas


def render_edit(original_path: Path, target_path: Path, enhance: bool, white_bg: bool) -> Path:
    image = load_rgb(original_path)
    if enhance:
        image = enhance_image(image)
    if white_bg:
        image = place_on_white(remove_background(image), image.size)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(target_path, "JPEG", quality=92, optimize=True)
    return target_path
