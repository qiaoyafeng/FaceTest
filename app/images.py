"""共用图像解码；不导入或调用虹软 SDK。"""
import io
import numpy as np
from PIL import Image, ImageOps
from . import config
from .engines.base import ImageDecodeError


def decode_image(data: bytes) -> tuple[np.ndarray, int, int]:
    """输出 BGR24，所有引擎及页面均使用此图像的坐标基准。"""
    if not data:
        raise ImageDecodeError("图片数据为空")
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        image = ImageOps.exif_transpose(image).convert("RGB")
        if max(image.size) > config.MAX_IMAGE_SIDE:
            image.thumbnail((config.MAX_IMAGE_SIDE, config.MAX_IMAGE_SIDE), Image.LANCZOS)
        array = np.asarray(image)
    except Exception as exc:
        raise ImageDecodeError("无法解析图片，请使用 JPG / PNG / BMP 格式") from exc
    height, width = array.shape[:2]
    width -= width % 4
    if width < 16 or height < 16:
        raise ImageDecodeError("图片尺寸过小")
    return np.ascontiguousarray(array[:, :width, ::-1]), width, height
