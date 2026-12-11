from io import BytesIO
from PIL import Image, ImageChops


def compare_screenshots(expected: Image.Image, actual: Image.Image, threshold: int = 35):
    expected = expected.convert("RGB")
    actual = actual.convert("RGB")

    width = max(expected.width, actual.width)
    height = max(expected.height, actual.height)
    size = (width, height)

    # Normalize image dimensions without cropping.
    expected_canvas = Image.new("RGB", size, "white")
    actual_canvas = Image.new("RGB", size, "white")
    expected_canvas.paste(expected, (0, 0))
    actual_canvas.paste(actual, (0, 0))

    diff = ImageChops.difference(expected_canvas, actual_canvas)
    diff_pixels = diff.load()

    mask = Image.new("L", size, 0)
    mask_pixels = mask.load()

    changed_pixels = 0

    for y in range(height):
        for x in range(width):
            r, g, b = diff_pixels[x, y]

            if max(r, g, b) > threshold:
                mask_pixels[x, y] = 255
                changed_pixels += 1

    total_pixels = width * height
    percentage = changed_pixels / total_pixels * 100 if total_pixels else 0

    if percentage >= 20:
        severity = "High"
    elif percentage >= 5:
        severity = "Medium"
    else:
        severity = "Low"

    # Highlight changed pixels in red.
    red_overlay = Image.new("RGB", size, (255, 0, 0))
    highlighted = Image.composite(red_overlay, actual_canvas, mask)

    def to_png_bytes(image):
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    return {
        "difference_percent": round(percentage, 2),
        "severity": severity,
        "changed_pixels": changed_pixels,
        "total_pixels": total_pixels,
        "dimension_mismatch": expected.size != actual.size,
        "width": width,
        "height": height,
        "expected_image": to_png_bytes(expected_canvas),
        "actual_image": to_png_bytes(actual_canvas),
        "diff_image": to_png_bytes(highlighted),
    }
