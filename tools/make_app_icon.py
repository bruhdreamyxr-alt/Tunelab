"""Generate the Windows icon and a size preview from TuneLab's PNG asset."""
from pathlib import Path

from PIL import Image

OUT_DIR = Path(__file__).resolve().parents[1] / "assets"
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)


def main():
    with Image.open(OUT_DIR / "tune_lab.png") as source:
        if source.width != source.height or source.width < max(ICO_SIZES):
            raise ValueError("Use a square icon at least 256 pixels wide.")
        master = source.convert("RGBA")
    ico = OUT_DIR / "tune_lab.ico"
    master.save(ico, sizes=[(s, s) for s in ICO_SIZES])
    strip = Image.new("RGBA", (300, 192))
    for size, offset in ((16, 0), (32, 108)):
        small = master.resize((size, size), Image.Resampling.LANCZOS)
        strip.paste(small.resize((size * 6, size * 6), Image.Resampling.NEAREST), (offset, 0))
    preview = OUT_DIR / "tune_lab_sizes.png"
    strip.save(preview)
    print(ico, preview, sep="\n")


if __name__ == "__main__":
    main()
