"""Session-local originals only. Render photos and PDF pages into memory on demand."""
from hashlib import sha256
from io import BytesIO

import fitz
from PIL import Image, ImageOps

from ..models.prompts import Analysis
from ..recognition.recognition_scope import normalized_box

LIMIT = 40 * 1024 * 1024
TYPES = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'WEBP': 'image/webp',
         'BMP': 'image/bmp', 'TIFF': 'image/tiff', 'GIF': 'image/gif'}


def inspect(raw, name):
    if not raw or len(raw) > LIMIT:
        raise ValueError('请上传非空文件，单份不超过 40 MB。')
    try:
        if raw.startswith(b'%PDF-'):
            with fitz.open(stream=raw, filetype='pdf') as doc:
                if not doc.is_pdf or doc.needs_pass or not len(doc):
                    raise ValueError
                pages, mime = len(doc), 'application/pdf'
        else:
            with Image.open(BytesIO(raw), formats=list(TYPES)) as im:
                mime = TYPES[im.format]
                pages = getattr(im, 'n_frames', 1)
                im.load()
    except (RuntimeError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError('无法读取附件，请选择未加密的 PDF 或常见图片。') from exc
    return dict(label=name or '临时附件', pages=pages, mime=mime, size=len(raw),
                id=sha256(raw).hexdigest(), temporary=True)


def read(folder, item):
    raw = (folder / item['key']).read_bytes()
    if sha256(raw).hexdigest() != item['id']:
        raise ValueError('临时附件已变更，请重新上传。')
    return raw


def page(folder, item, number, image=True, box=None):
    if type(number) is not int or not 1 <= number <= item['pages']:
        raise ValueError(Analysis.INVALID_PAGE)
    if box is not None and not normalized_box(box):
        raise ValueError(Analysis.INVALID_CROP)
    raw = read(folder, item)
    x, y, r, b = box if box is not None else (0, 0, 1, 1)
    if item['mime'] == 'application/pdf':
        with fitz.open(stream=raw, filetype='pdf') as doc:
            p = doc[number-1]
            if not image:
                return p.get_text()
            w, h = p.rect.width, p.rect.height
            clip = fitz.Rect(x*w, y*h, r*w, b*h)
            scale = min(8, 2200 / max(clip.width, clip.height))
            return p.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False).tobytes('jpeg', jpg_quality=90)
    if not image:
        return ''
    with Image.open(BytesIO(raw)) as src:
        src.seek(number-1)
        photo = ImageOps.exif_transpose(src)
        if box is not None:
            w, h = photo.size
            photo = photo.crop((x*w, y*h, r*w, b*h))
        photo.thumbnail((2200, 2200))
        output = BytesIO()
        photo.convert('RGB').save(output, format='JPEG', quality=92)
        return output.getvalue()
