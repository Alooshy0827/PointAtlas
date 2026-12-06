"""书页检测 + 透视矫正
从实拍照片中提取书页区域并矫正为正面矩形。
纯CPU，OpenCV实现。
"""
import cv2
import numpy as np
from pathlib import Path


def detect_book_page(image: np.ndarray) -> np.ndarray:
    """检测书页四角并返回矫正后的图像。
    若检测失败，返回原图（等比缩放到最大边1280）。
    """
    h, w = image.shape[:2]
    max_side = 1280
    scale = min(max_side / max(h, w), 1.0)
    if scale < 1.0:
        image = cv2.resize(image, (int(w * scale), int(h * scale)))

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    # 去噪 + 边缘
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blur, 50, 150)
    # 膨胀连接边缘
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    edges = cv2.dilate(edges, kernel, iterations=2)

    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)[:5]

    page_contour = None
    for c in contours:
        peri = cv2.arcLength(c, True)
        approx = cv2.approxPolyDP(c, 0.02 * peri, True)
        if len(approx) == 4:
            page_contour = approx
            break

    if page_contour is None:
        # 退化为最大轮廓的外接矩形
        if contours:
            x, y, ww, hh = cv2.boundingRect(contours[0])
            page_contour = np.array([
                [[x, y]], [[x + ww, y]],
                [[x + ww, y + hh]], [[x, y + hh]]
            ], dtype=np.int32)
        else:
            return image  # 完全失败，返回原图

    # 数字版 PDF 的整页插图里常有强边缘，最大四边形可能只是画面里的
    # 一个小物件（实测会把整页裁成一条 6% 高的文字/局部图）。这种
    # “矫正”比不矫正更糟，直接保留原图。
    if not _plausible_quad(page_contour.reshape(4, 2), image.shape):
        return image
    return _four_point_transform(image, page_contour.reshape(4, 2))


def _plausible_quad(pts: np.ndarray, shape) -> bool:
    """四边形至少占画面一定面积，且宽高比像一页书/一个跨页。"""
    ih, iw = shape[:2]
    if iw <= 0 or ih <= 0:
        return False
    x, y, w, h = cv2.boundingRect(pts.astype(np.int32))
    # 书页/跨页在画面里至少要占四成宽高；只占一条或一个插画区域的
    # 四边形一律当“画面内部物件”，不做透视矫正。
    if w < iw * 0.45 or h < ih * 0.45:
        return False
    if cv2.contourArea(pts.astype(np.float32)) < iw * ih * 0.35:
        return False
    aspect = w / max(1.0, float(h))
    return 0.5 <= aspect <= 2.2


def _order_points(pts: np.ndarray) -> np.ndarray:
    rect = np.zeros((4, 2), dtype=np.float32)
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]   # 左上
    rect[2] = pts[np.argmax(s)]   # 右下
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]  # 右上
    rect[3] = pts[np.argmax(diff)]  # 左下
    return rect


def _four_point_transform(image: np.ndarray, pts: np.ndarray) -> np.ndarray:
    rect = _order_points(pts)
    (tl, tr, br, bl) = rect

    widthA = np.linalg.norm(br - bl)
    widthB = np.linalg.norm(tr - tl)
    maxWidth = int(max(widthA, widthB))

    heightA = np.linalg.norm(tr - br)
    heightB = np.linalg.norm(tl - bl)
    maxHeight = int(max(heightA, heightB))

    dst = np.array([
        [0, 0],
        [maxWidth - 1, 0],
        [maxWidth - 1, maxHeight - 1],
        [0, maxHeight - 1]
    ], dtype=np.float32)

    M = cv2.getPerspectiveTransform(rect, dst)
    return cv2.warpPerspective(image, M, (maxWidth, maxHeight))


def process_image_path(path: str | Path) -> np.ndarray:
    img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"无法读取图片: {path}")
    return detect_book_page(img)


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        out = process_image_path(sys.argv[1])
        save_path = Path(sys.argv[1]).with_name("page_corrected.jpg")
        cv2.imwrite(str(save_path), out)
        print(f"已保存: {save_path}  shape={out.shape}")
