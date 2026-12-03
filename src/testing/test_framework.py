from typing import Dict

from ..utils.config import load_config


class AmmeterTestFramework:
    def __init__(self, config_path: str = "config/config.yaml"):
        self.config = load_config(config_path)

    def run_test(self, ammeter_type: str) -> Dict:
        # Implemented in the next phase (sampling, analysis, result management).
        pass
