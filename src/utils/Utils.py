import random
from typing import Optional


def generate_random_float(min_value: float, max_value: float,
                          rng: Optional[random.Random] = None) -> float:
    """Generate a random float between min_value and max_value.

    :param rng: optional ``random.Random`` instance. Emulators pass their own per-instance
                generator so their sequences are independent of each other (and reproducible
                when seeded). Falls back to the module-level generator when omitted, which keeps
                the original call signature backward compatible.
    """
    generator = rng if rng is not None else random
    return generator.uniform(min_value, max_value)
