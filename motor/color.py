"""Las fotos del iPhone vienen en Display P3. Se pasan a sRGB una sola vez, o saldrían apagadas en Instagram."""
import io

from PIL import Image, ImageCms, ImageOps

SRGB = ImageCms.createProfile("sRGB")


def normal(img):
    perfil = img.info.get("icc_profile")
    img = ImageOps.exif_transpose(img)
    if perfil:
        try:
            if img.mode not in ("RGB", "CMYK", "L"):
                img = img.convert("RGB")
            return ImageCms.profileToProfile(img, ImageCms.ImageCmsProfile(io.BytesIO(perfil)), SRGB, outputMode="RGB")
        except (ImageCms.PyCMSError, OSError, ValueError):
            pass
    return img.convert("RGB")
