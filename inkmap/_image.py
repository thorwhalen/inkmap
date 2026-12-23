"""Reading an image argument: the one place that turns a path or an array into BGR."""

from __future__ import annotations

import cv2
import numpy as np


def as_bgr(image) -> np.ndarray:
    """Accept a path, a grayscale array, or a BGR/BGRA array; return BGR uint8."""
    if not isinstance(image, np.ndarray):
        img = cv2.imread(str(image), cv2.IMREAD_COLOR)
        if img is None:
            raise FileNotFoundError(f"could not read image: {image}")
        return img
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    return image
