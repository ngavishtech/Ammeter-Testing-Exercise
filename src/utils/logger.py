import logging
from datetime import datetime
from pathlib import Path

from .config import PROJECT_ROOT

LOG_FORMAT = "%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s"


class TestLogger:
    __test__ = False  # not a pytest test class, despite the name

    def __init__(self, test_name: str, log_dir: Path = PROJECT_ROOT / "results" / "logs",
                 level: int = logging.INFO):
        self._test_name = test_name
        self._log_dir = Path(log_dir)
        self._level = level
        self.log_file = None
        self.logger = self._setup_logger()

    def _setup_logger(self) -> logging.Logger:
        """
        Configure the logger with a custom format and a per-test log file.
        """
        # Create the logs directory
        self._log_dir.mkdir(parents=True, exist_ok=True)

        # File name built from the timestamp and the test identifier
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.log_file = self._log_dir / f"{timestamp}_{self._test_name}.log"

        logger = logging.getLogger(f"test_{self._test_name}")
        logger.setLevel(self._level)
        if not logger.handlers:  # avoid duplicate handlers when instantiated more than once
            formatter = logging.Formatter(LOG_FORMAT)
            file_handler = logging.FileHandler(self.log_file, encoding="utf-8")
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
            console_handler = logging.StreamHandler()
            console_handler.setFormatter(formatter)
            logger.addHandler(console_handler)
        return logger

    def info(self, message: str):
        self.logger.info(message)

    def error(self, message: str):
        self.logger.error(message)

    def debug(self, message: str):
        self.logger.debug(message)

    def warning(self, message: str):
        self.logger.warning(message)
