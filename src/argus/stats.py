"""Pure-Python statistics (no scipy): every formula fits on a whiteboard.

* regularised incomplete beta I_x(a, b) via the Lentz continued fraction
  (Numerical Recipes ``betacf``), with the symmetry switch at
  x < (a+1)/(a+b+2) and a log-gamma prefactor
* Beta quantile by bisection (90 halvings: error < 2^-90)
* Clopper-Pearson exact interval, one-sided exact upper bound
* exact binomial upper tail  P(X >= k | n, p) = I_p(k, n-k+1)
* Benjamini-Hochberg step-up FDR control
* Bernoulli log-likelihood-ratio CUSUM (Page 1954); Lorden: ARL0 >= e^h
* deterministic hash-ordered sampling
"""
from __future__ import annotations

import hashlib
import math
from typing import Iterable, Optional, Sequence

_EPS = 3e-16
_FPMIN = 1e-300


def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    if abs(d) < _FPMIN:
        d = _FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, 1000):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = _FPMIN if abs(d) < _FPMIN else d
        c = 1.0 + aa / c
        c = _FPMIN if abs(c) < _FPMIN else c
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = _FPMIN if abs(d) < _FPMIN else d
        c = 1.0 + aa / c
        c = _FPMIN if abs(c) < _FPMIN else c
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < _EPS:
            return h
    raise ArithmeticError(f"betacf did not converge for a={a}, b={b}, x={x}")


def betainc(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta function I_x(a, b), a, b > 0."""
    if a <= 0 or b <= 0:
        raise ValueError("a and b must be positive")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    ln_bt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    bt = math.exp(ln_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def beta_ppf(q: float, a: float, b: float, steps: int = 90) -> float:
    """Quantile of Beta(a, b) by bisection on the monotone CDF."""
    if not 0.0 <= q <= 1.0:
        raise ValueError("q must be in [0, 1]")
    lo, hi = 0.0, 1.0
    for _ in range(steps):
        mid = 0.5 * (lo + hi)
        if betainc(a, b, mid) < q:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact two-sided (1-alpha) interval for a binomial proportion.

    Guarantee: for every true p, P(interval contains p) >= 1 - alpha. It says
    nothing about any single realised interval, and it assumes independent
    trials with a common p."""
    if n <= 0:
        return 0.0, 1.0
    if not 0 <= k <= n:
        raise ValueError("need 0 <= k <= n")
    lo = 0.0 if k == 0 else beta_ppf(alpha / 2, k, n - k + 1)
    hi = 1.0 if k == n else beta_ppf(1 - alpha / 2, k + 1, n - k)
    return lo, hi


def upper_bound(k: int, n: int, alpha: float = 0.05) -> float:
    """Exact one-sided (1-alpha) upper confidence bound. k=0 gives ~3/n."""
    if n <= 0:
        return 1.0
    if k >= n:
        return 1.0
    return beta_ppf(1 - alpha, k + 1, n - k)


def binom_sf(k: int, n: int, p: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p)."""
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    if p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0
    return betainc(k, n - k + 1, p)


def _log_comb(n: int, k: int) -> float:
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def fisher_greater(k1: int, n1: int, k0: int, n0: int) -> float:
    """One-sided Fisher exact test: P(X >= k1) where, conditional on the total
    number of violations K = k0 + k1, X ~ Hypergeometric(N = n0 + n1, K, n1).
    Tests H1: rate in group 1 > rate in group 0, accounting for sampling noise
    in BOTH groups (a test against a fixed baseline rate does not)."""
    if not (0 <= k1 <= n1 and 0 <= k0 <= n0):
        raise ValueError("counts out of range")
    N, K = n0 + n1, k0 + k1
    lo, hi = max(0, K - n0), min(K, n1)
    if k1 <= lo:
        return 1.0
    denom = _log_comb(N, n1)
    terms = [_log_comb(K, x) + _log_comb(N - K, n1 - x) - denom for x in range(k1, hi + 1)]
    m = max(terms)
    return min(1.0, math.exp(m) * sum(math.exp(t - m) for t in terms))


def benjamini_hochberg(pvalues: Sequence[float], q: float = 0.05) -> tuple[list[bool], list[float]]:
    """Step-up BH. Returns (rejected flags, BH-adjusted p-values), input order."""
    m = len(pvalues)
    if m == 0:
        return [], []
    order = sorted(range(m), key=lambda i: pvalues[i])
    k_max = 0
    for rank, i in enumerate(order, 1):
        if pvalues[i] <= q * rank / m:
            k_max = rank
    rejected = [False] * m
    for rank, i in enumerate(order, 1):
        if rank <= k_max:
            rejected[i] = True
    adjusted = [0.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, pvalues[i] * m / rank)
        adjusted[i] = min(1.0, running)
    return rejected, adjusted


def cusum_shift(p0: float) -> float:
    return min(0.5, max(2 * p0, p0 + 0.04))


def cusum_bernoulli(xs: Iterable[int], p0: float, p1: float, h: float) -> tuple[list[float], Optional[int]]:
    """Upper CUSUM of the log-likelihood ratio for p0 -> p1 (p1 > p0).
    Returns (statistic path, index of first alarm or None)."""
    if not 0 < p0 < p1 < 1:
        raise ValueError("need 0 < p0 < p1 < 1")
    up = math.log(p1 / p0)
    down = math.log((1 - p1) / (1 - p0))
    s, path, alarm = 0.0, [], None
    for i, x in enumerate(xs):
        s = max(0.0, s + (up if x else down))
        path.append(s)
        if alarm is None and s >= h:
            alarm = i
    return path, alarm


def smoothed_rate(k: int, n: int) -> float:
    """Laplace-smoothed baseline (k+1)/(n+2): never exactly 0 or 1."""
    return (k + 1) / (n + 2)


def hash_rank(seed: str, item: str) -> str:
    return hashlib.sha256(f"{seed}:{item}".encode()).hexdigest()


def hash_order(items: Iterable[str], seed: str) -> list[str]:
    """Deterministic pseudo-random order: same seed and ids, same order, anywhere."""
    return sorted(items, key=lambda x: (hash_rank(seed, x), x))


def simple_random_sample(items: Iterable[str], k: int, seed: str) -> list[str]:
    return hash_order(items, seed)[: max(0, k)]


def largest_remainder(total: int, weights: dict) -> dict:
    """Apportion an integer total proportionally to weights (Hamilton's method)."""
    s = sum(weights.values())
    if s <= 0 or total <= 0:
        return {k: 0 for k in weights}
    quotas = {k: total * w / s for k, w in weights.items()}
    alloc = {k: int(math.floor(q)) for k, q in quotas.items()}
    rest = total - sum(alloc.values())
    for k in sorted(weights, key=lambda k: (-(quotas[k] - alloc[k]), str(k)))[:rest]:
        alloc[k] += 1
    return alloc
