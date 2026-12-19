"""Synthetic cameras for the BT04 oracle (SYNTHETIC ONLY, deterministic, no image is read).

A pinhole camera with optional radial distortion (k1) views the world plane Z = 0. The oracle
projects known plane points (and points off the plane, Z != 0) to pixels, simulates the
examiner's clicks (normal placement noise, then the integer pixel grid) and can render the
plane as a 1-bit PNG (a checkerboard) for the UI fixture. Truth stays here; the measurement
code sees only the declaration.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

F = NDArray[np.float64]


@dataclass(frozen=True)
class Camera:
    width: int
    height: int
    focal_px: float
    centre: tuple[float, float, float]
    """Camera centre in world units (the plane is Z = 0)."""
    target: tuple[float, float, float]
    up_hint: tuple[float, float, float] = (0.0, 1.0, 0.0)
    k1: float = 0.0
    """Radial distortion in normalized image coordinates: x_d = x (1 + k1 r^2)."""

    def rotation(self) -> F:
        c, t = np.array(self.centre), np.array(self.target)
        z = (t - c) / np.linalg.norm(t - c)
        x = np.cross(z, np.array(self.up_hint))
        x /= np.linalg.norm(x)
        y = np.cross(z, x)
        return np.stack([x, y, z])

    def project(self, world: F) -> F:
        """World points (K, 3) -> distorted pixel positions (K, 2)."""
        cam = (world - np.array(self.centre)) @ self.rotation().T
        if np.any(cam[:, 2] <= 0):
            raise ValueError("a point is behind the camera")
        n = cam[:, :2] / cam[:, 2:3]
        r2 = np.sum(n**2, axis=1, keepdims=True)
        n = n * (1.0 + self.k1 * r2)
        out: F = n * self.focal_px + np.array([self.width / 2.0, self.height / 2.0])
        return out

    def corner_distortion_px(self) -> float:
        """Radial displacement (px) that k1 causes at the image corner."""
        rn = np.hypot(self.width / 2.0, self.height / 2.0) / self.focal_px
        return float(abs(self.k1) * rn**3 * self.focal_px)


def on_plane(xy: F) -> F:
    return np.concatenate([xy, np.zeros((len(xy), 1))], axis=1)


def clicks(pixels: F, sigma_px: float, rng: np.random.Generator) -> list[tuple[int, int]]:
    """The examiner's integer clicks at true positions with placement noise."""
    noisy = pixels + rng.normal(0.0, sigma_px, pixels.shape)
    return [(round(float(x)), round(float(y))) for x, y in noisy]


# -- rendering (UI fixture) -------------------------------------------------------------------


def render_checkerboard(cam: Camera, square: float, cols: int, rows: int) -> NDArray[np.uint8]:
    """A 1-bit image (0 black, 1 white) of a `cols` x `rows` checkerboard of `square`-unit
    squares at the plane origin, seen by an undistorted `cam`. Background white."""
    if cam.k1 != 0.0:
        raise ValueError("render without distortion")
    r = cam.rotation()
    c = np.array(cam.centre)
    ys, xs = np.mgrid[0 : cam.height, 0 : cam.width].astype(np.float64)
    n = np.stack(
        [
            (xs + 0.5 - cam.width / 2.0) / cam.focal_px,
            (ys + 0.5 - cam.height / 2.0) / cam.focal_px,
            np.ones_like(xs),
        ],
        axis=-1,
    )
    d = n @ r  # ray directions in world
    with np.errstate(divide="ignore", invalid="ignore"):
        t = -c[2] / d[..., 2]
    hit = c + t[..., None] * d
    inside = (
        (t > 0)
        & (hit[..., 0] >= 0)
        & (hit[..., 0] < cols * square)
        & (hit[..., 1] >= 0)
        & (hit[..., 1] < rows * square)
    )
    parity = (np.floor(hit[..., 0] / square) + np.floor(hit[..., 1] / square)) % 2
    img = np.ones((cam.height, cam.width), dtype=np.uint8)
    img[inside & (parity == 0)] = 0
    return img


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png_1bit(img: NDArray[np.uint8]) -> bytes:
    """A 1-bit grayscale PNG with stored (uncompressed) deflate blocks, so the bytes do not
    depend on the zlib build."""
    h, w = img.shape
    packed = np.packbits(img.astype(bool), axis=1)
    raw = b"".join(b"\x00" + bytes(row) for row in packed)
    return b"".join(
        [
            b"\x89PNG\r\n\x1a\n",
            _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 1, 0, 0, 0, 0)),
            _chunk(b"IDAT", zlib.compress(raw, 0)),
            _chunk(b"IEND", b""),
        ]
    )
