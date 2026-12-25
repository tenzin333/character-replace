"""DWPose whole-body inference within each selected SAM silhouette."""

import math

import cv2
import numpy as np


# COCO-WholeBody joints, plus the shoulder midpoint at index 133.
LIMBS = ((133, 6), (133, 5), (6, 8), (8, 10), (5, 7), (7, 9),
         (133, 12), (12, 14), (14, 16), (133, 11), (11, 13), (13, 15),
         (133, 0), (0, 2), (2, 4), (0, 1), (1, 3))
JOINTS = (0, 133, 6, 8, 10, 5, 7, 9, 12, 14, 16, 11, 13, 15, 2, 1, 4, 3)
COLORS = cv2.cvtColor(np.array([[(i * 10, 255, 255) for i in range(18)]], np.uint8),
                      cv2.COLOR_HSV2RGB)[0].tolist()


def detect(net, rgb, mask):
    """Decode SimCC predictions back into source coordinates, retaining confidence."""
    x, y, w, h = cv2.boundingRect(mask)
    if min(w, h) < 8:
        return None
    scale = min(288 / w, 384 / h) / 1.25
    dx, dy = 144 - scale * (x + w / 2), 192 - scale * (y + h / 2)
    transform = np.float32([[scale, 0, dx], [0, scale, dy]])
    crop = cv2.warpAffine(rgb, transform, (288, 384))
    visible = cv2.warpAffine(mask, transform, (288, 384), flags=cv2.INTER_NEAREST)
    crop[visible == 0] = 0
    normalized = (crop.astype(np.float32) - np.float32([123.675, 116.28, 103.53])) / np.float32([58.395, 57.12, 57.375])
    net.setInput(normalized.transpose(2, 0, 1)[None])
    sx, sy = net.forward(["simcc_x", "simcc_y"])
    points = np.column_stack(((sx[0].argmax(1) / 2 - dx) / scale,
                              (sy[0].argmax(1) / 2 - dy) / scale,
                              np.minimum(sx[0].max(1), sy[0].max(1))))
    neck = (points[5] + points[6]) / 2
    neck[2] = min(points[5, 2], points[6, 2])
    return np.vstack((points, neck))


def stabilize(points, previous, edge):
    """Damp small landmark jitter without dragging quick motion through a cut."""
    if points is None or previous is None:
        return points
    delta = previous[:, :2] - points[:, :2]
    reliable = (points[:, 2] >= 0.3) & (previous[:, 2] >= 0.3)
    nearby = np.linalg.norm(delta, axis=1) <= edge * 0.015
    result = points.copy()
    result[reliable & nearby, :2] += 0.35 * delta[reliable & nearby]
    return result


def face_crop(frame, mask, points):
    """Use only a confident COCO-WholeBody face inside the selected track."""
    if points is None:
        return None
    face = points[23:91]
    xy = face[face[:, 2] >= 0.3, :2]
    if len(xy) < 20 or not np.isfinite(xy).all():
        return None
    low, high = xy.min(axis=0), xy.max(axis=0)
    x, y = np.rint((low + high) / 2).astype(int)
    height, width = mask.shape
    if not (0 <= x < width and 0 <= y < height and mask[y, x]):
        return None
    side = min(round(1.3 * max(high - low)), width, height)
    if side < 12:
        return None
    left = min(max(0, x - side // 2), width - side)
    top = min(max(0, y - side // 2), height - side)
    return cv2.resize(frame[top:top + side, left:left + side], (512, 512))


def draw_pose(canvas, points):
    if points is None:
        return False
    valid = points[:, 2] >= 0.3
    xy = points[:, :2].round().astype(int).tolist()
    radius = max(2, round(min(canvas.shape[:2]) / 128))
    drawn = False
    for index, (a, b) in enumerate(LIMBS):
        if valid[a] and valid[b]:
            length = math.dist(xy[a], xy[b])
            angle = math.degrees(math.atan2(xy[b][1] - xy[a][1], xy[b][0] - xy[a][0]))
            center = tuple((p + q) // 2 for p, q in zip(xy[a], xy[b]))
            cv2.ellipse(canvas, center, (round(length / 2), radius), angle, 0, 360,
                        tuple(int(c * 0.6) for c in COLORS[index]), -1)
            drawn = True
    for joint, color in zip(JOINTS, COLORS):
        if valid[joint]:
            cv2.circle(canvas, xy[joint], radius, color, -1)
    for wrist in (91, 112):
        for offset in range(20):
            a = wrist if offset % 4 == 0 else wrist + offset
            b = wrist + offset + 1
            if valid[a] and valid[b]:
                cv2.line(canvas, xy[a], xy[b], COLORS[offset * 18 // 20], max(1, radius // 2))
    return drawn
