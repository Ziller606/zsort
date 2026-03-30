import os
from PIL import Image, ImageDraw

def create_icon():
    os.makedirs('assets', exist_ok=True)
    size = 256
    img = Image.new('RGBA', (size, size), (0,0,0,0))
    d = ImageDraw.Draw(img)
    
    # Professional Blocky Folder Shape
    # Folder bottom
    d.rectangle([(32, 88), (224, 216)], fill=(240, 173, 78, 255), outline='black', width=4)
    # Folder tab
    d.rectangle([(32, 40), (128, 120)], fill=(250, 189, 96, 255), outline='black', width=4)
    
    # Pixel Heart (Center-ish)
    # Blocky pixels for that "ppixalted" feel
    heart_pixels = [
        (112, 128), (144, 128),
        (96, 144), (112, 144), (128, 144), (144, 144), (160, 144),
        (96, 160), (112, 160), (128, 160), (144, 160), (160, 160),
        (112, 176), (128, 176), (144, 176),
        (128, 192)
    ]
    for x, y in heart_pixels:
        d.rectangle([(x, y), (x+15, y+15)], fill=(220, 53, 69, 255))

    img.save('assets/z_sort.png')
    img.save('assets/z_sort.ico', format='ICO', sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("Icons generated in /assets")

if __name__ == "__main__":
    create_icon()
