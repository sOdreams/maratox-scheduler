"""Operaciones sobre listas de intervalos enteros.

Dos convenciones, para no mezclarlas:

* **Franjas** (ventanas de reloj): semiabiertas ``[lo, hi)`` en minutos.
* **Conjuntos de inicio**: cerrados ``[lo, hi]``; son los valores enteros
  permitidos para el minuto de inicio de una prueba.
"""
from __future__ import annotations

from collections.abc import Iterable

Span = tuple[int, int]


def merge_windows(windows: Iterable[Span]) -> list[Span]:
    """Une franjas semiabiertas que se solapan o se tocan."""
    out: list[Span] = []
    for lo, hi in sorted(w for w in windows if w[1] > w[0]):
        if out and lo <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def subtract_windows(windows: Iterable[Span], cuts: Iterable[Span]) -> list[Span]:
    """Quita de ``windows`` los tramos ``cuts`` (ambas semiabiertas)."""
    result = list(windows)
    for clo, chi in cuts:
        nxt: list[Span] = []
        for lo, hi in result:
            if chi <= lo or clo >= hi:
                nxt.append((lo, hi))
                continue
            if lo < clo:
                nxt.append((lo, clo))
            if chi < hi:
                nxt.append((chi, hi))
        result = nxt
    return merge_windows(result)


def merge_closed(spans: Iterable[Span]) -> list[Span]:
    """Une intervalos cerrados que se solapan o son contiguos."""
    out: list[Span] = []
    for lo, hi in sorted(s for s in spans if s[0] <= s[1]):
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def intersect_closed(a: list[Span], b: list[Span]) -> list[Span]:
    """Intersección de dos listas ordenadas de intervalos cerrados."""
    i = j = 0
    out: list[Span] = []
    while i < len(a) and j < len(b):
        lo = max(a[i][0], b[j][0])
        hi = min(a[i][1], b[j][1])
        if lo <= hi:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def starts_within(windows: Iterable[Span], pre: int, post: int) -> list[Span]:
    """Inicios ``s`` tales que ``[s - pre, s + post)`` cabe entero en alguna franja."""
    return merge_closed((lo + pre, hi - post) for lo, hi in windows)


def align_closed(spans: Iterable[Span], step: int) -> list[Span]:
    """Recorta cada intervalo cerrado a múltiplos de ``step``."""
    out: list[Span] = []
    for lo, hi in spans:
        lo2 = -(-lo // step) * step
        hi2 = (hi // step) * step
        if lo2 <= hi2:
            out.append((lo2, hi2))
    return out


def contained(lo: int, hi: int, windows: Iterable[Span]) -> bool:
    """¿El tramo ``[lo, hi)`` cabe entero en alguna franja?"""
    return any(a <= lo and hi <= b for a, b in windows)
