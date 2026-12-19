"""
Make the Android adaptive icon look exactly like the iPhone icon.

Android shows only the middle 72/108 of its 108dp icon canvas (the rest is spare room
for launcher effects). So we put the whole iPhone icon, sharp, in that middle part,
and fill the spare border with a blurred, enlarged copy so nothing odd shows if a
launcher zooms a little. The foreground layer is left empty (transparent).

Usage: python3 -I match_android_to_ios.py <ios icon.png> <out background.png> <out foreground.png>
"""
import sys

from PIL import Image, ImageFilter

ios_path, bg_out, fg_out = sys.argv[1:4]
SIZE = 1024
VISIBLE = round(SIZE * 72 / 108)  # 683 px: the part Android actually shows

ios = Image.open(ios_path).convert("RGB")
canvas = ios.resize((SIZE, SIZE), Image.LANCZOS).filter(ImageFilter.GaussianBlur(24))
offset = (SIZE - VISIBLE) // 2
canvas.paste(ios.resize((VISIBLE, VISIBLE), Image.LANCZOS), (offset, offset))
canvas.save(bg_out)

Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0)).save(fg_out)
print("background:", bg_out, "foreground:", fg_out)
