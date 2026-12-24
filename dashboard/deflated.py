"""Deflated Sharpe Ratio: how much of a backtest Sharpe survives the number of tries.

Try enough ideas and one of them clears a Sharpe of 1.0 by luck alone. The standard
correction is the Deflated Sharpe Ratio (DSR) of Bailey and Lopez de Prado, "The Deflated
Sharpe Ratio: Correcting for Selection Bias, Backtest Overfitting and Non-Normality",
Journal of Portfolio Management, 40 (5), 2014. The DSR is the Probabilistic Sharpe Ratio
(PSR) measured not against zero but against the Sharpe you would expect the best of N
independent random tries to reach by chance.

PSR(SR_benchmark) = Phi( (SR - SR_benchmark) * sqrt(T - 1)
                         / sqrt(1 - g3 * SR + (g4 - 1) / 4 * SR^2) )

where SR is the observed Sharpe, T the number of return observations, g3 the skewness and
g4 the (non-excess) kurtosis of those returns, and Phi the standard normal CDF. This is
PSR as given in Bailey and Lopez de Prado (2012), "The Sharpe Ratio Efficiency Frontier",
Journal of Risk 15 (2); the DSR paper above reuses it with a non-zero benchmark.

The benchmark Sharpe, the expected maximum of N trials, uses the Euler-Mascheroni
approximation to the expected maximum of N i.i.d. standard normals:

SR* = sqrt(V) * ( (1 - gamma) * Z^-1(1 - 1/N) + gamma * Z^-1(1 - 1/(N e)) )

where V is the variance of the Sharpe estimates across the N trials, gamma is the
Euler-Mascheroni constant, Z^-1 the inverse standard normal CDF and e Euler's number
(DSR paper, equation for E[max]).

FREQUENCY. Everything here is on a PER-BAR (per-observation) basis, to match the backtester:
``backtest._metrics`` computes its reported Sharpe as the per-bar mean/sd of the equity-curve
returns, then annualises it by multiplying by sqrt(bars_per_year). The PSR denominator term
``g3 * SR`` and ``SR^2`` are only meaningful for the un-annualised per-bar Sharpe, so the
DSR is always computed from the per-bar Sharpe and per-bar return moments, never the
annualised figure. ``per_bar_sharpe`` converts an annualised Sharpe back when only that and
the bars-per-year are on record.

Pure standard library: the repo core avoids numpy and scipy, so the normal CDF is built on
``math.erf`` and its inverse on Acklam's rational approximation.
"""
import math
from typing import Dict, List, Optional, Sequence

EULER_MASCHERONI = 0.5772156649015329


def norm_cdf(x: float) -> float:
    """Standard normal CDF, Phi(x)."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    """Inverse standard normal CDF (quantile), Z^-1(p), for 0 < p < 1.

    Peter Acklam's rational approximation, accurate to about 1.15e-9 in relative terms,
    then one Halley refinement step using ``norm_cdf`` to trim the tail error.
    """
    if not 0.0 < p < 1.0:
        raise ValueError("norm_ppf needs 0 < p < 1")
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        x = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    elif p <= phigh:
        q = p - 0.5
        r = q * q
        x = (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
            (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
    else:
        q = math.sqrt(-2 * math.log(1 - p))
        x = -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    e = norm_cdf(x) - p
    u = e * math.sqrt(2 * math.pi) * math.exp(x * x / 2.0)
    return x - u / (1 + x * u / 2.0)


def return_moments(returns: Sequence[float]) -> Dict[str, float]:
    """Per-bar mean, sample sd, skewness and non-excess kurtosis of a return series.

    Kurtosis is returned non-excess (3.0 for a normal), as the PSR denominator expects.
    """
    n = len(returns)
    if n < 2:
        raise ValueError("need at least two returns for moments")
    mean = sum(returns) / n
    var = sum((r - mean) ** 2 for r in returns) / (n - 1)
    sd = math.sqrt(var)
    if sd == 0:
        return {"mean": mean, "sd": 0.0, "skew": 0.0, "kurtosis": 3.0, "n": n}
    m2 = sum((r - mean) ** 2 for r in returns) / n
    m3 = sum((r - mean) ** 3 for r in returns) / n
    m4 = sum((r - mean) ** 4 for r in returns) / n
    skew = m3 / (m2 ** 1.5)
    kurtosis = m4 / (m2 ** 2)
    return {"mean": mean, "sd": sd, "skew": skew, "kurtosis": kurtosis, "n": n}


def per_bar_sharpe(annualised_sharpe: float, bars_per_year: float) -> float:
    """Undo the backtester's annualisation to recover the per-bar Sharpe."""
    return annualised_sharpe / math.sqrt(bars_per_year)


def expected_max_sharpe(n_trials: int, variance: float) -> float:
    """Expected maximum per-bar Sharpe across ``n_trials`` independent tries, given the
    variance of the Sharpe estimates across those tries.

    With a single trial there is no selection to correct for, so the benchmark is zero and
    the DSR collapses to the PSR against zero.
    """
    if n_trials <= 1:
        return 0.0
    if variance < 0:
        raise ValueError("variance must be non-negative")
    sd = math.sqrt(variance)
    a = norm_ppf(1.0 - 1.0 / n_trials)
    b = norm_ppf(1.0 - 1.0 / (n_trials * math.e))
    return sd * ((1.0 - EULER_MASCHERONI) * a + EULER_MASCHERONI * b)


def probabilistic_sharpe_ratio(sharpe: float, benchmark: float, n_obs: int,
                               skew: float, kurtosis: float) -> float:
    """PSR: probability the true per-bar Sharpe is above ``benchmark``.

    ``sharpe`` and ``benchmark`` are per-bar; ``kurtosis`` is non-excess (normal = 3).
    """
    if n_obs < 2:
        raise ValueError("PSR needs at least two observations")
    denom = 1.0 - skew * sharpe + (kurtosis - 1.0) / 4.0 * sharpe * sharpe
    if denom <= 0:
        # Extreme skew/kurtosis can push the estimated variance non-positive; nothing can
        # be claimed, so report no confidence rather than a complex number.
        return 0.0
    z = (sharpe - benchmark) * math.sqrt(n_obs - 1) / math.sqrt(denom)
    return norm_cdf(z)


def deflated_sharpe_ratio(sharpe: float, n_obs: int, skew: float, kurtosis: float,
                          n_trials: int, variance: float) -> float:
    """DSR: probability (0..1) the true per-bar Sharpe is above zero after ``n_trials``
    tries, i.e. that this is a real edge and not the luckiest of ``n_trials``."""
    benchmark = expected_max_sharpe(n_trials, variance)
    return probabilistic_sharpe_ratio(sharpe, benchmark, n_obs, skew, kurtosis)


# Documented fallback for the across-trials Sharpe variance when none can be read from the
# recorded backtests: the dispersion of per-bar Sharpe estimates you would see across tries
# of zero-edge strategies of the same length. Under the Gaussian null the estimated per-bar
# Sharpe has variance about 1/(T - 1), so that is the placeholder. It is deliberately modest,
# and the result names it, so a user who has the real spread of their tries can pass it in.
def fallback_variance(n_obs: int) -> float:
    return 1.0 / (n_obs - 1) if n_obs > 1 else 1.0


def from_returns(returns: Sequence[float], n_trials: int,
                 variance: Optional[float] = None) -> Dict[str, object]:
    """Compute the DSR and its parts straight from a per-bar return series.

    ``variance`` is the across-trials Sharpe variance; None uses ``fallback_variance``.
    Returns the probability, the inputs it used, and which variance source it drew on.
    """
    m = return_moments(returns)
    sr = m["mean"] / m["sd"] if m["sd"] else 0.0
    n_obs = int(m["n"])
    if variance is None:
        var = fallback_variance(n_obs)
        var_source = "fallback: zero-edge dispersion 1/(T-1)"
    else:
        var = variance
        var_source = "recorded backtest Sharpes"
    benchmark = expected_max_sharpe(n_trials, var)
    dsr = probabilistic_sharpe_ratio(sr, benchmark, n_obs, m["skew"], m["kurtosis"])
    return {
        "deflated_sharpe": dsr,
        "trials": n_trials,
        "sharpe_per_bar": sr,
        "benchmark_sharpe_per_bar": benchmark,
        "skew": m["skew"],
        "kurtosis": m["kurtosis"],
        "n_obs": n_obs,
        "variance": var,
        "variance_source": var_source,
    }


def sentence(dsr: float, n_trials: int) -> str:
    """One plain line for the ``says`` list."""
    pct = round(dsr * 100)
    if n_trials <= 1:
        return (f"With 1 idea tried, the chance this edge is real (Sharpe above zero) is "
                f"about {pct}%.")
    return (f"After {n_trials} ideas tried, the chance this edge is real and not the "
            f"luckiest of {n_trials} is about {pct}%.")


#: Two trial counts this far apart (in probability points) are called out, because then how you
#: count the tries, strictly or leniently, is what decides whether the result looks real.
GAP_POINTS = 15


def two_ended_sentence(strict_prob: float, lenient_prob: float, versions: int,
                       strategies: int, overridden: bool = False) -> str:
    """One plain line reporting BOTH ends of the trial count for the ``says`` list.

    The strict end counts every distinct version tried (and every market, since picking the
    market that worked best is itself a choice made on the results); the lenient end counts
    only the distinct strategies, treating near-identical settings of one strategy as one
    idea. The deflated Sharpe uses the strict end, so that is the
    probability named first.

    ``versions`` is the strict count, ``strategies`` the lenient count. ``overridden`` is set
    when ``--trials`` fixed the count by hand, in which case there is a single number to report.
    """
    sp, lp = round(strict_prob * 100), round(lenient_prob * 100)
    if overridden:
        return (f"With {versions} tries set by hand (--trials), the chance this edge is real "
                f"(not the luckiest try) is about {sp}%.")
    if versions <= 1:
        return (f"With 1 idea tried, the chance this edge is real (Sharpe above zero) is "
                f"about {sp}%.")
    tail = (" The two ends are far apart, so how you count the tries matters here."
            if abs(sp - lp) >= GAP_POINTS else "")
    strat_word = "strategy" if strategies == 1 else "strategies"
    return (f"{versions} tries (each version on each market) across {strategies} {strat_word}: "
            f"the chance this edge is real (not the luckiest) is about {sp}%; counting only the "
            f"{strategies} {strat_word}, about {lp}%.{tail}")
