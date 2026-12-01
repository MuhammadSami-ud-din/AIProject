"""Code-built 3D fighter models.

Each fighter is a list of rigid *parts*: a procedural mesh placed in a bone's
local frame with a colour and material.  All parts of a fighter are baked into
one vertex buffer (position, normal, colour, material, bone index) so a whole
fighter draws in a single call with the bone matrices as a uniform array.

Bone-local frames (rest pose): limbs hang along -Y, the spine/neck/head point
along +Y, +X is the fighter's forward and +Z is the fighter's right side
(towards the camera).
"""

from dataclasses import dataclass, field
from functools import lru_cache
import math

import numpy as np

from frontend.render3d import meshes
from frontend.render3d.mathutil import compose
from frontend.render3d.skeleton import BONE_INDEX, NUM_BONES, Proportions

# material presets: (roughness, metalness, emissive, accent)
CLOTH = (0.85, 0.0, 0.0, 0.0)
SILK = (0.55, 0.0, 0.0, 0.0)
# A negative metalness flags a special surface for CHAR_FS: -1 skin, -2 hair, -3 eye.
SKIN = (0.55, -1.0, 0.0, 0.0)
LEATHER = (0.55, 0.0, 0.0, 0.0)
HAIR = (0.45, -2.0, 0.0, 0.0)
GOLD = (0.32, 0.9, 0.0, 0.6)
STEEL = (0.32, 0.92, 0.0, 0.0)
DARK_METAL = (0.45, 0.8, 0.0, 0.0)
GLOW = (0.5, 0.0, 2.6, 1.5)
EYE = (0.12, -3.0, 0.0, 0.0)


def srgb(c):
    return tuple((v / 255.0) ** 2.2 for v in c)


@dataclass
class Part:
    bone: str
    mesh: tuple          # (positions, normals)
    matrix: np.ndarray   # local placement inside the bone frame
    colour: tuple        # linear RGB
    material: tuple      # (rough, metal, emissive, accent)
    chain: int = -1      # >=0: part belongs to cloth chain bone (chain id, segment)
    seg: int = 0


@dataclass
class ChainSpec:
    """A verlet cloth/hair chain hanging from a bone (scarf, sash, headband tails)."""

    anchor_bone: str
    anchor: tuple            # offset in the anchor bone's frame
    segments: int
    seg_len: float
    width: float
    thickness: float
    colour: tuple            # sRGB
    tip_colour: tuple        # sRGB
    material: tuple = CLOTH
    gravity: float = 9.8
    drag: float = 0.10
    stiffness: float = 0.35  # pull back towards the rest direction
    rest_dir: tuple = (-0.6, -1.0, 0.0)  # model space (fighter faces +X)


@dataclass
class FighterModel:
    name: str
    props: Proportions
    parts: list = field(default_factory=list)
    chains: list = field(default_factory=list)
    accent: tuple = (1.0, 0.8, 0.3)    # linear rgb used for VFX / glow
    trail: tuple = (1.0, 0.8, 0.4)
    spark: tuple = (1.0, 0.7, 0.3)

    # ------------------------------------------------------------------
    def add(self, bone, mesh, t=(0, 0, 0), r=(0, 0, 0), s=(1, 1, 1), col=(200, 200, 200), mat=CLOTH):
        self.parts.append(Part(bone, mesh, compose(t, r, s), srgb(col), mat))

    def bake(self) -> np.ndarray:
        """Interleaved float32 vertex data: pos3 nrm3 col3 mat4 bone1 (14 floats)."""
        chunks = []
        for p in self.parts:
            pos, nrm = meshes.transform(p.mesh, p.matrix)
            n = len(pos)
            if p.chain >= 0:
                bone_id = NUM_BONES + self._chain_offset(p.chain) + p.seg
            else:
                bone_id = BONE_INDEX[p.bone]
            data = np.empty((n, 14), dtype="f4")
            data[:, 0:3] = pos
            data[:, 3:6] = nrm
            data[:, 6:9] = p.colour
            data[:, 9:13] = p.material
            data[:, 13] = bone_id
            chunks.append(data)
        return np.concatenate(chunks, axis=0)

    def _chain_offset(self, chain_id: int) -> int:
        return sum(c.segments for c in self.chains[:chain_id])

    @property
    def num_gpu_bones(self) -> int:
        return NUM_BONES + sum(c.segments for c in self.chains)

    def add_chain(self, spec: ChainSpec):
        cid = len(self.chains)
        self.chains.append(spec)
        for i in range(spec.segments):
            t = i / max(1, spec.segments - 1)
            col = tuple(a + (b - a) * t for a, b in zip(spec.colour, spec.tip_colour))
            w = spec.width * (1.0 - 0.35 * t)
            mesh = meshes.rounded_box(spec.thickness, spec.seg_len * 1.15, w, min(spec.thickness, w) * 0.45, 2)
            self.parts.append(Part("root", mesh, compose((0, -spec.seg_len * 0.5, 0)), srgb(col), spec.material,
                                   chain=cid, seg=i))


# ---------------------------------------------------------------------------
# Shared body-part helpers
# ---------------------------------------------------------------------------

def _rb(sx, sy, sz, radius):
    """Rounded box with tessellation scaled to its size (keeps vertex counts sane)."""
    big = max(sx, sy, sz)
    n = 2 if big < 0.1 else 4
    return meshes.rounded_box(sx, sy, sz, radius, n)




def _sph(r, detail=1):
    """Sphere with tessellation scaled to its size."""
    if r < 0.03:
        return meshes.sphere(r, 8, 6)
    if r < 0.07:
        return meshes.sphere(r, 12, 8)
    return meshes.sphere(r, 16 if detail else 12, 10 if detail else 8)


def _limb(m: FighterModel, bone, length, r_top, r_bot, col, mat=CLOTH, sx=1.0, sz=1.0, t0=0.0):
    m.add(bone, meshes.capsule(r_top, r_bot, length - t0), t=(0, -t0, 0), s=(sx, 1, sz), col=col, mat=mat)


def _mlimb(m: FighterModel, bone, length, prof, col, mat=CLOTH, sx=1.0, sz=1.0, x=0.0, z=0.0, segs=16, y0=0.0):
    """Sculpted limb: a smooth lathe along -Y.  prof = ((t, r), ...) with t in [0, 1] of ``length``.

    Gives real muscle shapes (deltoid/bicep swell, forearm taper, calf bulge)
    instead of straight capsules.
    """
    r0, r1 = prof[0][1], prof[-1][1]
    pts = [(0.0, r0 * 0.85), (r0 * 0.72, r0 * 0.58)]
    pts += [(round(r, 5), round(-t * length, 5)) for t, r in prof]
    pts += [(r1 * 0.72, -length - r1 * 0.58), (0.0, -length - r1 * 0.85)]
    m.add(bone, meshes.lathe_smooth(tuple(pts), segs), t=(x, y0, z), s=(sx, 1, sz), col=col, mat=mat)


def _ring(m: FighterModel, bone, y, r, thick, col, mat=CLOTH, sx=1.0, sz=1.0, x=0.0, z=0.0, rot=(0, 0, 0)):
    """A flattened band (cuff / wrap / trim) - a short smooth cylinder, not a torus 'poker chip'."""
    h = thick
    prof = ((r * 0.92, h * 0.5), (r, h * 0.3), (r, -h * 0.3), (r * 0.92, -h * 0.5))
    m.add(bone, meshes.lathe_smooth(prof, 16), t=(x, y, z), r=rot, s=(sx, 1, sz), col=col, mat=mat)


def _foot(m: FighterModel, side, p: Proportions, col, mat=LEATHER, length=0.25, width=0.10, height=0.085):
    m.add("foot_" + side, _rb(length, height, width, 0.035),
          t=(0.055, -p.ankle_h + height / 2 - 0.005, 0), col=col, mat=mat)


def _boot(m: FighterModel, side, p: Proportions, col, sole=(30, 26, 24), mat=LEATHER, length=0.26, width=0.105,
          height=0.09, cuff=None, toe_col=None, split_toe=False):
    """Shaped boot: sole, tapered upper, rounded toe cap, heel, optional cuff."""
    b = "foot_" + side
    fy = -p.ankle_h
    m.add(b, _rb(length * 1.02, 0.026, width * 1.04, 0.011), t=(0.055, fy + 0.012, 0), col=sole, mat=LEATHER)
    m.add(b, _rb(length * 0.72, height, width, height * 0.42), t=(0.015, fy + 0.024 + height * 0.45, 0),
          col=col, mat=mat)
    tc = toe_col or col
    if split_toe:
        m.add(b, _sph(width * 0.36), t=(0.055 + length * 0.36, fy + 0.042, -width * 0.18), s=(1.25, 0.75, 0.85),
              col=tc, mat=mat)
        m.add(b, _sph(width * 0.24), t=(0.055 + length * 0.38, fy + 0.04, width * 0.28), s=(1.2, 0.75, 0.9),
              col=tc, mat=mat)
    else:
        m.add(b, _sph(width * 0.52), t=(0.055 + length * 0.3, fy + 0.042, 0), s=(1.3, 0.72, 0.98), col=tc, mat=mat)
    m.add(b, _sph(width * 0.48), t=(0.055 - length * 0.38, fy + 0.05, 0), s=(0.9, 0.95, 0.95), col=col, mat=mat)
    if cuff is not None:
        _ring(m, b, fy + 0.02 + height + 0.012, width * 0.5, 0.035, cuff, mat)


def _bare_foot(m: FighterModel, side, p: Proportions, skin, wrap=None):
    b = "foot_" + side
    fy = -p.ankle_h
    m.add(b, _rb(0.17, 0.06, 0.092, 0.028), t=(0.035, fy + 0.032, 0), col=skin, mat=SKIN)
    m.add(b, _sph(0.045), t=(0.12, fy + 0.025, 0), s=(1.25, 0.6, 1.05), col=skin, mat=SKIN)
    for k in range(4):
        m.add(b, _sph(0.013), t=(0.168, fy + 0.016, (k - 1.5) * 0.019 - 0.004), col=skin, mat=SKIN)
    m.add(b, _sph(0.017), t=(0.168, fy + 0.018, 0.038), col=skin, mat=SKIN)
    m.add(b, _sph(0.042), t=(-0.045, fy + 0.04, 0), col=skin, mat=SKIN)
    if wrap is not None:
        _ring(m, b, fy + 0.07, 0.05, 0.03, wrap)
        m.add(b, _rb(0.07, 0.022, 0.096, 0.01), t=(0.07, fy + 0.05, 0), r=(0, 0, -12), col=wrap)


def _fist(m: FighterModel, side, p: Proportions, col, mat=SKIN, size=1.0, wrap_col=None, glove=False,
          knuckle_col=None):
    """A real fist: back of hand, curled finger block with 4 knuckles and finger ridges, wrapping thumb."""
    s = p.fist_r * size
    h = "hand_" + side
    zs = 1 if side == "r" else -1
    kc = knuckle_col or col
    # back of hand / palm
    m.add(h, _rb(s * 1.5, s * 1.35, s * 1.62, s * 0.5), t=(-s * 0.08, -s * 0.72, 0), col=col, mat=mat)
    # curled fingers (front, towards +X) ending in the knuckle row at the bottom (-Y = punch direction)
    m.add(h, _rb(s * 1.0, s * 0.95, s * 1.6, s * 0.42), t=(s * 0.35, -s * 1.42, 0), col=col, mat=mat)
    for k in range(4):
        zz = (k - 1.5) * s * 0.4
        m.add(h, _sph(s * 0.25), t=(-s * 0.05, -s * 1.78, zz), s=(1.05, 0.85, 0.9), col=kc, mat=mat)
        m.add(h, meshes.capsule(s * 0.2, s * 0.19, s * 0.52, 8, 2), t=(s * 0.82, -s * 1.15, zz), col=col, mat=mat)
    # thumb wraps across the front of the curled fingers
    m.add(h, meshes.capsule(s * 0.26, s * 0.22, s * 0.75, 8, 3), t=(s * 0.55, -s * 0.85, -zs * s * 0.7),
          r=(zs * 70, 0, 0), col=col, mat=mat)
    if wrap_col is not None:
        _ring(m, h, -s * 0.35, s * 0.92, s * 0.55, wrap_col, CLOTH, sx=0.95, sz=1.0)
    if glove:
        # padded glove cuff
        _ring(m, h, -s * 0.05, s * 1.0, s * 0.7, kc, mat)


def _face(m: FighterModel, p: Proportions, skin, eye_col=(60, 42, 30), brow_col=(40, 30, 25), brow_angle=10.0,
          eyes=True, mouth=True, nose=True, jaw=1.0):
    """Head with sculpted features: skull, cheekbones, jaw, nose, lids, eyes with iris + catch light."""
    r = p.head_r
    # skull + one smooth egg-shaped face/jaw volume (few overlapping surfaces -> clean shading)
    m.add("head", meshes.sphere(r, 20, 14), t=(-r * 0.05, r * 1.04, 0), s=(1.02, 1.04, 0.9), col=skin, mat=SKIN)
    m.add("head", meshes.lathe_smooth(((0.0, r * 0.62), (r * 0.42, r * 0.56), (r * 0.6, r * 0.3),
                                       (r * 0.58, -r * 0.05), (r * 0.42, -r * 0.4), (r * 0.2, -r * 0.56),
                                       (0.0, -r * 0.6)), 20),
          t=(r * 0.28, r * 0.86, 0), s=(1.05, 1.0, 1.25 * jaw), col=skin, mat=SKIN)
    # ears with an inner fold
    for zs in (-1, 1):
        m.add("head", _sph(r * 0.2), t=(-r * 0.08, r * 0.92, zs * r * 0.86), s=(1.0, 1.35, 0.45), col=skin, mat=SKIN)
    if nose:
        m.add("head", _rb(r * 0.2, r * 0.45, r * 0.16, r * 0.07), t=(r * 0.9, r * 0.9, 0), r=(0, 0, -12),
              col=skin, mat=SKIN)
        m.add("head", _sph(r * 0.15), t=(r * 1.02, r * 0.72, 0), s=(1.0, 0.85, 1.2), col=skin, mat=SKIN)
    if mouth:
        lip = tuple(int(c * 0.72) for c in skin)
        m.add("head", _rb(r * 0.1, r * 0.06, r * 0.46, r * 0.025), t=(r * 0.79, r * 0.52, 0), col=lip, mat=SKIN)
        m.add("head", _rb(r * 0.12, r * 0.07, r * 0.38, r * 0.03), t=(r * 0.75, r * 0.45, 0),
              col=tuple(int(c * 0.85) for c in skin), mat=SKIN)
    if eyes:
        for zs in (-1, 1):
            ez = zs * r * 0.36
            m.add("head", _sph(r * 0.16), t=(r * 0.82, r * 1.0, ez), s=(0.62, 0.72, 1.0), col=(236, 232, 226), mat=EYE)
            m.add("head", _sph(r * 0.09), t=(r * 0.89, r * 0.99, ez - zs * r * 0.01), s=(0.6, 1.0, 1.0), col=eye_col,
                  mat=EYE)
            m.add("head", _sph(r * 0.045), t=(r * 0.935, r * 0.99, ez - zs * r * 0.01), s=(0.5, 1.0, 1.0),
                  col=(8, 6, 6), mat=EYE)
            # upper lid
            m.add("head", _rb(r * 0.16, r * 0.07, r * 0.38, r * 0.03), t=(r * 0.86, r * 1.1, ez), r=(zs * 6, 0, -18),
                  col=tuple(int(c * 0.8) for c in skin), mat=SKIN)
            # brow (angled: positive = stern / angry)
            m.add("head", _rb(r * 0.2, r * 0.085, r * 0.46, r * 0.035), t=(r * 0.88, r * 1.22, ez),
                  r=(zs * brow_angle, 0, -12), col=brow_col, mat=HAIR)


def _head_base(m: FighterModel, p: Proportions, skin, face_fwd=True, eyes=True, eye_col=(30, 22, 18)):
    _face(m, p, skin, eye_col=eye_col, eyes=eyes)


def _torso(m: FighterModel, p: Proportions, col_chest, col_belly, col_hips, chest_scale=(1, 1, 1), mat=CLOTH):
    w, d = p.torso_w, p.torso_d
    # hips (wedge-ish block, narrower than the shoulders)
    m.add("pelvis", meshes.lathe_smooth(((0.0, 0.07), (0.15, 0.065), (0.19, 0.0), (0.18, -0.07), (0.12, -0.12),
                                         (0.0, -0.13)), 18),
          t=(0, 0.0, 0), s=(d / 0.40, 1.0, w * 0.9 / 0.38), col=col_hips, mat=mat)
    # abdomen: tapered waist joining hips to chest
    m.add("spine", meshes.lathe_smooth(((0.0, 0.0), (0.15, -0.005), (0.165, -0.06), (0.16, -0.14), (0.15, -0.20),
                                        (0.0, -0.21)), 18),
          t=(0.0, p.spine_len + 0.02, 0), s=(d * 0.95 / 0.33, p.spine_len / 0.2, w * 0.85 / 0.33), col=col_belly,
          mat=mat)
    # chest: V-taper (broad shoulders, narrow waist)
    cs = chest_scale
    m.add("chest", meshes.lathe_smooth(((0.0, 0.165), (0.10, 0.16), (0.175, 0.135), (0.205, 0.08), (0.2, 0.0),
                                        (0.17, -0.08), (0.145, -0.14), (0.0, -0.15)), 24),
          t=(0.0, p.chest_len * 0.48, 0), s=(d / 0.40 * cs[0], p.chest_len / 0.31 * cs[1], w / 0.40 * cs[2]),
          col=col_chest, mat=mat)
    # trapezius slope up to the neck
    m.add("chest", meshes.sphere(1.0, 16, 8), t=(-0.01, p.chest_len * 0.86, 0),
          s=(d * 0.36, 0.075, w * 0.38), col=col_chest, mat=mat)
    # shoulder blades / back muscles
    for zs in (-1, 1):
        m.add("chest", _sph(0.07), t=(-d * 0.3, p.chest_len * 0.55, zs * w * 0.22), s=(0.6, 1.3, 1.2),
              col=col_chest, mat=mat)


def _pecs(m: FighterModel, p: Proportions, col, mat=SKIN, size=1.0, abs_rows=0):
    d = p.torso_d
    for zs in (-1, 1):
        m.add("chest", _sph(0.075 * size), t=(d * 0.33, p.chest_len * 0.66, zs * 0.075 * size),
              s=(0.55, 0.78, 1.15), r=(zs * -8, 0, 0), col=col, mat=mat)
    for k in range(abs_rows):
        for zs in (-1, 1):
            m.add("spine", _rb(0.03, 0.05, 0.058, 0.02), t=(d * 0.42, p.spine_len - 0.03 - k * 0.058, zs * 0.034),
                  col=col, mat=mat)


def _neck(m: FighterModel, p: Proportions, col, r=0.055, mat=SKIN):
    m.add("neck", meshes.lathe_smooth(((0.0, p.neck_len + 0.05), (r * 0.85, p.neck_len + 0.035),
                                       (r * 0.95, p.neck_len * 0.5), (r * 1.18, 0.0), (r * 1.45, -0.04),
                                       (0.0, -0.05)), 16),
          t=(0.0, 0.0, 0), s=(0.95, 1, 1.0), col=col, mat=mat)


def _muscle_arm(m: FighterModel, side, p: Proportions, skin, mass=1.0, forearm_skin=True, upper_skin=True,
                fore_col=None, upper_col=None):
    """Deltoid + biceps/triceps upper arm and a tapering forearm."""
    zs = -1 if side == "l" else 1
    ua, fa = "upperarm_" + side, "forearm_" + side
    k = mass
    uc = skin if upper_skin else upper_col
    if upper_skin:
        m.add(ua, _sph(0.085 * k), t=(0.0, -0.03, zs * 0.008), s=(1.08, 1.12, 1.0), col=skin, mat=SKIN)
        _mlimb(m, ua, p.upper_arm, ((0.0, 0.062 * k), (0.25, 0.064 * k), (0.5, 0.06 * k), (0.8, 0.05 * k),
                                    (1.0, 0.044 * k)), skin, SKIN)
        # biceps (front) and triceps (back)
        m.add(ua, _sph(0.045 * k), t=(0.03 * k, -0.15, 0), s=(0.95, 1.9, 1.0), col=skin, mat=SKIN)
        m.add(ua, _sph(0.042 * k), t=(-0.028 * k, -0.11, 0), s=(0.9, 2.0, 1.0), col=skin, mat=SKIN)
    elif uc is not None:
        _mlimb(m, ua, p.upper_arm, ((0.0, 0.066 * k), (0.4, 0.064 * k), (1.0, 0.05 * k)), uc, CLOTH)
    fc = skin if forearm_skin else fore_col
    if fc is not None:
        mt = SKIN if forearm_skin else CLOTH
        _mlimb(m, fa, p.forearm, ((0.0, 0.046 * k), (0.18, 0.056 * k), (0.45, 0.05 * k), (0.8, 0.038 * k),
                                  (1.0, 0.034 * k)), fc, mt, sx=0.95, sz=1.05)


def _leg(m: FighterModel, side, p: Proportions, col, mat=CLOTH, k=1.0, baggy=1.0):
    th, sn = "thigh_" + side, "shin_" + side
    b = baggy
    _mlimb(m, th, p.thigh, ((0.0, 0.088 * k * b), (0.25, 0.092 * k * b), (0.6, 0.08 * k * b), (1.0, 0.066 * k)),
           col, mat)
    _mlimb(m, sn, p.shin, ((0.0, 0.066 * k), (0.22, 0.072 * k * b), (0.6, 0.06 * k * b), (1.0, 0.046 * k)),
           col, mat, x=-0.004)
    # knee
    m.add(sn, _sph(0.05 * k), t=(0.03, -0.01, 0), s=(0.8, 1.0, 1.0), col=col, mat=mat)


# ---------------------------------------------------------------------------
# GOLDEN — regal tactician master: white robe, gold trim, grey topknot, beard
# ---------------------------------------------------------------------------

def build_golden() -> FighterModel:
    p = Proportions(pelvis_h=0.98, spine_len=0.21, chest_len=0.27, neck_len=0.07, head_r=0.112,
                    shoulder_half=0.205, upper_arm=0.29, forearm=0.27, thigh=0.45, shin=0.44, arm_r=0.05,
                    leg_r=0.07, torso_w=0.35, torso_d=0.22, fist_r=0.052)
    m = FighterModel("Golden", p, accent=srgb((255, 205, 90)), trail=srgb((255, 215, 120)),
                     spark=srgb((255, 220, 140)))
    skin = (214, 166, 124)
    robe = (240, 236, 226)
    robe_shade = (212, 206, 194)
    under = (60, 48, 70)
    gold = (232, 178, 64)
    gold_hi = (255, 214, 110)
    hair = (200, 200, 206)
    _torso(m, p, robe, robe, robe_shade, chest_scale=(1.05, 1.0, 1.0), mat=SILK)
    # high mandarin collar with gold edge
    _ring(m, "neck", 0.0, 0.07, 0.06, robe, SILK, sx=1.05)
    _ring(m, "neck", 0.032, 0.072, 0.014, gold, GOLD, sx=1.05)
    # crossed lapels: robe overlap with gold piping
    m.add("chest", _rb(0.026, 0.38, 0.05, 0.012), t=(p.torso_d * 0.47, p.chest_len * 0.5, 0.02), r=(30, 0, 0),
          col=gold, mat=GOLD)
    m.add("chest", _rb(0.025, 0.3, 0.04, 0.01), t=(p.torso_d * 0.45, p.chest_len * 0.6, -0.05), r=(-28, 0, 0),
          col=gold_hi, mat=GOLD)
    # compass emblem with glowing core
    m.add("chest", meshes.torus(0.045, 0.01, 18, 6), t=(p.torso_d * 0.47, p.chest_len * 0.58, 0.095),
          r=(0, 0, 90), col=gold_hi, mat=GOLD)
    m.add("chest", _sph(0.018), t=(p.torso_d * 0.5, p.chest_len * 0.58, 0.095), s=(0.5, 1, 1),
          col=(255, 200, 90), mat=GLOW)
    for a in (0, 90, 180, 270):
        m.add("chest", meshes.wedge(0.012, 0.04, 0.01), t=(p.torso_d * 0.5, p.chest_len * 0.58, 0.095),
              r=(a, 0, 0), col=gold_hi, mat=GOLD)
    # broad gold obi sash with knot + dark under-belt
    _ring(m, "spine", 0.075, 0.205, 0.11, gold, GOLD, sx=p.torso_d / 0.36)
    _ring(m, "spine", 0.02, 0.2, 0.025, under, LEATHER, sx=p.torso_d / 0.36)
    m.add("spine", _rb(0.05, 0.07, 0.09, 0.02), t=(p.torso_d * 0.55, 0.07, 0.07), col=gold_hi, mat=GOLD)
    # layered robe skirt: front + back tabards with gold hems, side panels
    for xs, colr in ((1, robe), (-1, robe_shade)):
        m.add("pelvis", _rb(0.03, 0.5, 0.2, 0.012), t=(xs * p.torso_d * 0.47, -0.25, 0.0), r=(0, 0, xs * -4),
              col=colr, mat=SILK)
        m.add("pelvis", _rb(0.034, 0.03, 0.205, 0.01), t=(xs * p.torso_d * 0.5, -0.49, 0.0), col=gold, mat=GOLD)
        m.add("pelvis", _rb(0.034, 0.47, 0.016, 0.006), t=(xs * p.torso_d * 0.5, -0.26, 0.095), col=gold, mat=GOLD)
        m.add("pelvis", _rb(0.034, 0.47, 0.016, 0.006), t=(xs * p.torso_d * 0.5, -0.26, -0.095), col=gold, mat=GOLD)
    m.add("pelvis", meshes.cylinder(0.2, 0.235, 0.18, 22), t=(0.0, 0.0, 0), s=(0.75, 1, 1.0), col=robe, mat=SILK)
    for side in ("l", "r"):
        zs = -1 if side == "l" else 1
        # wide trousers tucked into wrapped shins, soft shoes
        _leg(m, side, p, (226, 220, 206), SILK, k=1.0, baggy=1.25)
        for j in range(3):
            _ring(m, "shin_" + side, -p.shin + 0.1 + j * 0.035, 0.054 + j * 0.003, 0.03, under, CLOTH)
        _ring(m, "shin_" + side, -p.shin + 0.2, 0.06, 0.016, gold, GOLD)
        _boot(m, side, p, (70, 56, 46), sole=(40, 32, 28), length=0.25, width=0.1, height=0.07)
        # shoulder mantle pads with gold rim
        m.add("upperarm_" + side, _sph(0.092), t=(0, -0.02, zs * 0.008), s=(1.05, 0.85, 1.05), col=robe, mat=SILK)
        _ring(m, "upperarm_" + side, -0.075, 0.082, 0.018, gold, GOLD)
        # wide flowing sleeves to the elbow, bare forearms with ornate bracers
        _mlimb(m, "upperarm_" + side, p.upper_arm, ((0.0, 0.068), (0.5, 0.074), (0.9, 0.086), (1.0, 0.088)),
               robe, SILK)
        _ring(m, "upperarm_" + side, -p.upper_arm + 0.01, 0.088, 0.02, gold, GOLD)
        _muscle_arm(m, side, p, skin, mass=0.92, upper_skin=False)
        m.add("forearm_" + side, meshes.cylinder(0.058, 0.052, 0.15, 18), t=(0, -0.09, 0), col=gold, mat=GOLD)
        _ring(m, "forearm_" + side, -0.095, 0.061, 0.016, gold_hi, GOLD)
        _ring(m, "forearm_" + side, -0.235, 0.055, 0.016, gold_hi, GOLD)
        m.add("forearm_" + side, _rb(0.05, 0.06, 0.012, 0.005), t=(0.0, -0.165, zs * 0.056), col=(255, 200, 90),
              mat=GLOW)
        _fist(m, side, p, skin)
    _neck(m, p, skin, 0.05)
    _face(m, p, skin, eye_col=(150, 110, 50), brow_col=hair, brow_angle=4.0, mouth=False)
    r = p.head_r
    # silver hair swept back into a topknot
    m.add("head", meshes.sphere(r * 1.1, 20, 14), t=(-r * 0.2, r * 1.2, 0), s=(1.0, 0.95, 0.98), col=hair,
          mat=HAIR)
    for zs in (-1, 1):
        m.add("head", _rb(r * 0.9, r * 0.5, r * 0.25, r * 0.12), t=(-r * 0.1, r * 1.05, zs * r * 0.82),
              r=(0, 0, -8), col=hair, mat=HAIR)
    _ring(m, "head", r * 1.45, r * 1.0, r * 0.12, gold, GOLD, sx=1.04, sz=0.93, x=-r * 0.1, rot=(0, 0, 8))
    m.add("head", _sph(r * 0.06), t=(r * 0.93, r * 1.58, 0), col=(255, 200, 90), mat=GLOW)
    m.add("head", _sph(r * 0.4), t=(-r * 0.2, r * 2.08, 0), s=(1.0, 0.95, 1.0), col=hair, mat=HAIR)
    m.add("head", meshes.torus(r * 0.28, r * 0.075, 16, 6), t=(-r * 0.2, r * 1.84, 0), col=gold, mat=GOLD)
    m.add("head", meshes.wedge(r * 0.1, r * 0.9, r * 0.1), t=(-r * 0.2, r * 1.9, 0), r=(90, 0, 0), col=gold_hi,
          mat=GOLD)
    # long hair at the back
    m.add("head", _rb(r * 0.6, r * 1.7, r * 1.4, r * 0.28), t=(-r * 0.8, r * 0.4, 0), r=(0, 0, -8),
          col=hair, mat=HAIR)
    # beard (layered) + moustache with drooping ends
    m.add("head", meshes.lathe_smooth(((0.0, 0.0), (0.05, -0.01), (0.056, -0.05), (0.035, -0.11), (0.0, -0.15)),
                                      14),
          t=(r * 0.64, r * 0.45, 0), s=(0.9, 1.0, 1.25), r=(0, 0, 14), col=hair, mat=HAIR)
    m.add("head", _rb(r * 0.18, r * 0.12, r * 0.85, r * 0.05), t=(r * 0.93, r * 0.62, 0), col=hair, mat=HAIR)
    for zs in (-1, 1):
        m.add("head", meshes.capsule(r * 0.05, r * 0.03, r * 0.4, 8, 2), t=(r * 0.92, r * 0.6, zs * r * 0.4),
              r=(0, 0, 8), col=hair, mat=HAIR)
    # trailing gold sash ends
    m.add_chain(ChainSpec("pelvis", (0.02, 0.06, -0.20), 6, 0.075, 0.09, 0.018, gold, (250, 205, 100), GOLD,
                          rest_dir=(-0.5, -1.0, -0.2), stiffness=0.25))
    m.add_chain(ChainSpec("pelvis", (-0.04, 0.06, -0.17), 5, 0.075, 0.08, 0.018, gold, (250, 205, 100), GOLD,
                          rest_dir=(-0.9, -1.0, -0.1), stiffness=0.25))
    return m


# ---------------------------------------------------------------------------
# CRIMSON — aggressive red brawler: sleeveless gi, bare arms, hand wraps
# ---------------------------------------------------------------------------

def build_crimson() -> FighterModel:
    p = Proportions(pelvis_h=0.98, spine_len=0.20, chest_len=0.28, neck_len=0.065, head_r=0.11,
                    shoulder_half=0.23, upper_arm=0.29, forearm=0.27, thigh=0.45, shin=0.44, arm_r=0.06,
                    leg_r=0.075, torso_w=0.40, torso_d=0.25, fist_r=0.058)
    m = FighterModel("Crimson", p, accent=srgb((255, 70, 40)), trail=srgb((255, 90, 40)),
                     spark=srgb((255, 120, 50)))
    skin = (205, 150, 108)
    red = (196, 28, 32)
    red_dark = (128, 16, 22)
    black = (24, 20, 22)
    wrap = (236, 228, 214)
    gold = (232, 178, 64)
    _torso(m, p, red, red, black, chest_scale=(1.0, 1.0, 1.08))
    # open gi: bare chest V with pecs + black lapels with red piping
    m.add("chest", _sph(1.0), t=(p.torso_d * 0.36, p.chest_len * 0.6, 0), s=(0.07, 0.14, 0.1), col=skin, mat=SKIN)
    _pecs(m, p, skin, size=0.85)
    for zs in (-1, 1):
        m.add("chest", _rb(0.034, 0.37, 0.055, 0.015),
              t=(p.torso_d * 0.44, p.chest_len * 0.5, zs * 0.085), r=(zs * -16, 0, 0), col=black, mat=CLOTH)
        m.add("chest", _rb(0.036, 0.37, 0.012, 0.005),
              t=(p.torso_d * 0.445, p.chest_len * 0.5, zs * 0.06), r=(zs * -16, 0, 0), col=gold, mat=GOLD)
    # flame emblem on the back + glowing chest sigil
    for k, (h, zz) in enumerate(((0.12, 0.0), (0.08, 0.045), (0.08, -0.045))):
        m.add("chest", meshes.wedge(0.04, h, 0.016), t=(-p.torso_d * 0.47, p.chest_len * 0.35, zz),
              r=(zz * -300, 0, 0), col=(255, 140, 30), mat=GLOW)
    m.add("chest", meshes.wedge(0.045, 0.08, 0.016), t=(p.torso_d * 0.46, p.chest_len * 0.3, 0.13), r=(0, 0, -6),
          col=(255, 150, 30), mat=GLOW)
    # black belt with a proper knot and hanging tails
    _ring(m, "spine", 0.05, 0.215, 0.07, black, CLOTH, sx=p.torso_d / 0.40)
    m.add("spine", _rb(0.04, 0.05, 0.07, 0.018), t=(p.torso_d * 0.55, 0.05, 0.03), col=black)
    for zz, rz in ((0.0, -6), (0.06, 8)):
        m.add("spine", _rb(0.02, 0.2, 0.045, 0.008), t=(p.torso_d * 0.56, -0.06, zz + 0.02), r=(0, 0, rz),
              col=black)
    for side in ("l", "r"):
        zs = -1 if side == "l" else 1
        # torn gi armholes (frayed red trim on shoulders)
        m.add("chest", _sph(0.08), t=(0.0, p.chest_len - 0.05, zs * (p.shoulder_half - 0.07)),
              s=(1.1, 0.5, 0.9), col=red_dark)
        for j in range(3):
            m.add("chest", meshes.wedge(0.03, 0.05, 0.02),
                  t=(-0.04 + j * 0.04, p.chest_len - 0.1, zs * (p.shoulder_half - 0.02)), r=(0, 0, 180),
                  col=red_dark)
        # heavily muscled bare arms
        _muscle_arm(m, side, p, skin, mass=1.12)
        # white hand wraps over the forearm + knuckles, with a red tie
        for k in range(5):
            _ring(m, "forearm_" + side, -0.13 - k * 0.03, 0.047 - k * 0.0018, 0.03, wrap, CLOTH,
                  rot=(zs * (8 if k % 2 else -8), 0, 0))
        _ring(m, "forearm_" + side, -0.115, 0.05, 0.014, red, CLOTH)
        _fist(m, side, p, wrap, CLOTH, size=1.06, knuckle_col=(250, 242, 228))
        # baggy black gi pants with red shin wraps, bare feet
        _leg(m, side, p, black, CLOTH, k=1.05, baggy=1.2)
        for j in range(4):
            _ring(m, "shin_" + side, -p.shin + 0.06 + j * 0.03, 0.05 + j * 0.002, 0.026,
                  red if j % 2 else red_dark, CLOTH, rot=(zs * (6 if j % 2 else -6), 0, 0))
        _bare_foot(m, side, p, skin, wrap=wrap)
    _neck(m, p, skin, 0.066)
    _face(m, p, skin, eye_col=(70, 40, 24), brow_col=black, brow_angle=22.0, jaw=1.1)
    r = p.head_r
    # spiky black hair
    m.add("head", meshes.sphere(r * 1.08, 20, 14), t=(-r * 0.16, r * 1.16, 0), s=(1.0, 0.92, 0.98), col=black,
          mat=HAIR)
    spikes = [(-55, 0, 0.0), (-85, 0, 0.0), (-115, 0, 0.0), (-35, 22, 0.55), (-70, 26, 0.6), (-105, 22, 0.55),
              (-35, -22, -0.55), (-70, -26, -0.6), (-105, -22, -0.55), (-10, 0, 0.0), (-15, 28, 0.5),
              (-15, -28, -0.5), (-140, 0, 0.0), (-125, 30, 0.45), (-125, -30, -0.45)]
    for (zr, xr, zoff) in spikes:
        m.add("head", meshes.wedge(r * 0.7, r * 1.2, r * 0.45),
              t=(-r * 0.2, r * 1.45, zoff * r), r=(xr, 0, zr), col=black, mat=HAIR)
    # sideburns
    for zs in (-1, 1):
        m.add("head", _rb(r * 0.3, r * 0.5, r * 0.12, r * 0.05), t=(r * 0.1, r * 0.85, zs * r * 0.85),
              col=black, mat=HAIR)
    # fringe over the brow
    for zz, rx in ((-0.35, 18), (0.0, 0), (0.35, -18)):
        m.add("head", meshes.wedge(r * 0.45, r * 0.6, r * 0.35), t=(r * 0.62, r * 1.62, zz * r),
              r=(rx, 0, -150), col=black, mat=HAIR)
    # red headband with a metal plate + tails
    _ring(m, "head", r * 1.4, r * 1.07, r * 0.26, red, CLOTH, sx=1.04, sz=0.94, x=-r * 0.06, rot=(0, 0, -14))
    m.add_chain(ChainSpec("head", (-r * 0.98, r * 1.3, -0.03), 5, 0.07, 0.045, 0.012, red, red_dark,
                          rest_dir=(-1.0, -0.4, -0.15), stiffness=0.3))
    m.add_chain(ChainSpec("head", (-r * 0.98, r * 1.27, 0.03), 4, 0.07, 0.04, 0.012, red, red_dark,
                          rest_dir=(-1.0, -0.6, 0.15), stiffness=0.3))
    return m


# ---------------------------------------------------------------------------
# SHADOW — hooded ninja: purple hood, mask, teal eyes, long trailing scarf
# ---------------------------------------------------------------------------

def build_shadow() -> FighterModel:
    p = Proportions(pelvis_h=0.95, spine_len=0.20, chest_len=0.25, neck_len=0.07, head_r=0.105,
                    shoulder_half=0.185, upper_arm=0.29, forearm=0.27, thigh=0.45, shin=0.44, arm_r=0.045,
                    leg_r=0.062, torso_w=0.31, torso_d=0.20, fist_r=0.048)
    m = FighterModel("Shadow", p, accent=srgb((80, 255, 220)), trail=srgb((170, 90, 255)),
                     spark=srgb((150, 110, 255)))
    purple = (92, 44, 138)
    purple_dark = (52, 26, 82)
    black = (22, 20, 28)
    grey = (46, 44, 56)
    metal = (78, 70, 100)
    silver = (200, 200, 215)
    skin = (200, 160, 130)
    teal = (90, 255, 225)
    _torso(m, p, purple, purple_dark, black)
    # chest armour: segmented dark-metal plate with a glowing seam
    m.add("chest", _rb(0.07, 0.17, 0.2, 0.03), t=(p.torso_d * 0.36, p.chest_len * 0.62, 0), col=metal,
          mat=DARK_METAL)
    m.add("chest", _rb(0.012, 0.13, 0.012, 0.005), t=(p.torso_d * 0.54, p.chest_len * 0.62, 0), col=teal, mat=GLOW)
    # cross straps
    m.add("chest", _rb(0.03, 0.42, 0.035, 0.012), t=(p.torso_d * 0.46, p.chest_len * 0.5, 0), r=(28, 0, 0),
          col=black)
    m.add("chest", _rb(0.03, 0.42, 0.035, 0.012), t=(-p.torso_d * 0.46, p.chest_len * 0.5, 0), r=(-28, 0, 0),
          col=black)
    # katana on the back (scabbard + hilt + guard)
    sy, sz = p.chest_len * 0.95, -0.1      # scabbard mouth (behind the left shoulder), runs to the right hip
    m.add("chest", meshes.capsule(0.03, 0.026, 0.5, 10, 2), t=(-p.torso_d * 0.62, sy, sz),
          r=(-40, 0, 0), col=(30, 24, 36), mat=LEATHER)
    m.add("chest", meshes.cylinder(0.031, 0.028, 0.06, 10), t=(-p.torso_d * 0.62, sy - 0.34, sz + 0.28),
          r=(-40, 0, 0), col=silver, mat=STEEL)
    m.add("chest", meshes.capsule(0.016, 0.016, 0.15, 8, 2), t=(-p.torso_d * 0.62, sy + 0.135, sz - 0.113),
          r=(-40, 0, 0), col=purple_dark, mat=CLOTH)
    m.add("chest", meshes.cylinder(0.045, 0.045, 0.014, 14), t=(-p.torso_d * 0.62, sy + 0.006, sz - 0.005),
          r=(-40, 0, 0), col=silver, mat=STEEL)
    # belt with pouches
    _ring(m, "spine", 0.06, 0.185, 0.07, black, LEATHER, sx=p.torso_d / 0.34)
    for zz in (-0.1, 0.1):
        m.add("spine", _rb(0.05, 0.06, 0.05, 0.015), t=(p.torso_d * 0.3, 0.04, zz), col=grey, mat=LEATHER)
    m.add("spine", _rb(0.03, 0.04, 0.05, 0.01), t=(p.torso_d * 0.55, 0.06, 0), col=silver, mat=STEEL)
    # front / back tabard flaps
    m.add("pelvis", _rb(0.03, 0.34, 0.13, 0.012), t=(p.torso_d * 0.5, -0.17, 0.0), col=purple)
    m.add("pelvis", _rb(0.032, 0.02, 0.135, 0.008), t=(p.torso_d * 0.5, -0.33, 0.0), col=teal, mat=GLOW)
    m.add("pelvis", _rb(0.03, 0.3, 0.13, 0.012), t=(-p.torso_d * 0.5, -0.15, 0.0), col=purple_dark)
    for side in ("l", "r"):
        zs = -1 if side == "l" else 1
        m.add("upperarm_" + side, _sph(0.072), t=(0, -0.02, 0), col=purple)
        _muscle_arm(m, side, p, skin, mass=0.9, upper_skin=False, forearm_skin=False, upper_col=purple,
                    fore_col=black)
        # segmented metal bracers with blade fins
        m.add("forearm_" + side, meshes.cylinder(0.05, 0.043, 0.17, 16), t=(0, -0.07, 0), col=metal,
              mat=DARK_METAL)
        for k in range(3):
            _ring(m, "forearm_" + side, -0.08 - k * 0.055, 0.052 - k * 0.002, 0.012, silver, STEEL)
        m.add("forearm_" + side, meshes.wedge(0.12, 0.05, 0.012), t=(-0.03, -0.14, 0), r=(0, 0, 100),
              col=silver, mat=STEEL)
        _fist(m, side, p, black, LEATHER, size=0.95, knuckle_col=metal)
        _leg(m, side, p, grey, CLOTH, k=0.92, baggy=1.12)
        # shin guards + knee pads
        m.add("shin_" + side, _rb(0.05, 0.24, 0.085, 0.02), t=(0.05, -0.2, 0), col=metal, mat=DARK_METAL)
        m.add("shin_" + side, _sph(0.058), t=(0.04, -0.015, 0), s=(0.9, 1.1, 1.0), col=purple_dark, mat=LEATHER)
        for j in range(3):
            _ring(m, "shin_" + side, -p.shin + 0.05 + j * 0.03, 0.046, 0.022, black, CLOTH)
        _boot(m, side, p, black, sole=(14, 12, 18), length=0.23, width=0.09, height=0.075, split_toe=True)
    # crescent shoulder plates with a silver moon crest
    for side, zs in (("l", -1), ("r", 1)):
        m.add("upperarm_" + side, _sph(0.082), t=(0, 0.0, zs * 0.01), s=(1.05, 0.6, 1.0), col=metal,
              mat=DARK_METAL)
        _ring(m, "upperarm_" + side, -0.03, 0.078, 0.01, teal, GLOW, sx=1.05)
    _neck(m, p, black, 0.05, mat=CLOTH)
    _face(m, p, (190, 150, 120), eyes=False, mouth=False, nose=False)
    r = p.head_r
    # mask over lower face with seam lines
    m.add("head", _sph(r * 0.86), t=(r * 0.3, r * 0.62, 0), s=(0.98, 0.74, 1.02), col=black)
    m.add("head", _rb(r * 0.06, r * 0.5, r * 0.04, r * 0.02), t=(r * 1.08, r * 0.62, 0), col=grey)
    # glowing teal eyes in a dark eye band
    m.add("head", _rb(r * 0.25, r * 0.28, r * 1.35, r * 0.1), t=(r * 0.8, r * 1.02, 0), col=(10, 8, 14),
          mat=DARK_METAL)
    for zs in (-1, 1):
        m.add("head", _rb(r * 0.12, r * 0.08, r * 0.34, r * 0.035),
              t=(r * 0.94, r * 1.03, zs * r * 0.32), r=(zs * -14, 0, 0), col=teal, mat=GLOW)
    # hood: shell behind the face, pointed peak, drapes onto the shoulders
    m.add("head", meshes.sphere(r * 1.25, 20, 14), t=(-r * 0.38, r * 1.12, 0), s=(1.0, 1.06, 1.0), col=purple)
    m.add("head", _sph(r * 1.0), t=(r * 0.18, r * 1.42, 0), s=(1.0, 0.55, 1.12), col=purple)
    m.add("head", meshes.lathe_smooth(((0.0, 0.0), (0.06, -0.03), (0.09, -0.10), (0.0, -0.16)), 12),
          t=(-r * 1.3, r * 1.75, 0), r=(0, 0, 75), col=purple)
    for zs in (-1, 1):
        m.add("head", _sph(r * 0.8), t=(-r * 0.15, r * 0.72, zs * r * 0.72), s=(1.15, 1.25, 0.45),
              r=(zs * 8, 0, 8), col=purple_dark)
    # scarf wrap around neck + long trailing scarf
    m.add("neck", meshes.torus(0.075, 0.036, 18, 8), t=(0.0, 0.03, 0), col=purple_dark)
    m.add_chain(ChainSpec("neck", (-0.06, 0.04, -0.02), 9, 0.10, 0.11, 0.02, (60, 30, 96), (26, 18, 40),
                          rest_dir=(-1.0, -0.35, -0.1), stiffness=0.22, gravity=6.0))
    return m


# ---------------------------------------------------------------------------
# STEEL — bulky armoured guardian: plate armour, blue visor, forearm shields
# ---------------------------------------------------------------------------

def build_steel() -> FighterModel:
    p = Proportions(pelvis_h=1.02, spine_len=0.22, chest_len=0.30, neck_len=0.07, head_r=0.118,
                    shoulder_half=0.26, upper_arm=0.30, forearm=0.28, thigh=0.47, shin=0.46, arm_r=0.065,
                    leg_r=0.085, torso_w=0.46, torso_d=0.30, fist_r=0.064)
    m = FighterModel("Steel", p, accent=srgb((80, 170, 255)), trail=srgb((120, 190, 255)),
                     spark=srgb((150, 210, 255)))
    plate = (184, 190, 202)
    plate_dark = (104, 110, 124)
    trim = (214, 170, 80)
    navy = (32, 42, 90)
    navy_dark = (20, 26, 58)
    mail = (70, 74, 84)
    blue = (90, 180, 255)
    _torso(m, p, plate, plate_dark, plate_dark, chest_scale=(1.0, 1.0, 1.0), mat=STEEL)
    # bevelled breastplate with a central ridge, gold trim and a glowing core
    m.add("chest", _rb(p.torso_d * 0.55, p.chest_len * 0.8, p.torso_w * 0.8, 0.07),
          t=(p.torso_d * 0.22, p.chest_len * 0.52, 0), col=plate, mat=STEEL)
    m.add("chest", _rb(p.torso_d * 0.5, p.chest_len * 0.06, p.torso_w * 0.82, 0.012),
          t=(p.torso_d * 0.24, p.chest_len * 0.12, 0), col=trim, mat=GOLD)
    for zs in (-1, 1):
        m.add("chest", _rb(0.02, p.chest_len * 0.62, 0.016, 0.006),
              t=(p.torso_d * 0.495, p.chest_len * 0.55, zs * p.torso_w * 0.33), r=(zs * 6, 0, 0), col=trim, mat=GOLD)
    m.add("chest", meshes.torus(0.05, 0.012, 16, 5), t=(p.torso_d * 0.5, p.chest_len * 0.58, 0), r=(0, 0, 90),
          col=trim, mat=GOLD)
    m.add("chest", _sph(0.04), t=(p.torso_d * 0.49, p.chest_len * 0.58, 0), s=(0.45, 1, 1), col=blue, mat=GLOW)
    # backplate
    m.add("chest", _rb(p.torso_d * 0.3, p.chest_len * 0.7, p.torso_w * 0.7, 0.05),
          t=(-p.torso_d * 0.28, p.chest_len * 0.52, 0), col=plate_dark, mat=STEEL)
    # segmented abdomen plates
    for k in range(3):
        _ring(m, "spine", p.spine_len - 0.02 - k * 0.055, 0.2 - k * 0.006, 0.05, plate_dark, STEEL,
              sx=p.torso_d / 0.42, sz=p.torso_w / 0.45)
    # navy sash + tabard with gold hem
    _ring(m, "spine", 0.08, 0.25, 0.09, navy, CLOTH, sx=p.torso_d / 0.48)
    m.add("pelvis", _rb(0.04, 0.48, 0.2, 0.015), t=(p.torso_d * 0.48, -0.23, 0.0), col=navy)
    m.add("pelvis", _rb(0.044, 0.03, 0.205, 0.01), t=(p.torso_d * 0.49, -0.46, 0.0), col=trim, mat=GOLD)
    m.add("pelvis", _rb(0.04, 0.44, 0.22, 0.015), t=(-p.torso_d * 0.48, -0.21, 0.0), col=navy_dark)
    # faulds (hip plates) with trim
    m.add("pelvis", meshes.cylinder(0.25, 0.285, 0.12, 22), t=(0, 0.0, 0), s=(0.8, 1, 1.0), col=plate_dark,
          mat=STEEL)
    _ring(m, "pelvis", -0.115, 0.285, 0.016, trim, GOLD, sx=0.8)
    for side in ("l", "r"):
        zs = -1 if side == "l" else 1
        sh = "shoulder_" + side
        # massive layered pauldrons with gold edging and a blue gem
        m.add(sh, _sph(0.135), t=(0, 0.02, zs * 0.17), s=(1.15, 0.85, 1.0), col=plate, mat=STEEL)
        m.add(sh, _sph(0.125), t=(0, -0.05, zs * 0.2), s=(1.1, 0.6, 0.95), col=plate_dark, mat=STEEL)
        m.add(sh, meshes.torus(0.12, 0.012, 18, 4), t=(0, -0.07, zs * 0.2), s=(1.1, 1.0, 0.95), col=trim, mat=GOLD)
        m.add(sh, _sph(0.022), t=(0.0, 0.12, zs * 0.18), col=blue, mat=GLOW)
        m.add(sh, meshes.wedge(0.12, 0.08, 0.03), t=(-0.02, 0.1, zs * 0.17), col=plate, mat=STEEL)
        # chainmail upper arm with a plate rerebrace
        _mlimb(m, "upperarm_" + side, p.upper_arm, ((0.0, 0.072), (0.5, 0.068), (1.0, 0.06)), mail, DARK_METAL)
        m.add("upperarm_" + side, meshes.cylinder(0.078, 0.07, 0.13, 18), t=(0, -0.12, 0), col=plate, mat=STEEL)
        _ring(m, "upperarm_" + side, -0.125, 0.079, 0.012, trim, GOLD)
        # elbow cop with a fan
        m.add("forearm_" + side, _sph(0.068), t=(0, 0.0, 0), col=plate_dark, mat=STEEL)
        m.add("forearm_" + side, meshes.wedge(0.08, 0.06, 0.02), t=(-0.05, 0.0, zs * 0.03), r=(0, 0, 90),
              col=plate, mat=STEEL)
        # gauntlet
        _mlimb(m, "forearm_" + side, p.forearm - 0.02, ((0.0, 0.07), (0.3, 0.074), (1.0, 0.064)), plate, STEEL,
               y0=-0.02)
        _ring(m, "forearm_" + side, -p.forearm + 0.04, 0.072, 0.018, trim, GOLD)
        _fist(m, side, p, plate_dark, STEEL, size=1.1, knuckle_col=plate)
        # forearm shield (kite shape) on the outer side: layered plates, gold rim, glowing strip
        m.add("forearm_" + side, _rb(0.3, 0.4, 0.035, 0.016), t=(0.0, -0.17, zs * 0.085), col=(166, 174, 188),
              mat=STEEL)
        m.add("forearm_" + side, _rb(0.312, 0.412, 0.02, 0.01), t=(0.0, -0.17, zs * 0.08), col=trim, mat=GOLD)
        m.add("forearm_" + side, _rb(0.25, 0.34, 0.02, 0.01), t=(0.0, -0.17, zs * 0.105), col=(118, 126, 144),
              mat=STEEL)
        m.add("forearm_" + side, _rb(0.02, 0.3, 0.012, 0.005), t=(0.0, -0.17, zs * 0.118), col=blue, mat=GLOW)
        m.add("forearm_" + side, _rb(0.2, 0.02, 0.012, 0.005), t=(0.0, -0.08, zs * 0.118), col=blue, mat=GLOW)
        # legs: navy cloth + plate cuisses, poleyns with fins, greaves, sabatons
        _leg(m, side, p, navy, CLOTH, k=1.18)
        m.add("thigh_" + side, meshes.cylinder(0.108, 0.092, 0.28, 18), t=(0.012, -0.06, 0), col=plate,
              mat=STEEL)
        _ring(m, "thigh_" + side, -0.335, 0.093, 0.014, trim, GOLD)
        m.add("shin_" + side, _sph(0.078), t=(0.035, 0.0, 0), col=plate_dark, mat=STEEL)
        m.add("shin_" + side, meshes.wedge(0.1, 0.07, 0.02), t=(0.03, 0.0, zs * 0.05), r=(zs * 90, 0, 0),
              col=plate, mat=STEEL)
        _mlimb(m, "shin_" + side, p.shin, ((0.0, 0.086), (0.3, 0.09), (1.0, 0.072)), plate, STEEL)
        m.add("shin_" + side, _rb(0.03, 0.3, 0.05, 0.012), t=(0.085, -0.22, 0), col=plate_dark, mat=STEEL)
        _boot(m, side, p, plate_dark, sole=(40, 40, 48), mat=STEEL, length=0.29, width=0.13, height=0.1,
              toe_col=plate)
    _neck(m, p, mail, 0.07, mat=DARK_METAL)
    r = p.head_r
    # great helm: barrel shell with a domed top, raised faceplate, cheek studs, gold horns
    m.add("head", meshes.lathe_smooth(((0.0, r * 2.14), (r * 0.55, r * 2.07), (r * 0.88, r * 1.86),
                                       (r * 1.0, r * 1.56), (r * 1.02, r * 0.9), (r * 0.98, r * 0.5),
                                       (r * 0.9, r * 0.3), (0.0, r * 0.26)), 22),
          t=(-r * 0.08, 0.0, 0), s=(1.05, 1.0, 0.94), col=plate, mat=STEEL)
    m.add("head", _rb(r * 0.5, r * 1.25, r * 1.5, r * 0.2), t=(r * 0.72, r * 0.9, 0), col=plate, mat=STEEL)
    m.add("head", _rb(r * 0.12, r * 0.62, r * 0.14, r * 0.05), t=(r * 0.98, r * 0.66, 0), col=plate_dark,
          mat=STEEL)
    _ring(m, "head", r * 0.36, r * 0.98, r * 0.1, trim, GOLD, sx=1.05, sz=0.94, x=-r * 0.06)
    for zs in (-1, 1):
        m.add("head", meshes.wedge(r * 0.6, r * 0.9, r * 0.12), t=(-r * 0.15, r * 1.75, zs * r * 0.75),
              r=(zs * -35, 0, -30), col=trim, mat=GOLD)
        for k in range(3):
            m.add("head", _sph(r * 0.035), t=(r * 0.96, r * 0.5 + k * r * 0.2, zs * r * 0.6), col=plate_dark,
                  mat=STEEL)
    # crest ridge with gold inlay
    m.add("head", _rb(r * 2.0, r * 0.24, r * 0.2, r * 0.08), t=(-r * 0.1, r * 2.2, 0), r=(0, 0, -6),
          col=(214, 218, 230), mat=STEEL)
    m.add("head", _rb(r * 1.8, r * 0.05, r * 0.22, r * 0.02), t=(-r * 0.1, r * 2.31, 0), r=(0, 0, -6),
          col=trim, mat=GOLD)
    # glowing visor slit + breathing slots
    m.add("head", _rb(r * 0.1, r * 0.16, r * 1.4, r * 0.05), t=(r * 0.95, r * 1.12, 0), col=(10, 14, 22),
          mat=DARK_METAL)
    m.add("head", _rb(r * 0.06, r * 0.08, r * 1.3, r * 0.03), t=(r * 0.99, r * 1.12, 0), col=blue, mat=GLOW)
    for zs in (-1, 1):
        for k in range(3):
            m.add("head", _rb(r * 0.06, r * 0.05, r * 0.22, r * 0.02),
                  t=(r * 0.97, r * 0.55 + k * r * 0.11, zs * r * 0.3), col=(20, 24, 32), mat=DARK_METAL)
    # gorget
    m.add("neck", meshes.cylinder(0.11, 0.135, 0.09, 18), t=(0, 0.05, 0), col=plate_dark, mat=STEEL)
    _ring(m, "neck", -0.035, 0.135, 0.014, trim, GOLD)
    return m


BUILDERS = {
    "Golden": build_golden,
    "Crimson": build_crimson,
    "Shadow": build_shadow,
    "Steel": build_steel,
}


@lru_cache(maxsize=None)
def get_model(name: str) -> FighterModel:
    return BUILDERS.get(name, build_golden)()


@lru_cache(maxsize=None)
def get_vertex_data(name: str) -> bytes:
    return get_model(name).bake().tobytes()
