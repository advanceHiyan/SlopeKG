"""PDF 原页渲染、表格与原生行定位、基读 OCR 坐标换算。统一使用旋转后的显示页坐标。"""
from __future__ import annotations

import hashlib
import io
import math
import os
from pathlib import Path
from statistics import median
import tempfile
from typing import Any

import fitz

from ..core.storage import read_json, write_json
from ..models.model_client import ImageInput, content_hash
from ..models.prompts import IMAGE_LABEL
from .recognition_scope import normalized_box as within_page


class ContractError(ValueError):
    """模型给出的结构、位置或请求范围不符合要求。"""


def bbox(value: Any) -> list[float]:
    if (not isinstance(value, list) or len(value) != 4
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value)):
        raise ContractError("bbox must contain four finite normalized coordinates")
    if not within_page(value):
        raise ContractError("bbox outside normalized page")
    return list(value)


def normalized_box(row, page):
    """Convert PDF points, taking the Basic OCR coordinate frame into account."""
    box = row.get('bbox')
    if (not isinstance(box, (list, tuple)) or len(box) != 4
            or row.get('bbox_coordinate_space', 'pdf_points') != 'pdf_points'
            or not page.get('width') or not page.get('height')):
        return None
    try:
        values = [float(v) for v in box]
        if not all(math.isfinite(v) for v in values):
            return None
        # Existing Basic OCR maps pixels back to unrotated PDF points. Native
        # blocks and pdfplumber tables now explicitly use displayed PDF points.
        if row.get('task_id') and row.get('bbox_coordinate_frame') != 'display_pdf_points':
            matrix = page.get('rotation_matrix')
            if page.get('rotation', 0) and not matrix:
                return None
            if matrix:
                values = list(fitz.Rect(values) * fitz.Matrix(*matrix))
        result = [round(v / (page['width'] if i % 2 == 0 else page['height']), 6)
                  for i, v in enumerate(values)]
        if not within_page(result):
            return None
        return result
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        return None


def image_line_cells(path):
    """Return geometry-only ink runs, in normalized display-page coordinates.

    Contrast and spacing are measured from this image; constants below are
    dimensionless noise/spacing ratios, not PDF coordinates or page templates.
    Do not use these boxes to assert text, reading order, or OCR confidence.
    """
    try:
        import cv2
        import numpy as np
        from PIL import Image
    except ImportError:
        return []
    with Image.open(path) as source:
        gray = np.asarray(source.convert("L"))
    height,width = gray.shape
    _, mask = cv2.threshold(gray,0,255,cv2.THRESH_BINARY_INV+cv2.THRESH_OTSU)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask,8)
    parts=[tuple(map(int,s)) for s in stats[1:] if s[2]>1 and s[3]>1
           and s[2]<width/2 and s[3]<height/10 and max(s[2]/s[3],s[3]/s[2])<40]
    if not parts:return []
    # Area weighting prevents a page's faint speckle population from deciding
    # that a two-pixel noise component is the normal character height.
    ordered=sorted(parts,key=lambda s:s[3]); total=sum(s[4] for s in ordered)
    cumulative=0
    for s in ordered:
        cumulative+=s[4]
        if cumulative>=total/2:
            scale=s[3];break
    parts=[s for s in parts if scale/4<=s[3]<=3*scale and s[4]>=scale*scale/25]
    rows=[]
    for x,y,w,h,area in sorted(parts,key=lambda s:s[1]+s[3]/2):
        center=y+h/2
        if rows and abs(center-median(p[1]+p[3]/2 for p in rows[-1]))<scale*.6:
            rows[-1].append((x,y,w,h,area))
        else:rows.append([(x,y,w,h,area)])
    result=[]
    for row in rows:
        chunks=[]
        for part in sorted(row):
            if chunks and part[0]-max(p[0]+p[2] for p in chunks[-1])<=scale*3:
                chunks[-1].append(part)
            else:chunks.append([part])
        for chunk in chunks:
            # Include punctuation/antialiased edges. Padding derives from this
            # image's glyph scale, independent of source DPI or page dimensions.
            pad=scale/6
            result.append([max(0,(min(p[0] for p in chunk)-pad)/width),
                           max(0,(min(p[1] for p in chunk)-pad)/height),
                           min(1,(max(p[0]+p[2] for p in chunk)+pad)/width),
                           min(1,(max(p[1]+p[3] for p in chunk)+pad)/height)])
    return result


class PageDocument:
    """Render directly from an immutable original, with a content-addressed page cache."""

    def __init__(self, path: Path, asset_root: Path):
        self.path = path.resolve()
        self.sha256 = self._hash()
        self.id = "pdf_" + self.sha256[:20]
        self.work_dir = asset_root / self.sha256[:20]
        self.pdf = fitz.open(self.path)
        if self.pdf.needs_pass or not len(self.pdf):
            self.pdf.close()
            raise ValueError("Empty or password-protected PDF")

    def _hash(self) -> str:
        digest = hashlib.sha256()
        with self.path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    def close(self):
        self.pdf.close()

    def page_info(self, number: int) -> dict:
        page = self.pdf[number - 1]
        rotation = page.rotation
        return {"page": number, "width": page.rect.width, "height": page.rect.height,
                "original_rotation": rotation, "coordinate_system": "display_page_normalized"}

    def native_line_evidence(self, number: int) -> list[dict]:
        """Extract native lines with stable display coordinates without rendering crops."""
        page=self.pdf[number-1];rect=page.rect;result=[]
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines",[]):
                value="".join(span["text"] for span in line["spans"])
                if not value.strip():continue
                b=fitz.Rect(line["bbox"])*page.rotation_matrix
                box=[max(0,b.x0/rect.width),max(0,b.y0/rect.height),min(1,b.x1/rect.width),min(1,b.y1/rect.height)]
                if box[0]>=box[2] or box[1]>=box[3]:continue
                result.append({"id":f"line_p{number}_{len(result)}","source":"pdf_native_line","page":number,
                               "bbox":box,"text":value})
        return result

    def render(self, number: int, region: list | None = None, *, edge: int = 1800,
               rotation: int = 0, max_pixels: int = 12000000) -> ImageInput:
        region = bbox(region or [0, 0, 1, 1])
        if rotation not in (0, 90, 180, 270) or not 256 <= edge <= 10000 or max_pixels < 65536:
            raise ValueError("Invalid image render budget")
        name = content_hash(["display-v2", self.sha256, number, region, edge, max_pixels, rotation])[:32] + ".png"
        target = self.work_dir / "images" / name
        label = IMAGE_LABEL.format(number=number, region=region, rotation=rotation)
        metadata = read_json(target.with_suffix(".json"), {})
        if target.exists() and metadata.get("sha256") == hashlib.sha256(target.read_bytes()).hexdigest():
            return ImageInput(target, label, metadata["width"], metadata["height"])
        page = self.pdf[number - 1]
        rect = page.rect
        clip = fitz.Rect(region[0] * rect.width, region[1] * rect.height,
                         region[2] * rect.width, region[3] * rect.height)
        # Render the original source at the crop's target resolution. Do not
        # enlarge a thumbnail and pretend it recovers tiny vector annotations.
        scale = min(edge / max(clip.width, clip.height),
                    math.sqrt(max_pixels / (clip.width * clip.height)))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False)
        if pix.width * pix.height > max_pixels:
            scale *= math.sqrt(max_pixels / (pix.width * pix.height)) * .998
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False)
        if rotation:
            from PIL import Image
            image = Image.open(io.BytesIO(pix.tobytes("png"))).rotate(-rotation, expand=True)
            data = io.BytesIO()
            image.save(data, format="PNG")
            raw, width, height = data.getvalue(), image.width, image.height
        else:
            raw, width, height = pix.tobytes("png"), pix.width, pix.height
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=target.parent, suffix=".png.tmp")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(raw)
            Path(temporary).replace(target)
        finally:
            Path(temporary).unlink(missing_ok=True)
        write_json(target.with_suffix(".json"), {"width":width,"height":height,"sha256":hashlib.sha256(raw).hexdigest()})
        return ImageInput(target, label, width, height)
