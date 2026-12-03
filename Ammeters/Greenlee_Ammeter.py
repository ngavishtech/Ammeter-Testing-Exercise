from Ammeters.base_ammeter import AmmeterEmulatorBase
from src.utils.Utils import generate_random_float


class GreenleeAmmeter(AmmeterEmulatorBase):
    @property
    def get_current_command(self) -> bytes:
        # Define the command to get the current from Greenlee
        return b'MEASURE_GREENLEE -get_measurement'

    def measure_current(self) -> float:
        voltage = generate_random_float(1.0, 10.0, self.rng)  # Random voltage (1V - 10V)
        resistance = generate_random_float(0.1, 100.0, self.rng)  # Random resistance (0.1 Ohm - 100 Ohm)
        current = voltage / resistance
        # ASCII-only log text: the original "Ω" crashed the server thread on non-UTF-8 consoles.
        self.log.debug("Ohm's law: V=%.4f V, R=%.4f Ohm -> I=V/R=%.6f A", voltage, resistance, current)
        return current
