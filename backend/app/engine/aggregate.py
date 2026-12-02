import math


def _positive(values):
    values = tuple(float(value) for value in values)
    if not values or any(not math.isfinite(value) or value <= 0 for value in values):
        raise ValueError("Expected finite, positive prices or indices")
    return values


def product_index(current, reference):
    current, reference = _positive((current, reference))
    return 100 * (current / reference)


def jevons_index(pairs):
    log_ratios = []
    for current, reference in pairs:
        current, reference = _positive((current, reference))
        log_ratios.append(math.log(current) - math.log(reference))
    if not log_ratios:
        raise ValueError("Jevons requires at least one matched pair")
    return 100 * math.exp(math.fsum(log_ratios) / len(log_ratios))


def weighted_index(indices, weights):
    indices = _positive(indices)
    weights = tuple(float(weight) for weight in weights)
    if (
        len(indices) != len(weights)
        or any(not math.isfinite(weight) or weight < 0 for weight in weights)
        or not math.isclose(math.fsum(weights), 1, rel_tol=0, abs_tol=1e-9)
    ):
        raise ValueError("Weights must align with indices and sum to one")
    return math.fsum(index * weight for index, weight in zip(indices, weights))


def chain_link(previous_index, linked_index):
    previous_index, linked_index = _positive((previous_index, linked_index))
    return previous_index * (linked_index / 100)


def period_change(current, previous):
    current, previous = _positive((current, previous))
    return (current / previous - 1) * 100
