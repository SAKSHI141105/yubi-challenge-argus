"""Statistics: closed forms, identities, coverage simulation, BH, Fisher,
CUSUM, deterministic sampling. Reference values are from closed-form
formulas or brute-force sums, not from the implementation under test."""
import math
import random

import pytest

from argus import stats


@pytest.mark.parametrize("a,b,x", [(1, 1, 0.3), (2.5, 4, 0.2), (10, 3, 0.9), (0.5, 0.5, 0.01), (50, 70, 0.41), (1, 200, 0.004)])
def test_betainc_symmetry(a, b, x):
    assert stats.betainc(a, b, x) + stats.betainc(b, a, 1 - x) == pytest.approx(1.0, abs=1e-12)


def test_betainc_closed_forms():
    assert stats.betainc(1, 1, 0.37) == pytest.approx(0.37, abs=1e-14)            # uniform CDF
    assert stats.betainc(2, 1, 0.6) == pytest.approx(0.36, abs=1e-14)             # x^a for b=1
    assert stats.betainc(1, 3, 0.2) == pytest.approx(1 - 0.8 ** 3, abs=1e-14)     # 1-(1-x)^b for a=1
    assert stats.betainc(3, 3, 0.5) == pytest.approx(0.5, abs=1e-14)              # symmetric at 1/2


@pytest.mark.parametrize("n,p", [(10, 0.3), (40, 0.05), (25, 0.9), (200, 0.01)])
def test_binomial_tail_identity_against_direct_sum(n, p):
    for k in range(n + 1):
        direct = sum(math.comb(n, j) * p ** j * (1 - p) ** (n - j) for j in range(k, n + 1))
        assert stats.binom_sf(k, n, p) == pytest.approx(direct, rel=1e-9, abs=1e-15)


@pytest.mark.parametrize("n", [1, 5, 20, 100, 1000])
def test_cp_zero_successes_closed_form(n):
    lo, hi = stats.clopper_pearson(0, n, 0.05)
    assert lo == 0.0
    assert hi == pytest.approx(1 - 0.025 ** (1 / n), abs=1e-10)
    lo, hi = stats.clopper_pearson(n, n, 0.05)
    assert hi == 1.0 and lo == pytest.approx(0.025 ** (1 / n), abs=1e-10)


def test_cp_known_value_5_of_20():
    lo, hi = stats.clopper_pearson(5, 20, 0.05)
    assert lo == pytest.approx(0.0866, abs=1e-4) and hi == pytest.approx(0.4910, abs=1e-4)


def test_one_sided_upper_bound_rule_of_three():
    for n in (100, 1000, 10000):
        ub = stats.upper_bound(0, n, 0.05)
        assert ub == pytest.approx(1 - 0.05 ** (1 / n), rel=1e-9)
        assert ub == pytest.approx(3 / n, rel=0.02)


@pytest.mark.slow
@pytest.mark.parametrize("n,p", [(20, 0.05), (50, 0.3), (100, 0.01), (200, 0.5), (30, 0.9)])
def test_cp_coverage_monte_carlo(n, p):
    """At least 94% of 1500 simulated 95% intervals contain the true p."""
    rng = random.Random(12345 + n)
    intervals = [stats.clopper_pearson(k, n) for k in range(n + 1)]
    hits = 0
    for _ in range(1500):
        k = sum(rng.random() < p for _ in range(n))
        lo, hi = intervals[k]
        hits += lo <= p <= hi
    assert hits / 1500 >= 0.94


def test_bh_known_example():
    # Benjamini & Hochberg style example: sorted p, q=0.05, m=10 -> thresholds 0.005*i
    p = [0.001, 0.008, 0.039, 0.041, 0.042, 0.06, 0.074, 0.205, 0.212, 0.216]
    rej, adj = stats.benjamini_hochberg(p, 0.05)
    assert rej == [True, True] + [False] * 8
    assert adj[0] == pytest.approx(0.01) and adj[1] == pytest.approx(0.04)
    rej2, _ = stats.benjamini_hochberg(list(reversed(p)), 0.05)
    assert rej2 == list(reversed(rej))  # order independent


def test_bh_step_up_rejects_below_largest_passing_rank():
    rej, _ = stats.benjamini_hochberg([0.02, 0.03, 0.04, 0.045], 0.05)
    assert all(rej)  # 0.045 <= 0.05*4/4, so every smaller one is rejected too


def test_fisher_matches_brute_force_hypergeometric():
    def brute(k1, n1, k0, n0):
        N, K = n0 + n1, k0 + k1
        tot = math.comb(N, n1)
        return sum(math.comb(K, x) * math.comb(N - K, n1 - x) for x in range(k1, min(K, n1) + 1)) / tot
    for k1, n1, k0, n0 in [(5, 20, 1, 20), (0, 10, 3, 12), (7, 7, 0, 9), (12, 300, 4, 280), (3, 15, 3, 15)]:
        assert stats.fisher_greater(k1, n1, k0, n0) == pytest.approx(brute(k1, n1, k0, n0), rel=1e-9)


def test_fixed_baseline_binomial_is_anticonservative_vs_fisher():
    """Documents mistake #5: same data, the fixed-baseline test is far more extreme."""
    k, n, k0, n0 = 253, 2279, 201, 2156
    assert stats.binom_sf(k, n, stats.smoothed_rate(k0, n0)) < 0.01 < stats.fisher_greater(k, n, k0, n0)


def test_cusum_detects_shift_and_stays_quiet_in_control():
    rng = random.Random(3)
    p0, p1 = 0.02, stats.cusum_shift(0.02)
    h = math.log(10_000)
    quiet = [int(rng.random() < p0) for _ in range(3000)]
    _, alarm = stats.cusum_bernoulli(quiet, p0, p1, h)
    assert alarm is None
    shifted = quiet[:1000] + [int(rng.random() < 0.08) for _ in range(2000)]
    _, alarm = stats.cusum_bernoulli(shifted, p0, p1, h)
    assert alarm is not None and 1000 <= alarm < 1600


def test_cusum_rejects_bad_parameters():
    with pytest.raises(ValueError):
        stats.cusum_bernoulli([0, 1], 0.3, 0.2, 5)


def test_cusum_shift_formula():
    assert stats.cusum_shift(0.01) == pytest.approx(0.05)
    assert stats.cusum_shift(0.1) == pytest.approx(0.2)
    assert stats.cusum_shift(0.4) == 0.5


def test_hash_order_is_deterministic_and_seed_dependent():
    ids = [f"call-{i}" for i in range(500)]
    a = stats.hash_order(ids, "s1")
    assert a == stats.hash_order(list(reversed(ids)), "s1")
    assert a != stats.hash_order(ids, "s2")
    assert sorted(a) == sorted(ids)
    assert stats.simple_random_sample(ids, 10, "s1") == a[:10]


def test_largest_remainder_apportionment():
    alloc = stats.largest_remainder(10, {"a": 1, "b": 1, "c": 1})
    assert sum(alloc.values()) == 10 and sorted(alloc.values()) == [3, 3, 4]
    assert stats.largest_remainder(7, {"x": 0, "y": 5}) == {"x": 0, "y": 7}
