"""Keeps posed hands out of the body, whatever the body's shape.

A library pose turns the joints by the same angles on every body, so a hand that clears an average hip
sinks into a wider one. For every pose each hand that sinks in is moved out: the upper arm is swung from
the shoulder, and the wrist turned back by as much so that the palm keeps its tilt. A hand the pose
means to rest on the body (``hand_rests`` of the pose pair) is also brought in until it lies on the skin.

The swing is sideways only. A hand it cannot free (one held in front of the chest, say) is left as posed.

The thumb reaches round to the back of the waist. It is left out of that swing (it would hold the whole
palm off the body) and is opened on its own when it still sinks in.
"""

from __future__ import annotations

import re
from typing import Any, Callable

import numpy as np
import numpy.linalg as la

_ARM = r"(clavicle|shoulder|upperarm|lowerarm|wrist|metacarpal|finger)"
_HAND = r"(wrist|metacarpal|finger)"
_THUMB = r"finger1-"
_SWING_DEG = (-12.0, 30.0)
_THUMB_DEG = (0.0, 45.0)
_NEAR_M = 0.08
_CLEARANCE_M = 0.005
"""How far above the skin a moved hand ends up: room for the cloth under it."""
_SUNK_M = 0.005
"""A hand meant to be free is left alone until it is this deep: skin touching skin is not a fault."""


class HandContact:
    def __init__(self, shell: dict[str, Any], side: str) -> None:
        """``side``: ``L`` or ``R``."""
        self._joints = shell["joints"]
        names = [joint["name"] for joint in self._joints]
        self._upper = names.index(f"upperarm01.{side}")
        self._wrist = names.index(f"wrist.{side}")
        self._side = side
        self._rest = np.c_[np.asarray(shell["coords_m"], dtype=np.float64), np.ones(len(shell["coords_m"]))]
        self._ji = np.asarray(shell["joint_indices"], dtype=np.int64)
        self._w = np.asarray(shell["joint_weights"], dtype=np.float64)
        self._tris = np.asarray(shell["compact_tris"], dtype=np.int64)
        self._inv_bind = np.asarray([joint["inverse_bind"] for joint in self._joints], dtype=np.float64)
        self._arm = self._share(names, _ARM) > 0.3
        thumb = self._share(names, _THUMB, self._side) > 0.5
        self._hand = np.where((self._share(names, _HAND, self._side) > 0.5) & ~thumb)[0]
        self._thumb = np.where(thumb)[0]
        self._thumb_base = next(
            (i for i, name in enumerate(names) if re.match(_THUMB, name) and name.endswith("." + self._side)), None
        )

    def _share(self, names: list[str], pattern: str, side: str | None = None) -> np.ndarray:
        wanted = np.array(
            [bool(re.match(pattern, n, re.I)) and (side is None or n.endswith("." + side)) for n in names]
        )
        return (self._w * wanted[self._ji]).sum(axis=1)

    def _below(self, joint: int) -> list[int]:
        """The joint and everything hanging from it."""
        found = {self._joints[joint]["name"]}
        for item in self._joints:  # parents come before their children
            if item["parent"] in found:
                found.add(item["name"])
        return [i for i, item in enumerate(self._joints) if item["name"] in found]

    def _skin(self, world: np.ndarray, verts: np.ndarray) -> np.ndarray:
        skin = world @ self._inv_bind
        out = np.zeros((len(verts), 4))
        for k in range(self._ji.shape[1]):
            out += self._w[verts, k, None] * np.einsum("nij,nj->ni", skin[self._ji[verts, k]], self._rest[verts])
        return out[:, :3]

    def _turned(self, world: np.ndarray, joint: int, radians: float) -> np.ndarray:
        """``world`` with the joint's subtree turned about the forward (Z) axis through the joint."""
        turn = np.eye(4)
        c, s = np.cos(radians), np.sin(radians)
        turn[:2, :2] = [[c, -s], [s, c]]
        pivot = world[joint][:3, 3]
        turn[:3, 3] = pivot - turn[:3, :3] @ pivot
        out = world.copy()
        below = self._below(joint)
        out[below] = turn @ world[below]
        return out

    def _swung(self, world: np.ndarray, degrees: float) -> np.ndarray:
        # Which way is "out" depends on the side of the body the arm is on.
        sign = 1.0 if world[self._upper][0, 3] >= 0 else -1.0
        radians = sign * np.radians(degrees)
        return self._turned(self._turned(world, self._upper, radians), self._wrist, -radians)

    def _opened_thumb(self, world: np.ndarray, points: np.ndarray, normals: np.ndarray) -> np.ndarray:
        """``world`` with the thumb turned away from the skin just far enough."""
        if self._thumb_base is None or len(self._thumb) == 0:
            return world
        pivot = world[self._thumb_base][:3, 3]
        thumb = self._skin(world, self._thumb)
        tip = thumb[((thumb - pivot) ** 2).sum(axis=1).argmax()]
        outward = normals[((points - tip) ** 2).sum(axis=1).argmin()]
        axis = np.cross(tip - pivot, outward)
        length = np.linalg.norm(axis)
        if length < 1e-9:
            return world
        below = self._below(self._thumb_base)

        def opened(degrees: float) -> np.ndarray:
            x, y, z = axis / length
            cross = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
            radians = np.radians(degrees)
            turn = np.eye(4)
            turn[:3, :3] += np.sin(radians) * cross + (1 - np.cos(radians)) * cross @ cross
            turn[:3, 3] = pivot - turn[:3, :3] @ pivot
            out = world.copy()
            out[below] = turn @ world[below]
            return out

        degrees = self._least(
            _THUMB_DEG, lambda d: self._clearance_of(self._skin(opened(d), self._thumb), points, normals)
        )
        return world if degrees is None else opened(degrees)

    def _least(self, span: tuple[float, float], clearance: Callable[[float], float]) -> float | None:
        """The smallest angle of ``span`` that keeps the skin clear, or None when none does."""
        low, high = span
        if clearance(low) >= _CLEARANCE_M:
            return low
        if clearance(high) < _CLEARANCE_M:
            return None
        for _ in range(14):
            middle = (low + high) / 2.0
            if clearance(middle) >= _CLEARANCE_M:
                high = middle
            else:
                low = middle
        return high

    def _torso(self, posed: np.ndarray, hand: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Torso points near the hand, with outward normals."""
        normals = np.zeros_like(posed)
        a, b, c = (posed[self._tris[:, k]] for k in range(3))
        face = np.cross(b - a, c - a)
        for k in range(3):
            np.add.at(normals, self._tris[:, k], face)
        normals /= np.linalg.norm(normals, axis=1)[:, None] + 1e-12
        if np.einsum("ij,ij->i", a, face).sum() < 0:
            normals = -normals
        # The swing moves the hand by several cm, so look well around where it starts.
        low, high = hand.min(axis=0) - 3 * _NEAR_M, hand.max(axis=0) + 3 * _NEAR_M
        keep = ~self._arm & np.all((posed >= low) & (posed <= high), axis=1)
        return posed[keep], normals[keep]

    @staticmethod
    def _clearance_of(hand: np.ndarray, points: np.ndarray, normals: np.ndarray) -> float:
        """How far the lowest hand vertex is above the skin; negative inside the body."""
        lowest = np.inf
        for start in range(0, len(hand), 256):
            part = hand[start : start + 256]
            squared = ((part[:, None] - points[None]) ** 2).sum(axis=2)
            near = squared.argmin(axis=1)
            close = squared[np.arange(len(part)), near] < _NEAR_M**2
            if close.any():
                height = np.einsum("ij,ij->i", part - points[near], normals[near])
                lowest = min(lowest, float(height[close].min()))
        return lowest

    def fit(self, world_b: list[Any], posed_b: np.ndarray, rests: bool) -> tuple[list[Any], np.ndarray]:
        """Joint matrices and posed vertices with this hand on the skin (``rests``) or just out of the body."""
        if len(self._hand) == 0:
            return world_b, posed_b
        world = np.asarray(world_b, dtype=np.float64)
        posed = np.asarray(posed_b, dtype=np.float64)
        points, normals = self._torso(posed, self._skin(world, self._hand))
        if len(points) == 0:  # a hand held well clear of the body
            return world_b, posed_b

        def clearance(matrices: np.ndarray, verts: np.ndarray) -> float:
            return self._clearance_of(self._skin(matrices, verts), points, normals)

        fitted = world
        if rests or clearance(world, self._hand) < -_SUNK_M:
            degrees = self._least(
                _SWING_DEG if rests else (0.0, _SWING_DEG[1]),
                lambda d: clearance(self._swung(world, d), self._hand),
            )
            if degrees is not None:
                fitted = self._swung(world, degrees)
        if len(self._thumb) and (rests or clearance(fitted, self._thumb) < -_SUNK_M):
            fitted = self._opened_thumb(fitted, points, normals)
        if fitted is world:
            return world_b, posed_b
        everything = np.arange(len(posed))
        moved = posed + self._skin(fitted, everything) - self._skin(world, everything)
        return fitted.tolist(), moved


def parent_relative(joints: list[dict[str, Any]], world: list[Any]) -> list[Any]:
    """Local matrices of the same pose, from its world matrices."""
    by_name = {joint["name"]: i for i, joint in enumerate(joints)}
    matrices = np.asarray(world, dtype=np.float64)
    return [
        matrices[i].tolist()
        if joint["parent"] is None
        else (la.inv(matrices[by_name[joint["parent"]]]) @ matrices[i]).tolist()
        for i, joint in enumerate(joints)
    ]
