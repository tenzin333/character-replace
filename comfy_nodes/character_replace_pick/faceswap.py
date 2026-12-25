"""Put the reference face on rendered frames with InsightFace inswapper_128.

Wan carries clothing and build from the reference, but a face only tens of
pixels wide loses identity. This pass swaps the face after compositing and
blends only inside the selected track. inswapper_128 and the buffalo_l
ArcFace model are licensed for non-commercial use only.

inswapper works at 128 px and blurs fine structure; glasses come out ghosted
where the reference's and the render's frames disagree. GFPGAN 1.4 then
redraws the face at 512 px, as FaceFusion's face enhancer does.

A hand, ball, hair strand or anything held in the lips must stay where it
is. Two masks from FaceFusion's pipeline are taken on the rendered face
before the swap, and only pixels both call face are replaced:
- BiSeNet face parsing (face-parsing.PyTorch, MIT) keeps skin, brows,
  eyes, glasses, nose and lips, excluding hair and background.
- DeepFaceLab XSeg (GPL-3.0) marks occluders. It catches objects pressed into
  the lips, such as a lollipop, which the parser labels as lips.

Mirrors insightface 0.7.3: face_align.estimate_norm, ArcFaceONNX.get_feat and
INSwapper.get(paste_back=True). Frames are RGB here, so no channel swap.
"""

from functools import lru_cache

import cv2
import numpy as np

# insightface arcface_dst for 112 px, image-left eye first.
ARCFACE = np.float32([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                      [41.5493, 92.3655], [70.7299, 92.2041]])
# COCO-WholeBody face landmarks follow the 68-point 300W layout.
FIVE = (range(36, 42), range(42, 48), (30,), (48,), (54,))
MIN_EYE_DISTANCE = 4
# Nose offset from the eye midpoint, in eye distances. Profile views give
# unreliable landmarks and a malformed swap, so they are left as rendered.
MAX_YAW = 0.6
# GFPGAN's FFHQ 512 alignment, FaceFusion's ffhq_512 template.
FFHQ = np.float32([[0.37691676, 0.46864664], [0.62285697, 0.46912813], [0.50123859, 0.61331904],
                   [0.39308822, 0.72541100], [0.61150205, 0.72490465]]) * 512
# FaceFusion's default face_enhancer_blend.
ENHANCE_BLEND = 0.8
# BiSeNet classes kept: skin, brows, eyes, glasses, nose, mouth and lips.
FACE_CLASSES = (1, 2, 3, 4, 5, 6, 10, 11, 12, 13)
PARSE_MEAN = np.float32([0.485, 0.456, 0.406])
PARSE_STD = np.float32([0.229, 0.224, 0.225])


def five_points(points):
    """Eye centers, nose tip and mouth corners, or None if any is unsure."""
    if points is None:
        return None
    face = points[23:91]
    if (face[[i for group in FIVE for i in group], 2] < 0.3).any():
        return None
    kps = np.float32([face[list(group), :2].mean(axis=0) for group in FIVE])
    if not np.isfinite(kps).all():
        return None
    eyes = kps[1] - kps[0]
    distance = np.linalg.norm(eyes)
    if distance < MIN_EYE_DISTANCE:
        return None
    if abs(np.dot(kps[2] - (kps[0] + kps[1]) / 2, eyes / distance)) / distance > MAX_YAW:
        return None
    return kps


def similarity(src, dst):
    """Least-squares similarity transform (Umeyama), as skimage SimilarityTransform."""
    src_mean, dst_mean = src.mean(axis=0), dst.mean(axis=0)
    a, b = src - src_mean, dst - dst_mean
    u, s, vt = np.linalg.svd(b.T @ a / len(src))
    d = np.ones(2)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:
        d[1] = -1
    rotation = u @ np.diag(d) @ vt
    scale = (s * d).sum() / a.var(axis=0).sum()
    matrix = np.zeros((2, 3), np.float64)
    matrix[:, :2] = scale * rotation
    matrix[:, 2] = dst_mean - scale * rotation @ src_mean
    return matrix


def norm_crop(image, kps, size):
    if size % 112 == 0:
        dst = ARCFACE * (size / 112)
    else:
        dst = ARCFACE * (size / 128) + np.float32([8 * size / 128, 0])
    matrix = similarity(kps.astype(np.float64), dst.astype(np.float64))
    return cv2.warpAffine(image, matrix, (size, size), borderValue=0.0), matrix


class FaceSwapper:
    def __init__(self, swapper_path, arcface_path, enhancer_path, parser_path, occluder_path):
        import onnx
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.log_severity_level = 3
        providers = ["CPUExecutionProvider"]
        if "CUDAExecutionProvider" in onnxruntime.get_available_providers():
            # Wan stays loaded on the same GPU, so cap this arena instead of growing it.
            providers.insert(0, ("CUDAExecutionProvider", {
                "device_id": 0, "gpu_mem_limit": 4 << 30, "arena_extend_strategy": "kSameAsRequested"}))
        self.arcface = onnxruntime.InferenceSession(str(arcface_path), options, providers=providers)
        self.swapper = onnxruntime.InferenceSession(str(swapper_path), options, providers=providers)
        # inswapper stores its embedding map as the graph's last initializer.
        self.emap = onnx.numpy_helper.to_array(onnx.load(str(swapper_path)).graph.initializer[-1])
        self.inputs = [item.name for item in self.swapper.get_inputs()]
        self.enhancer = onnxruntime.InferenceSession(str(enhancer_path), options, providers=providers)
        self.parser = onnxruntime.InferenceSession(str(parser_path), options, providers=providers)
        self.occluder = onnxruntime.InferenceSession(str(occluder_path), options, providers=providers)

    def unoccluded(self, rgb, kps):
        """XSeg on the swap's own aligned crop; 1 where no object covers the face."""
        height, width = rgb.shape[:2]
        crop, matrix = norm_crop(rgb, kps, 128)
        size = self.occluder.get_inputs()[0].shape[1]
        # XSeg takes NHWC BGR in [0, 1].
        blob = cv2.resize(crop[:, :, ::-1], (size, size)).astype(np.float32)[None] / 255
        area = self.occluder.run(None, {self.occluder.get_inputs()[0].name: blob})[0][0]
        area = cv2.resize(area.reshape(size, size).clip(0, 1), (128, 128))
        area = (cv2.GaussianBlur(area, (0, 0), 5).clip(0.5, 1) - 0.5) * 2
        return cv2.warpAffine(area, cv2.invertAffineTransform(matrix), (width, height), borderValue=0.0)

    def face_parts(self, rgb, kps):
        """BiSeNet face classes, feathered, in frame coordinates."""
        height, width = rgb.shape[:2]
        matrix = similarity(kps.astype(np.float64), FFHQ.astype(np.float64))
        crop = cv2.warpAffine(rgb, matrix, (512, 512), borderMode=cv2.BORDER_REPLICATE)
        blob = ((crop.astype(np.float32) / 255 - PARSE_MEAN) / PARSE_STD).transpose(2, 0, 1)[None]
        labels = self.parser.run(None, {self.parser.get_inputs()[0].name: blob})[0][0].argmax(axis=0)
        area = np.isin(labels, FACE_CLASSES).astype(np.float32)
        # FaceFusion's region-mask feather: soften, then keep the inner half sharp.
        area = (cv2.GaussianBlur(area, (0, 0), 5).clip(0.5, 1) - 0.5) * 2
        return cv2.warpAffine(area, cv2.invertAffineTransform(matrix), (width, height), borderValue=0.0)

    def embedding(self, rgb, kps):
        aligned, _ = norm_crop(rgb, kps, 112)
        blob = ((aligned.astype(np.float32) - 127.5) / 127.5).transpose(2, 0, 1)[None]
        feature = self.arcface.run(None, {self.arcface.get_inputs()[0].name: blob})[0][0]
        return feature / np.linalg.norm(feature)

    def latent(self, embedding):
        latent = embedding.reshape(1, -1) @ self.emap
        return (latent / np.linalg.norm(latent)).astype(np.float32)

    def swap(self, rgb, kps, latent, region, outline=None):
        """Return rgb with the face replaced; pixels outside region never change.

        outline: the target's face landmarks. The blend then stays between the
        brows and chin, so the reference's hairline is not painted on.
        """
        aligned, matrix = norm_crop(rgb, kps, 128)
        blob = (aligned.astype(np.float32) / 255).transpose(2, 0, 1)[None]
        fake = self.swapper.run(None, {self.inputs[0]: blob, self.inputs[1]: latent})[0][0]
        fake = np.clip(fake.transpose(1, 2, 0) * 255, 0, 255).astype(np.uint8)
        height, width = rgb.shape[:2]
        inverse = cv2.invertAffineTransform(matrix)
        pasted = cv2.warpAffine(fake, inverse, (width, height), borderValue=0.0)
        white = cv2.warpAffine(np.full((128, 128), 255, np.float32), inverse, (width, height), borderValue=0.0)
        white[white > 20] = 255
        rows, cols = np.nonzero(white == 255)
        if not len(rows):
            return rgb
        size = int(np.sqrt((rows.max() - rows.min()) * (cols.max() - cols.min())))
        # insightface's margins: they keep the crop's dark top edge out of the blend.
        erode = max(size // 10, 10)
        white = cv2.erode(white, np.ones((erode, erode), np.uint8), iterations=1)
        blur = max(size // 20, 5) * 2 + 1
        weight = cv2.GaussianBlur(white, (blur, blur), 0) / 255 * region.astype(np.float32)
        if outline is not None and len(outline) >= 3:
            weight *= face_region(outline, (height, width))
        weight = weight[..., None]
        return (weight * pasted + (1 - weight) * rgb).round().astype(np.uint8)

    def enhance(self, rgb, kps, region, outline=None):
        """Redraw the face with GFPGAN 1.4, blended as FaceFusion's enhancer."""
        height, width = rgb.shape[:2]
        matrix = similarity(kps.astype(np.float64), FFHQ.astype(np.float64))
        crop = cv2.warpAffine(rgb, matrix, (512, 512), borderMode=cv2.BORDER_REPLICATE)
        blob = (crop.astype(np.float32) / 127.5 - 1).transpose(2, 0, 1)[None]
        face = self.enhancer.run(None, {self.enhancer.get_inputs()[0].name: blob})[0][0]
        face = np.clip((face.transpose(1, 2, 0) + 1) * 127.5, 0, 255).astype(np.uint8)
        inverse = cv2.invertAffineTransform(matrix)
        box = np.zeros((512, 512), np.float32)
        box[40:-40, 40:-40] = 1
        weight = cv2.warpAffine(cv2.GaussianBlur(box, (0, 0), 25), inverse, (width, height))
        weight *= region.astype(np.float32) * ENHANCE_BLEND
        if outline is not None and len(outline) >= 3:
            weight *= face_region(outline, (height, width))
        weight = weight[..., None]
        pasted = cv2.warpAffine(face, inverse, (width, height))
        return (weight * pasted + (1 - weight) * rgb).round().astype(np.uint8)


def coverage(visible, outline):
    """Share of the landmark face (brows to chin) that parses as uncovered face."""
    hull = cv2.convexHull(np.rint(outline).astype(np.int32))
    area = np.zeros(visible.shape, np.uint8)
    cv2.fillConvexPoly(area, hull, 1)
    inside = area > 0
    return float((visible[inside] > 0.5).mean()) if inside.any() else 0.0


def face_region(outline, shape):
    """Feathered convex hull of the face landmarks, grown slightly past the jaw."""
    hull = cv2.convexHull(np.rint(outline).astype(np.int32))
    area = np.zeros(shape, np.float32)
    cv2.fillConvexPoly(area, hull, 1.0)
    x, y, w, h = cv2.boundingRect(hull)
    grow = max(round(max(w, h) * 0.12), 1)
    area = cv2.dilate(area, np.ones((2 * grow + 1, 2 * grow + 1), np.uint8))
    blur = 2 * grow + 1
    return cv2.GaussianBlur(area, (blur, blur), 0)


@lru_cache(maxsize=1)
def load(swapper_path, arcface_path, enhancer_path, parser_path, occluder_path):
    return FaceSwapper(swapper_path, arcface_path, enhancer_path, parser_path, occluder_path)
